"""Safe export of carved findings and recording of ADB exports.

Rules:
- The destination must exist and, by default, be on a different volume than
  every source image involved (configurable for image files only).
- Each export goes into a new folder; files are created exclusively, never overwritten.
- Exported bytes are re-hashed and compared with the hash recorded at scan
  time; a mismatch aborts that file (the source changed).
- A ``manifest.csv`` lists every exported file with its SHA-256.
- Files can be put back into their original folders. Only a folder that the
  filesystem's own records name is used; all other files go to
  ``UNKNOWN_FOLDER``. The recovery status stays the top folder, so a damaged
  file never sits unmarked between good ones.
"""

from __future__ import annotations

import csv
import hashlib
import json
import logging
import sqlite3
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, UTC
from pathlib import Path
from typing import Any

from recoverx.adb.deep_scan import DeepScanResult
from recoverx.adb.deleted_items import DeletedExportResult
from recoverx.adb.personal_data_export import PersonalDataResult
from recoverx.adb.shared_storage_export import PullResult
from recoverx.adb.thumbnail_cache import PreviewResult
from recoverx.core.config import AppConfig
from recoverx.core.errors import ExportError, OperationCancelled
from recoverx.database.repository import Repository, utc_now
from recoverx.security.authorization import require_authorized_case
from recoverx.services.scan_service import finding_source
from recoverx.sources.base import ByteSource
from recoverx.sources.disk_image import DiskImageSource
from recoverx.utils.cancel import NEVER, CancelToken
from recoverx.utils.paths import create_unique_dir, is_within, make_subdir, open_new_file, require_space, same_volume

log = logging.getLogger(__name__)

UNKNOWN_FOLDER = "_Original folder not known"


def original_folder(finding: Mapping[str, Any]) -> str | None:
    """Folder of a found file as its deleted record names it ("/" = top level), or None if no record says it.

    The folder can be known although the file name is not (FAT loses the first character of a short name)."""
    try:
        meta = json.loads(finding["metadata_json"] or "{}")
    except ValueError:
        return None
    # Quick Scan keeps the record itself; Deep Scan the deleted record that belongs to the content, if there is one.
    record = meta if "folder" in meta else meta.get("matching_deleted_record") or {}
    folder = record.get("folder")
    if not isinstance(folder, str) or not folder.startswith("/"):
        return None
    # ext: a deleted inode without a directory entry has neither name nor folder; the parser lists it under "/".
    if not finding["original_name"] and str(record.get("name_in_metadata", "")).startswith("<inode "):
        return None
    return folder


def _storage_folders(rows: list[dict[str, Any]]) -> dict[tuple[str, str], str]:
    """One folder name per partition when the files come from several, so that equal folders are not mixed."""
    keys = sorted({_storage_key(r) for r in rows if r["content_hash"] and original_folder(r) is not None})
    if len(keys) < 2:
        return {}
    return {key: f"{i} - {key[1] or Path(key[0]).name}" for i, key in enumerate(keys, 1)}


def _storage_key(row: Mapping[str, Any]) -> tuple[str, str]:
    return row["source_path"], row["storage_source"] or ""


@dataclass
class ExportSummary:
    destination: Path
    exported: int = 0
    failed: list[str] = field(default_factory=list)
    manifest: Path | None = None
    cancelled: bool = False


