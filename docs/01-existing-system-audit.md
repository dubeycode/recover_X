# 01 – Existing system audit (Phase 0)

Audited: 2026-12-26, branch `recoverx-2.0`, baseline commit `aedd6c7` (RecoverX 0.5.0, engine `recovery-0.4.0`).
**This page describes the state before the fixes. All ten defects were fixed on the same day in version 0.6.0; see
section 4 and [PROGRESS.md](PROGRESS.md).** Everything marked *verified* was run on that date. Nothing was run against a phone or a real SD card in this audit.

## 1. Summary

- RecoverX 0.5.0 is a real recovery tool, not a demo. **No simulated results, fake progress or invented percentages
  were found.** Deleted FAT, exFAT and ext records are parsed from raw image bytes, and carving is limited to free space.
- 168 automated tests passed before any change (25.5 s).
- **The main weakness is accuracy of the "Recoverable / complete" label** (D-01). A JPEG whose middle was overwritten,
  or that was joined with another photo's data, is still called recoverable and complete.
- Damaged filesystem metadata can abort a scan or use memory far beyond the size of the volume (D-02).
- Pure Python is fast enough for SD cards. It is the limit only for images on fast SSDs
  ([22-performance-benchmarks.md](22-performance-benchmarks.md)).
- There is no licensing, backend, installer, CI, update system or native code. The GitHub repository is **public and
  has no licence file**.

## 2. Answers to the ten questions of the directive

| Question | Answer |
|---|---|
| What already works? | Image registration, Quick Scan, Deep Scan, validation, export, reports, cases and audit log, ADB export, trash recovery, deleted-photo search (section 3) |
| Which recovery methods are implemented? | Deleted FAT12/16/32 entries, exFAT entry sets, ext2/3/4 inodes with directory slack; carving of unallocated space for 6 format families; logical recovery from Android trash and caches |
| What is simulated? | Nothing in the product. Test images and the ADB phone used by tests are synthetic |
| Which modules are bottlenecks? | Signature search (about half of Deep Scan time); per-cluster Python loops on very large volumes; the Results table with thousands of rows |
| What stays in Python? | Orchestration, UI, ADB, database, reports, filesystem parsers, format walkers |
| What justifies C++? | Strict media decoding through existing C/C++ libraries (libjpeg-turbo first). It addresses D-01 |
| What justifies Rust? | Parallel signature search and allocation-map building, **if** the benchmark confirms a gain |
| Which devices and formats are supported? | [10-file-system-support.md](10-file-system-support.md), [25-supported-device-matrix.md](25-supported-device-matrix.md) |
| What is safe to release commercially? | Nothing yet: D-01, D-02 and D-03 come first, then checks on real media |
| What needs research? | NTFS deleted records, F2FS, fragment reassembly, vendor backup formats, redistribution terms for `adb.exe` |

## 3. Classification of existing functionality

