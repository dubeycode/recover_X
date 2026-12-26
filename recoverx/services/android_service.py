"""Android workflow: device listing, info (authorized case required) and export."""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from recoverx.adb import platform_tools
from recoverx.adb.adb_client import AdbClient, locate_adb
from recoverx.adb.capabilities import CapabilityProber, ProbeResult, report_from_probe
from recoverx.adb.deep_scan import CATEGORIES, DeepScanner, DeepScanResult, FoundItem
from recoverx.adb.deleted_items import DeletedExportResult, DeletedItem, DeletedItemFinder
from recoverx.adb.device_manager import AndroidDevice, DeviceInfo, DeviceManager
from recoverx.adb.personal_data_export import DataKind, PersonalDataExporter, PersonalDataResult
from recoverx.adb.shared_storage_export import PullResult, SharedStorageExporter
from recoverx.adb.thumbnail_cache import CacheFile, PreviewResult, ThumbnailCacheScanner
from recoverx.core.config import AppConfig
from recoverx.core.errors import ExportError
from recoverx.database.repository import Repository, utc_now
from recoverx.engines.recovery.analysis import AnalysisReport
from recoverx.security.authorization import require_authorized_case
from recoverx.services.export_service import ExportService
from recoverx.utils.cancel import NEVER, CancelToken
from recoverx.utils.hashing import sha256_file
from recoverx.utils.paths import create_unique_dir, open_new_file, require_space, safe_subdir
from recoverx.utils.workspace import TempWorkspace, remove_leftovers