class ExportService:
    def __init__(self, repo: Repository, config: AppConfig) -> None:
        self.repo = repo
        self.config = config

    def source_paths_for(self, finding_ids: list[int]) -> list[str]:
        if not finding_ids:
            return []
        rows = self.repo.query(
            f"""SELECT DISTINCT src.source_path FROM findings f JOIN scans s ON s.id=f.scan_id
                JOIN sources src ON src.id=s.source_id WHERE f.id IN ({','.join('?' * len(finding_ids))})""",
            tuple(finding_ids))
        return sorted(r["source_path"] for r in rows)

    def check_destination(self, dest: Path, source_paths: list[str]) -> None:
        if not dest.is_dir():
            raise ExportError(f"Destination folder does not exist: {dest}")
        for sp in source_paths:
            src = Path(sp)
            if is_within(dest, src.parent) and src.parent != Path(src.anchor):
                raise ExportError("The destination is inside the source image's folder. Choose a separate location.")
            if same_volume(dest, src) and not self.config.allow_same_volume_export:
                raise ExportError(
                    f"The destination is on the same drive as the source image ({src.anchor}). "
                    "Choose a different drive, or allow same-drive export for image files in Settings."
                )

    def export_findings(
        self,
        case_id: int,
        finding_ids: list[int],
        dest_parent: Path,
        *,
        original_folders: bool = False,
        progress: Callable[[int, int, str], None] | None = None,
        cancel: CancelToken = NEVER,
    ) -> ExportSummary:
        require_authorized_case(self.repo, case_id)
        if not finding_ids:
            raise ExportError("No findings selected.")
        marks = ",".join("?" * len(finding_ids))
        rows = [dict(r) for r in self.repo.query(
            f"""SELECT f.*, src.source_path, src.source_size, c.case_number FROM findings f
                JOIN scans s ON s.id=f.scan_id JOIN sources src ON src.id=s.source_id JOIN cases c ON c.id=s.case_id
                WHERE f.id IN ({marks}) AND s.case_id=? ORDER BY f.id""", (*finding_ids, case_id))]
        if len(rows) != len(set(finding_ids)):
            raise ExportError("Some selected findings do not belong to the active case.")
        self.check_destination(dest_parent, sorted({r["source_path"] for r in rows}))

        require_space(dest_parent, sum(r["file_size"] or 0 for r in rows if r["content_hash"]))

        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        dest = create_unique_dir(dest_parent, f"RecoverX_{rows[0]['case_number']}_{stamp}")
        summary = ExportSummary(dest)
        manifest_rows: list[list[object]] = []
        storage = _storage_folders(rows) if original_folders else {}
        sources: dict[str, DiskImageSource] = {}
        bad_sources: dict[str, str] = {}  # source path -> reason it was refused (checked once, applied to all)
        outcome = "failed"
        error: str | None = None
        try:
            for i, r in enumerate(rows):
                cancel.raise_if_cancelled()
                if progress:
                    progress(i, len(rows), r["filename"])
                path: Path | None = None
                try:
                    if not r["content_hash"]:
                        raise ExportError("no recoverable content: " + (r["failure_reason"] or "metadata only"))
                    src = self._open_checked(r, sources, bad_sources)
                    sub = dest / (r["recovery_status"] or r["validation_status"])
                    sub.mkdir(exist_ok=True)
                    folder = original_folder(r)
                    if original_folders:
                        sub = make_subdir(sub, [UNKNOWN_FOLDER] if folder is None else
                                          [storage.get(_storage_key(r), ""), *folder.split("/")])
                    # The original name only when metadata proved it; otherwise the generated recovery name.
                    name = r["original_name"] or r["filename"]
                    path, digest = self._write(finding_source(src, r), 0, r["file_size"], sub, name, cancel)
                    if digest != r["content_hash"]:
                        raise ExportError("exported bytes differ from scan-time hash (source changed)")
                    with self.repo.transaction() as conn:
                        conn.execute(
                            """INSERT INTO exports(case_id, finding_id, export_kind, source_reference, destination_path,
                               file_size, exported_hash, exported_at) VALUES (?,?,?,?,?,?,?,?)""",
                            (case_id, r["id"], "carved", f"{r['source_path']}@{r['source_offset']}", str(path),
                             r["file_size"], digest, utc_now()))
                    manifest_rows.append([r["id"], r["recovery_id"] or "", str(path.relative_to(dest)),
                                          r["original_name"] or "", r["file_type"], r["source_offset"], r["file_size"],
                                          r["recovery_method"], r["allocation_status"], r["validation_status"],
                                          r["confidence"] or "", r["recovery_status"] or "", digest, folder or ""])
                    summary.exported += 1
                except OperationCancelled:
                    raise
                except (ExportError, OSError, sqlite3.Error) as exc:
                    # A file without a matching export record (or with wrong bytes) must not remain.
                    if path is not None:
                        path.unlink(missing_ok=True)
                    summary.failed.append(f"{r['filename']}: {exc}")
            outcome = "completed"
        except OperationCancelled:
            summary.cancelled = True
            outcome = "cancelled"
        except Exception as exc:
            error = str(exc)
            raise
        finally:
            for s in sources.values():
                s.close()
            try:
                summary.manifest = self._manifest(dest, manifest_rows)
            except OSError as exc:
                error = f"{error + '; ' if error else ''}manifest not written: {exc}"
                summary.failed.append(f"manifest.csv: {exc}")
            try:
                self.repo.audit(case_id, f"export_{outcome}", self.config.operator_name,
                                {"destination": str(dest), "exported": summary.exported, "failed": len(summary.failed),
                                 "original_folders": original_folders, "error": error})
            except Exception:  # do not mask the original error; the log keeps the trace
                log.exception("could not write export audit entry")
        return summary

    @staticmethod
    def _open_checked(r, sources: dict[str, DiskImageSource], bad: dict[str, str]) -> DiskImageSource:
        """Open each source once and verify its size before any finding uses it."""
        path = r["source_path"]
        if path in bad:
            raise ExportError(bad[path])
        src = sources.get(path)
        if src is not None:
            return src
        try:
            src = DiskImageSource(path)
        except Exception as exc:
            bad[path] = f"source image unavailable: {exc}"
            raise ExportError(bad[path]) from exc
        if src.size != r["source_size"]:
            src.close()
            bad[path] = "source image size changed since registration"
            raise ExportError(bad[path])
        sources[path] = src
        return src

    @staticmethod
    def _write(src: ByteSource, offset: int, size: int, directory: Path, name: str, cancel: CancelToken) -> tuple[Path, str]:
        h = hashlib.sha256()
        path, fh = open_new_file(directory, name)
        ok = False
        try:
            with fh:
                done = 0
                while done < size:
                    cancel.raise_if_cancelled()
                    block = src.read_at(offset + done, min(4 << 20, size - done))
                    if not block:
                        raise ExportError("source ended before the candidate's recorded size")
                    fh.write(block)
                    h.update(block)
                    done += len(block)
            ok = True
        finally:
            if not ok:
                path.unlink(missing_ok=True)
        return path, h.hexdigest()

    @staticmethod
    def _manifest(dest: Path, rows: list[list[object]]) -> Path:
        path, fh = open_new_file(dest, "manifest.csv")
        with fh, open(fh.fileno(), "w", newline="", encoding="utf-8", closefd=False) as text:
            w = csv.writer(text)
            w.writerow(["finding_id", "recovery_id", "file", "original_name", "file_type", "source_offset", "size",
                        "recovery_method", "allocation_status", "validation_status", "confidence", "recovery_status",
                        "sha256", "original_folder"])
            w.writerows([[_csv_safe(v) for v in r] for r in rows])  # names from disk metadata are untrusted
        return path

    # ----------------------------------------------------------------- ADB
    def record_adb_export(self, case_id: int, serial: str, result: PullResult) -> Path:
        with self.repo.transaction() as conn:
            for f in result.files:
                conn.execute(
                    """INSERT INTO exports(case_id, finding_id, export_kind, source_reference, destination_path,
                       file_size, exported_hash, exported_at) VALUES (?,?,?,?,?,?,?,?)""",
                    (case_id, None, "adb_pull", f"adb:{serial}:{f.remote_root}", str(f.local_path), f.size, f.sha256,
                     utc_now()))
            self.repo.add_audit(conn, case_id, "adb_export_completed", self.config.operator_name,
                                {"serial": serial, "destination": str(result.destination), "files": len(result.files),
                                 "errors": result.errors[:20]})
        rows = [[f.remote_root, str(f.local_path.relative_to(result.destination)), f.size, f.sha256] for f in result.files]
        path, fh = open_new_file(result.destination, "manifest.csv")
        with fh, open(fh.fileno(), "w", newline="", encoding="utf-8", closefd=False) as text:
            w = csv.writer(text)
            w.writerow(["device_folder", "file", "size", "sha256"])
            w.writerows(rows)
        return path

    def record_personal_data(self, case_id: int, serial: str, result: PersonalDataResult) -> Path:
        """Record backed-up contacts/messages/call log and write ``manifest.csv`` (one line per file)."""
        with self.repo.transaction() as conn:
            for f in result.files:
                conn.execute(
                    """INSERT INTO exports(case_id, finding_id, export_kind, source_reference, destination_path,
                       file_size, exported_hash, exported_at) VALUES (?,?,?,?,?,?,?,?)""",
                    (case_id, None, "adb_content", f"adb:{serial}:{f.kind.value}", str(f.local_path), f.size,
                     f.sha256, utc_now()))
            self.repo.add_audit(conn, case_id, "adb_personal_data_exported", self.config.operator_name,
                                {"serial": serial, "destination": str(result.destination),
                                 "files": len(result.files),
                                 "counts": {f.kind.value: f.count for f in result.files},
                                 "errors": result.errors[:20]})
        rows = [[f.kind.label, str(f.local_path.relative_to(result.destination)), f.count, f.size, f.sha256]
                for f in result.files]
        path, fh = open_new_file(result.destination, "manifest.csv")
        with fh, open(fh.fileno(), "w", newline="", encoding="utf-8", closefd=False) as text:
            w = csv.writer(text)
            w.writerow(["data", "file", "items", "size", "sha256"])
            w.writerows([[_csv_safe(v) for v in r] for r in rows])
        return path

    def phone_copies(self, case_id: int) -> list[dict]:
        """Completed phone copies of a case, newest first: kind ('folders' | 'deleted' | 'previews'), time, files
        (previews: number of preview images), destination."""
        out = []
        for r in self.repo.query(
                """SELECT action, timestamp, details_json FROM audit_logs WHERE case_id=? AND action IN
                   ('adb_export_completed', 'adb_deleted_items_exported', 'adb_cache_previews_extracted',
                    'adb_deleted_photo_search_completed', 'adb_personal_data_exported')
                   ORDER BY id DESC""", (case_id,)):
            try:
                d = json.loads(r["details_json"] or "{}")
            except ValueError:
                d = {}
            kind = {"adb_deleted_items_exported": "deleted", "adb_cache_previews_extracted": "previews",
                    "adb_deleted_photo_search_completed": "photo_search",
                    "adb_personal_data_exported": "personal_data"}.get(
                r["action"], "folders")
            out.append({"kind": kind,
                        "timestamp": r["timestamp"], "files": int(d.get("files") or 0),
                        "destination": str(d.get("destination") or "")})
        return out

    def record_adb_deleted_export(self, case_id: int, serial: str, result: DeletedExportResult) -> Path:
        """Record copied trash / recycle-bin items and write ``manifest.csv`` (phone path -> restored file)."""
        with self.repo.transaction() as conn:
            for f in result.files:
                conn.execute(
                    """INSERT INTO exports(case_id, finding_id, export_kind, source_reference, destination_path,
                       file_size, exported_hash, exported_at) VALUES (?,?,?,?,?,?,?,?)""",
                    (case_id, None, "adb_pull", f"adb:{serial}:{f.item.remote_path}", str(f.local_path), f.size,
                     f.sha256, utc_now()))
            by_source: dict[str, int] = {}
            for f in result.files:
                by_source[f.item.source.value] = by_source.get(f.item.source.value, 0) + 1
            self.repo.add_audit(conn, case_id, "adb_deleted_items_exported", self.config.operator_name,
                                {"serial": serial, "destination": str(result.destination), "files": len(result.files),
                                 "by_source": by_source, "errors": result.errors[:20]})

        def utc(ts: int | None) -> str:
            return datetime.fromtimestamp(ts, UTC).strftime("%Y-%m-%d %H:%M:%S") if ts else ""

        rows = [[f.item.source.label, f.item.original_name, f.item.remote_path,
                 str(f.local_path.relative_to(result.destination)), f.size, f.sha256,
                 utc(f.item.erase_after), utc(f.item.modified)] for f in result.files]
        path, fh = open_new_file(result.destination, "manifest.csv")
        with fh, open(fh.fileno(), "w", newline="", encoding="utf-8", closefd=False) as text:
            w = csv.writer(text)
            w.writerow(["source", "original_name", "phone_path", "file", "size", "sha256",
                        "android_erases_after_utc", "modified_utc"])
            w.writerows([[_csv_safe(v) for v in r] for r in rows])
        return path

    def record_adb_previews(self, case_id: int, serial: str, result: PreviewResult) -> Path:
        """Record copied cache files and extracted previews and write ``manifest.csv`` (preview -> cache file, offset)."""
        with self.repo.transaction() as conn:
            for c in result.copied:
                conn.execute(
                    """INSERT INTO exports(case_id, finding_id, export_kind, source_reference, destination_path,
                       file_size, exported_hash, exported_at) VALUES (?,?,?,?,?,?,?,?)""",
                    (case_id, None, "adb_pull", f"adb:{serial}:{c.cache.remote_path}", str(c.local_path), c.size,
                     c.sha256, utc_now()))
            for p in result.previews:
                conn.execute(
                    """INSERT INTO exports(case_id, finding_id, export_kind, source_reference, destination_path,
                       file_size, exported_hash, exported_at) VALUES (?,?,?,?,?,?,?,?)""",
                    (case_id, None, "carved", f"adb:{serial}:{p.cache.remote_path}@0x{p.offset:X}", str(p.local_path),
                     p.size, p.sha256, utc_now()))
            self.repo.add_audit(conn, case_id, "adb_cache_previews_extracted", self.config.operator_name,
                                {"serial": serial, "destination": str(result.destination), "files": len(result.previews),
                                 "cache_files": len(result.copied), "duplicates": result.duplicates,
                                 "too_small": result.too_small, "damaged": result.damaged,
                                 "errors": result.errors[:20]})
        rows = [[p.cache.kind.label, p.cache.remote_path, f"0x{p.offset:X}", str(p.local_path.relative_to(result.destination)),
                 p.file_type.value, f"{p.width}x{p.height}", p.status.label, p.size, p.sha256] for p in result.previews]
        path, fh = open_new_file(result.destination, "manifest.csv")
        with fh, open(fh.fileno(), "w", newline="", encoding="utf-8", closefd=False) as text:
            w = csv.writer(text)
            w.writerow(["cache_kind", "phone_cache_file", "offset_in_cache", "preview", "file_type", "pixels",
                        "validation_status", "size", "sha256"])
            w.writerows([[_csv_safe(v) for v in r] for r in rows])
        return path


    def record_adb_photo_search(self, case_id: int, serial: str, result: DeepScanResult) -> Path:
        """Record the files saved from a deleted-photo search and write ``manifest.csv`` with its evidence."""
        with self.repo.transaction() as conn:
            for it in result.items:
                ref = f"adb:{serial}:{it.remote_path}" + (f"@0x{it.offset:X}" if it.offset is not None else "")
                conn.execute(
                    """INSERT INTO exports(case_id, finding_id, export_kind, source_reference, destination_path,
                       file_size, exported_hash, exported_at) VALUES (?,?,?,?,?,?,?,?)""",
                    (case_id, None, "adb_pull" if it.offset is None else "carved", ref, str(it.local_path), it.size,
                     it.sha256, utc_now()))
            deleted = sum(1 for i in result.items if i.evidence[1] is not None)
            self.repo.add_audit(conn, case_id, "adb_deleted_photo_search_completed", self.config.operator_name,
                                {"serial": serial, "destination": str(result.destination), "files": deleted,
                                 "kept_total": len(result.items),
                                 "in_gallery": sum(1 for i in result.items if i.in_gallery is True),
                                 "gallery_photos": result.gallery_photos, "duplicates": result.duplicates,
                                 "errors": result.errors[:20]})
        rows = [[i.evidence[1] or "", i.evidence[0], i.origin.label, i.remote_path,
                 f"0x{i.offset:X}" if i.offset is not None else "", str(i.local_path.relative_to(result.destination)),
                 i.file_type, f"{i.width}x{i.height}" if i.width else "", i.size, i.sha256, i.detail]
                for i in result.items]
        path, fh = open_new_file(result.destination, "manifest.csv")
        with fh, open(fh.fileno(), "w", newline="", encoding="utf-8", closefd=False) as text:
            w = csv.writer(text)
            w.writerow(["recovery_status", "evidence", "origin", "phone_path", "offset_in_file", "file", "file_type",
                        "pixels", "size", "sha256", "gallery_check"])
            w.writerows([[_csv_safe(v) for v in r] for r in rows])
        return path


def _csv_safe(value: object) -> object:
    """Phone file names are not chosen by RecoverX: stop spreadsheets reading them as formulas."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", chr(9), chr(13)):
        return "'" + value
    return value