| Area | Files | Class | Evidence |
|---|---|---|---|
| Read-only sources | `recoverx/sources/` | Working and reusable | No write method exists; raw devices and E01/VHDX/VMDK/QCOW2 refused |
| Partition detection | `engines/filesystem/partition_analyzer.py` | Working; needs extension | Logical partitions inside an extended partition are not listed; 512-byte sectors assumed |
| FAT12/16/32 parser | `engines/filesystem/fat.py` | Working and reusable | Tests, plus a cross-check with the independent `pyfatfs` |
| exFAT parser | `engines/filesystem/exfat.py` | Working; security-sensitive (D-02) | Tests use RecoverX's own image builder only |
| ext2/3/4 parser | `engines/filesystem/ext4.py` | Working; security-sensitive (D-02) | Same; `meta_bg` layout refused |
| NTFS, F2FS | – | Missing | Identified by signature only |
| Carving: JPEG, PNG, PDF, ZIP/Office, MP4 family, WAV | `engines/carving/` | Working; needs optimization | Tests; benchmark |
| Carving: 16 other requested formats | – | Missing | [10-file-system-support.md](10-file-system-support.md#file-formats) |
| Validation | `validation/`, `engines/recovery/content.py` | Partially implemented (D-01, D-08) | `tests/test_audit_defects.py` |
| Status and confidence rules | `engines/recovery/model.py` | Working; rules too generous for D-01 | One `assess()` function decides everything |
| Services, authorization, audit log | `services/`, `security/` | Working and reusable | Every service checks the case; audit rows cannot be updated or deleted |
| Export | `services/export_service.py` | Working; D-06, D-07 | Exclusive create, re-hash against scan-time hash, manifest |
| Database | `database/` | Working and reusable | 3 migrations, WAL, foreign keys, parameterized SQL |
| Sessions: cancel | `utils/cancel.py`, `ui/workers.py` | Working | Up to 23 ms delay measured during signature search |
| Sessions: pause, resume, checkpoints | – | Missing | States are only running/completed/cancelled/failed |
| ADB client, export, trash, photo search | `adb/` | Working with a simulated phone; needs further checks on devices | Earlier project notes record checks on one phone (Infinix, Android 11) |
| Backup import | `ui/main_window.py` (`PlannedPage`) | Missing | The page says "Not implemented yet" |
| Access Recovery, Device Care, Technician Center | – | Missing | One scenario page gives related advice |
| Desktop UI | `ui/` | Working; needs optimization (D-09) | `main.py --self-test` builds 11 screens; dark theme only |
| Reports HTML/PDF/CSV | `reporting/` | Working; needs extension | v0.4 result fields are not in reports |
| Logging | `core/logging_setup.py` | Working | JSON lines, rotating. Local paths and device serials are logged |
| Licensing, backend, portals, installer, updates, CI | – | Missing | No such files |

### Unused code

Kept, because removing it is not urgent. Decide in Phase 1.

- `ScanService.run_carve_scan` – the v0.3 whole-image scan. Only tests call it. It ignores allocation, so it must not
  return to the UI.
- `AndroidService.scan_thumbnail_caches`, `extract_previews`, `ExportService.record_adb_previews` – only tests call them.
- `analyze_android` (`engines/recovery/analysis.py`) and `Ext4Volume._inode_in_use` – no caller.

### Outdated text

- `ui/pages/about.py` tells users FAT32/exFAT parsing "is not implemented yet". It has been since v0.4.0.
- `partition_analyzer.py` and `engines/carving/__init__.py` have docstrings from milestone 1.
- README gave 166 tests where 168 existed (corrected in Phase 0).
- `requirements.txt` installs `pytest` for end users. Versions are ranges and there is no lock file.

## 4. Confirmed defects

All were reproduced before they were fixed, and all are **fixed in 0.6.0**. Regression tests:
`tests/test_audit_defects.py`, `test_phase1_sessions.py` and `test_phase1_integrity.py`. D-09 and D-10 are checked by
the benchmark.

| ID | Fix |
|---|---|
| D-01 | libjpeg's warnings are read; a file is "complete" only if checksums prove it. Remaining limit below |
| D-02 | Every size is compared with the volume before it is used; a damaged record is skipped and noted |
| D-03 | A fingerprint (size, time, sampled content) is checked before every scan |
| D-04, D-05 | Scan states and statistics are saved while the scan runs; interrupted scans are closed at the next start |
| D-06, D-07 | Names and folders are shortened below the Windows limit and keep their extension; a destination that is too long is refused before the export starts |
| D-08 | Large photos are decoded at reduced size, ZIP files are read as a stream. Content that was not checked is "not validated", not "damaged" |
| D-09 | Column widths are measured on 200 rows only |
| D-10 | A video without an index is limited to 64 MiB |

The table below shows the defects as they were found.

| ID | Severity | Defect | Cause | Planned then |
|---|---|---|---|---|
| D-01 | **Critical** | Damaged content is reported "Recoverable", "complete", "medium". JPEG: middle zeroed, foreign bytes, or two photos joined. MP4: media data zeroed. PDF: page data zeroed | Pillow does not report libjpeg's corruption warnings (`validation/image_validator.py`). MP4 frames and PDF pages are not checked, but `assess()` still says complete | Phase 3; label change can come first |
| D-02 | **High** | One damaged exFAT record (size 2^63) aborts the whole scan with `MemoryError`. A 32 MiB volume used 192 MiB (its own 32 MiB included) for a record claiming 16 GiB. ext4 has the same problem with sparse extents | Cluster lists are built from the claimed size before it is compared with the volume (`exfat.py` `_clusters`, `ext4.py` `file_blocks`) | Phase 1 |
| D-03 | **High** | An image changed after registration is scanned without warning if its size is the same | Only the size is compared (`recovery_service.py` `_open`) | Phase 1 |
| D-04 | Medium | A scan interrupted by a crash stays "running" for ever | No check at start-up | Phase 1 |
| D-05 | Medium | A cancelled scan stores 0 bytes scanned and no statistics | Statistics are returned only on normal completion | Phase 1 |
| D-06 | High | Original names over 120 characters are exported without their extension | `safe_component` cuts the end of the name | Phase 1 |
| D-07 | High | Exports fail when the full path passes 260 characters. A phone photo search into a long folder stops with an unhandled error | No long-path handling; Windows has `LongPathsEnabled = 0` by default. Reproduced by hand, no test yet | Phase 1 |
| D-08 | Medium | Intact files above the safety limits are shown as "partially recoverable": photos over 64 megapixels (108 and 200 MP phones), ZIP/Office files over 64 MiB. The ZIP case was reproduced by hand, no test yet | Limits meant as protection are reported as if the file were damaged | Phase 3 |
| D-09 | Medium | Opening Results with 10,000 rows blocks the window for about 3 s | All rows are loaded and measured on the UI thread (`ui/widgets.py` `fill_table`). Measured by the benchmark, no test | Phase 9, or earlier |
| D-10 | Low | Each video header without an end is read to its size limit (up to 2 GiB) and hashed | Truncated candidates use the limit as their length. Measured by the benchmark | Phase 3 |

**What remains of D-01:** data of another photo inside a JPEG can still decode without a warning (28 of 240 generated
baseline photos, [22-performance-benchmarks.md](22-performance-benchmarks.md#damage-detection)). JPEG has no checksum, so
RecoverX never calls a JPEG complete. The figures come from generated photos; real camera files must confirm them.

## 5. Security review

| Topic | Finding |
|---|---|
| Hardcoded credentials, `eval`, `pickle`, `shell=True` | None found |
| SQL | Parameterized. Two queries build only the `?` list |
| ADB commands | Argument lists; remote paths quoted with `shlex`; `Android/data` and `Android/obb` refused |
| Path traversal on export | Names pass `safe_component`; files are created exclusively |
| Spreadsheet formulas in CSV | Neutralised |
| Untrusted media decoded in the main process | **Open** (ADR-004)**.** Pillow runs in the desktop process; a crash in a native decoder would close the app. See [16-security-architecture.md](16-security-architecture.md) |
| Damaged metadata | Fixed (D-02) |
| Dependency pinning and auditing | Lock file and monthly update requests since 0.6.0; audit open |

## 6. Hardcoded paths and platform dependencies

- `adb.exe` is searched in Settings, `tools\`, `PATH` and the default Android SDK folder. No personal paths are in the code.
- Data folder: `%LOCALAPPDATA%\RecoverX`, or `RECOVERX_DATA_DIR`.
- Windows only: `os.startfile` in Settings and the process-creation flag for ADB.

## 7. Limits of this audit

- exFAT and ext4 were never tested on media written by a real Windows, camera or Linux system.
- No phone was connected. Android statements rest on simulated-phone tests and earlier notes.
- `ui/scenario_art.py`, `ui/pages/scenarios.py`, `ui/pages/android.py`, `reporting/html_report.py` and parts of
  `adb/deep_scan.py`, `adb/deleted_items.py` and `adb/thumbnail_cache.py` were checked by outline, search and tests,
  not read line by line.
