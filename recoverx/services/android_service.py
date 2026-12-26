"""Android workflow: device listing, info (authorized case required) and export."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from recoverx.adb import platform_tools
from recoverx.adb.adb_client import AdbClient, locate_adb
from recoverx.adb.capabilities import CapabilityProber, ProbeResult, report_from_probe
from recoverx.adb.deep_scan import DeepScanner, DeepScanResult
from recoverx.adb.deleted_items import DeletedExportResult, DeletedItem, DeletedItemFinder
from recoverx.adb.device_manager import AndroidDevice, DeviceInfo, DeviceManager
from recoverx.adb.personal_data_export import DataKind, PersonalDataExporter, PersonalDataResult
from recoverx.adb.shared_storage_export import PullResult, SharedStorageExporter
from recoverx.adb.thumbnail_cache import CacheFile, PreviewResult, ThumbnailCacheScanner
from recoverx.core.config import AppConfig
from recoverx.database.repository import Repository, utc_now
from recoverx.engines.recovery.analysis import AnalysisReport
from recoverx.security.authorization import require_authorized_case
from recoverx.services.export_service import ExportService
from recoverx.utils.cancel import NEVER, CancelToken


class AndroidService:
    def __init__(self, repo: Repository, config: AppConfig, exports: ExportService, client: AdbClient | None = None) -> None:
        self.repo = repo
        self.config = config
        self.exports = exports
        self._client = client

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
        dest_parent: Path,
        case_number: str,
        *,
        progress: Callable[[str], None] | None = None,
        cancel: CancelToken = NEVER,
    ) -> DeepScanResult:
        """Logical search for deleted photos: trash, recycle bins, thumbnails and caches, each compared with the
        phone's gallery so that copies of photos that still exist are kept apart (read-only on the phone)."""
        require_authorized_case(self.repo, case_id)
        DeviceManager(self.client).ensure_authorized(serial)
        self.repo.audit(case_id, "adb_deleted_photo_search_started", self.config.operator_name,
                        {"serial": serial, "destination": str(dest_parent)})
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        try:
            result = DeepScanner(self.client).run(serial, dest_parent, f"RecoverX_{case_number}_photo_search_{stamp}",
                                                  progress=progress, cancel=cancel)
        except Exception as exc:
            self.repo.audit(case_id, "adb_deleted_photo_search_aborted", self.config.operator_name,
                            {"serial": serial, "reason": str(exc)})
            raise
        self.exports.record_adb_photo_search(case_id, serial, result)
        return result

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