class AndroidService:
    def __init__(self, repo: Repository, config: AppConfig, exports: ExportService, client: AdbClient | None = None) -> None:
        self.repo = repo
        self.config = config
        self.exports = exports
        self._client = client
        self._workspace: TempWorkspace | None = None  # copies of the photo search that is shown now
        remove_leftovers(config.temp_dir)

    @property
    def client(self) -> AdbClient:
        if self._client is None:
            self._client = AdbClient(locate_adb(self.config.adb_path, self.config.data_dir), timeout=self.config.adb_timeout_seconds)
        return self._client

    def reset_client(self) -> None:
        self._client = None

    def adb_location(self) -> Path | None:
        return locate_adb(self.config.adb_path, self.config.data_dir)

    def adb_ready(self) -> bool:
        return self._client is not None or self.adb_location() is not None

    def setup_adb(self, zip_path: Path | None = None, *, progress: Callable[[str], None] | None = None,
                  cancel: CancelToken = NEVER) -> Path:
        """Install adb for RecoverX only. The caller must have shown the source and Google's terms to the user."""
        adb = platform_tools.install(self.config.data_dir, zip_path, progress=progress, cancel=cancel)
        self.reset_client()
        self.repo.audit(None, "adb_installed", self.config.operator_name,
                        {"version": platform_tools.VERSION, "sha256": platform_tools.SHA256,
                         "origin": "file" if zip_path else platform_tools.URL})
        return adb

    def list_devices(self) -> list[AndroidDevice]:
        """Listing serials/states only; no device data is read."""
        return DeviceManager(self.client).list_devices()

    def device_info(self, case_id: int, serial: str) -> DeviceInfo:
        require_authorized_case(self.repo, case_id)
        info = DeviceManager(self.client).device_info(serial)
        self.repo.audit(case_id, "device_inspected", self.config.operator_name,
                        {"serial": serial, "model": info.model, "android": info.android_version})
        return info

    def shared_folders(self, case_id: int, serial: str) -> list[str]:
        """Top-level shared-storage folders, plus ``Android/media`` (WhatsApp, Telegram... media) when present:
        the ``Android`` folder itself is not exportable because it holds app-private areas."""
        require_authorized_case(self.repo, case_id)
        mgr = DeviceManager(self.client)
        names = mgr.list_shared_folders(serial)
        if any(n.casefold() == "android" for n in names) and mgr.folder_exists(serial, "/sdcard/Android/media"):
            names = sorted({*names, "Android/media"}, key=str.casefold)
        return names

    def register_device_source(self, case_id: int, info: DeviceInfo) -> int:
        with self.repo.transaction() as conn:
            cur = conn.execute(
                """INSERT INTO sources(case_id, source_type, source_path, metadata_json, created_at)
                   VALUES (?,?,?,?,?)""",
                (case_id, "android_adb", f"adb:{info.serial}", json.dumps(info.__dict__), utc_now()))
            return int(cur.lastrowid)

    def export_folders(
        self,
        case_id: int,
        serial: str,
        remote_paths: list[str],
        dest_parent: Path,
        case_number: str,
        *,
        progress: Callable[[str], None] | None = None,
        cancel: CancelToken = NEVER,
    ) -> PullResult:
        require_authorized_case(self.repo, case_id)
        self.repo.audit(case_id, "adb_export_started", self.config.operator_name,
                        {"serial": serial, "paths": remote_paths, "destination": str(dest_parent)})
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        try:
            result = SharedStorageExporter(self.client).export(
                serial, remote_paths, dest_parent, f"RecoverX_{case_number}_adb_{stamp}", progress=progress, cancel=cancel)
        except Exception as exc:
            self.repo.audit(case_id, "adb_export_aborted", self.config.operator_name,
                            {"serial": serial, "reason": str(exc)})
            raise
        self.exports.record_adb_export(case_id, serial, result)
        return result

    def scan_deleted_items(self, case_id: int, serial: str) -> list[DeletedItem]:
        """List files still held in Android's trash or an app recycle bin in shared storage (read-only)."""
        require_authorized_case(self.repo, case_id)
        DeviceManager(self.client).ensure_authorized(serial)
        items = DeletedItemFinder(self.client).scan(serial, timeout=max(self.config.adb_timeout_seconds, 300))
        by_source: dict[str, int] = {}
        for it in items:
            by_source[it.source.value] = by_source.get(it.source.value, 0) + 1
        self.repo.audit(case_id, "adb_deleted_items_scanned", self.config.operator_name,
                        {"serial": serial, "items": len(items), "by_source": by_source,
                         "bytes": sum(it.size for it in items)})
        return items

    def export_deleted_items(
        self,
        case_id: int,
        serial: str,
        items: list[DeletedItem],
        dest_parent: Path,
        case_number: str,
        *,
        progress: Callable[[str], None] | None = None,
        cancel: CancelToken = NEVER,
    ) -> DeletedExportResult:
        require_authorized_case(self.repo, case_id)
        self.repo.audit(case_id, "adb_deleted_items_export_started", self.config.operator_name,
                        {"serial": serial, "items": len(items), "destination": str(dest_parent)})
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        try:
            result = DeletedItemFinder(self.client).export(
                serial, items, dest_parent, f"RecoverX_{case_number}_deleted_{stamp}", progress=progress, cancel=cancel)
        except Exception as exc:
            self.repo.audit(case_id, "adb_deleted_items_export_aborted", self.config.operator_name,
                            {"serial": serial, "reason": str(exc)})
            raise
        self.exports.record_adb_deleted_export(case_id, serial, result)
        return result

    def backup_personal_data(
        self,
        case_id: int,
        serial: str,
        kinds: list[DataKind],
        dest_parent: Path,
        case_number: str,
        *,
        progress: Callable[[str], None] | None = None,
        cancel: CancelToken = NEVER,
    ) -> PersonalDataResult:
        """Read-only backup of contacts, text messages and/or the call log through Android's content providers."""
        require_authorized_case(self.repo, case_id)
        DeviceManager(self.client).ensure_authorized(serial)
        self.repo.audit(case_id, "adb_personal_data_started", self.config.operator_name,
                        {"serial": serial, "kinds": [k.value for k in kinds], "destination": str(dest_parent)})
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        try:
            result = PersonalDataExporter(self.client).backup(
                serial, kinds, dest_parent, f"RecoverX_{case_number}_personal_{stamp}",
                progress=progress, cancel=cancel, timeout=max(self.config.adb_timeout_seconds, 180))
        except Exception as exc:
            self.repo.audit(case_id, "adb_personal_data_aborted", self.config.operator_name,
                            {"serial": serial, "reason": str(exc)})
            raise
        self.exports.record_personal_data(case_id, serial, result)
        return result

    def device_analysis(self, case_id: int, serial: str) -> tuple[ProbeResult, AnalysisReport]:
        """Probe, read-only, how deep this phone lets RecoverX go (raw read test, encryption, bootloader, root)."""
        require_authorized_case(self.repo, case_id)
        DeviceManager(self.client).ensure_authorized(serial)
        probe = CapabilityProber(self.client).probe(serial, timeout=max(self.config.adb_timeout_seconds, 60))
        report = report_from_probe(probe)
        self.repo.audit(case_id, "android_device_analysis", self.config.operator_name,
                        {"serial": serial, "facts": report.facts,
                         "capabilities": {c.method: c.available for c in report.capabilities}})
        return probe, report

    def deleted_photo_search(
        self,
        case_id: int,
        serial: str,
        *,
        progress: Callable[[str], None] | None = None,
        cancel: CancelToken = NEVER,
    ) -> DeepScanResult:
        """Logical search for deleted photos: trash, recycle bins, thumbnails and caches, each compared with the
        phone's gallery so that copies of photos that still exist are kept apart (read-only on the phone).

        Nothing is saved: the copies stay in a temporary folder until ``discard_photo_search`` or the next search.
        ``save_photo_search`` copies the chosen ones to the user's folder."""
        require_authorized_case(self.repo, case_id)
        DeviceManager(self.client).ensure_authorized(serial)
        self.repo.audit(case_id, "adb_deleted_photo_search_started", self.config.operator_name,
                        {"serial": serial})
        self.discard_photo_search()
        self._workspace = TempWorkspace(self.config.temp_dir)
        try:
            result = DeepScanner(self.client).run(serial, self._workspace.path, "found", progress=progress, cancel=cancel)
        except Exception as exc:
            self.discard_photo_search()
            self.repo.audit(case_id, "adb_deleted_photo_search_aborted", self.config.operator_name,
                            {"serial": serial, "reason": str(exc)})
            raise
        self.repo.audit(case_id, "adb_deleted_photo_search_finished", self.config.operator_name,
                        {"serial": serial, "found": len(result.items), "gallery_photos": result.gallery_photos,
                         "duplicates": result.duplicates, "errors": len(result.errors)})
        return result

    def discard_photo_search(self) -> None:
        """Delete the temporary copies of the last photo search. Saved files are not touched."""
        if self._workspace is not None:
            self._workspace.discard()
            self._workspace = None

    def save_photo_search(
        self,
        case_id: int,
        serial: str,
        result: DeepScanResult,
        items: list[FoundItem],
        dest_parent: Path,
        case_number: str,
        *,
        progress: Callable[[str], None] | None = None,
        cancel: CancelToken = NEVER,
    ) -> DeepScanResult:
        """Copy the chosen finds of a search to a new folder below ``dest_parent``, sorted into one folder per type
        (Photos, Videos, Documents…), check each copy against its SHA-256 and write ``manifest.csv``. If it fails or is cancelled, the new folder is removed again."""
        require_authorized_case(self.repo, case_id)
        require_space(dest_parent, sum(it.size for it in items))
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        dest = create_unique_dir(dest_parent, f"RecoverX_{case_number}_photo_search_{stamp}")
        saved: list[FoundItem] = []
        try:
            for n, it in enumerate(items, 1):
                cancel.raise_if_cancelled()
                folder = safe_subdir(dest / CATEGORIES[it.category],
                                     it.local_path.relative_to(result.destination).parts[:-1])
                folder.mkdir(parents=True, exist_ok=True)
                path, fh = open_new_file(folder, it.local_path.name)
                with fh, open(it.local_path, "rb") as src:
                    shutil.copyfileobj(src, fh, 1024 * 1024)
                shutil.copystat(it.local_path, path)
                if sha256_file(path, cancel=cancel) != it.sha256:
                    raise ExportError(f"{it.local_path.name}: the saved copy differs from the file that was found.")
                saved.append(replace(it, local_path=path))
                if progress and n % 50 == 0:
                    progress(f"Saved {n} of {len(items)} file(s)…")
            out = replace(result, destination=dest, items=saved)
            self.exports.record_adb_photo_search(case_id, serial, out)
        except Exception:
            shutil.rmtree(dest, ignore_errors=True)  # created above; the finds are still in the temporary folder
            raise
        return out

    def scan_thumbnail_caches(self, case_id: int, serial: str) -> list[CacheFile]:
        """List thumbnail databases, thumbnail folders and app image caches in shared storage (read-only)."""
        require_authorized_case(self.repo, case_id)
        DeviceManager(self.client).ensure_authorized(serial)
        files = ThumbnailCacheScanner(self.client).scan(serial, timeout=max(self.config.adb_timeout_seconds, 300))
        by_kind: dict[str, int] = {}
        for f in files:
            by_kind[f.kind.value] = by_kind.get(f.kind.value, 0) + 1
        self.repo.audit(case_id, "adb_cache_files_scanned", self.config.operator_name,
                        {"serial": serial, "files": len(files), "by_kind": by_kind, "bytes": sum(f.size for f in files)})
        return files

    def extract_previews(
        self,
        case_id: int,
        serial: str,
        files: list[CacheFile],
        dest_parent: Path,
        case_number: str,
        *,
        progress: Callable[[str], None] | None = None,
        cancel: CancelToken = NEVER,
    ) -> PreviewResult:
        require_authorized_case(self.repo, case_id)
        self.repo.audit(case_id, "adb_cache_previews_started", self.config.operator_name,
                        {"serial": serial, "files": len(files), "destination": str(dest_parent)})
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        try:
            result = ThumbnailCacheScanner(self.client).extract(
                serial, files, dest_parent, f"RecoverX_{case_number}_previews_{stamp}", progress=progress, cancel=cancel)
        except Exception as exc:
            self.repo.audit(case_id, "adb_cache_previews_aborted", self.config.operator_name,
                            {"serial": serial, "reason": str(exc)})
            raise
        self.exports.record_adb_previews(case_id, serial, result)
        return result
