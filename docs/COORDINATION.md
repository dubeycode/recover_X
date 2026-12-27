# Project log

Short history of finished work, newest last. State and next steps: [PROGRESS.md](PROGRESS.md). Released changes:
[CHANGELOG.md](CHANGELOG.md). How to take part: [CONTRIBUTING.md](../CONTRIBUTING.md).

When several people work at the same time, each area of the code has one owner per change; agree on it in the issue.

## Log
- 2026-12-07 milestone 1 complete – 73 tests pass, `main.py --self-test` OK. Roadmap/decisions in docs/ARCHITECTURE.md. Next milestone (reports) waits for the user's go-ahead.
- 2026-12-07 Review of carving and export service: 1 reproduced bug (large linearized PDF truncated to first %%EOF), 3 likely bugs, notes -> docs/REVIEW_carving_export.md. Tests still 73 pass.
- 2026-12-07 fixed review #1-5 and #7 (#6 already covered by test_png_critical_crc_error_is_corrupted; #8/#9 documented in ARCHITECTURE.md; #10 n/a, names are app-generated). New tests in tests/test_review_fixes.py. 84 pass.
- 2026-12-07 milestone 2 (reports) done, v0.2.0 / engine carver-0.1.1. New: recoverx/reporting/, services/report_service.py, ui/pages/reports.py, schema v2 (reports table), tests/test_reports.py. 91 pass.
- 2026-12-07 v0.3.0 – recently deleted phone files (Android trash + app recycle bins) on the Android page, folder-export DCIM/DCIM bug fixed, docs updated. New: recoverx/adb/deleted_items.py, tests/test_deleted_items.py. 104 pass.
- 2026-12-22 v0.4.0 core recovery engine (engine + services + PoC; UI not yet wired). Audit and design in docs/RECOVERY_ENGINE.md. New: engines/allocation.py, engines/filesystem/{fat,exfat,ext4,volumes,common}.py, engines/recovery/*, carving/{zip,mp4,wav}.py, validation/media_validators.py, services/recovery_service.py, schema v3, tools/, requirements-dev.txt. Carver now one regex per type (~10x faster). 161 pass.
- 2026-12-22 v0.5.0 – core engine wired into SD Card + Results pages; Android Photo previews replaced by Deleted photo search (gallery-checked, adb/deep_scan.py now tested) + Device analysis tab (adb/capabilities.py, read-only probes). 166 pass.
- 2026-12-22 fixed adb pipe deadlock in run_cancellable (multi-file pull hung after ~40 files on the real phone); progress for gallery thumbnails. 168 pass.
- 2026-12-22 Android page UI polish (fits 1366x720): filter segments with counts, fixed-size tiles + video tile, detail strip, empty states, one-line notice, thin progress, status line + Log toggle. 168 pass.
- 2026-12-26 RecoverX 2.0, Phase 0: audit, decisions and numbered docs; 15 tests for known defects, tools/benchmark_baseline.py. No product code changed. State: docs/PROGRESS.md.
- 2026-12-26 v0.6.0, Phase 1: D-01 to D-10 fixed, scan sessions, strict JPEG check, optional C++ module, report fields, licence (PolyForm Noncommercial 1.0.0), repository files and CI workflow. 271 pass, 12 skipped.
- 2026-12-26 portable ZIP (tools/build_portable.py, packaging/licenses/, CI step): starts without installed Python; the full test suite also passes on the packaged runtime. Not tried on a second PC.
- 2026-12-26 first CI run fixed: empty areas in JPEG data are noticed (validation/jpeg_strict.py), short test data folder; Pillow 13, pytest 9; setuptools stays below 70 (pyfatfs). 316 pass, 12 skipped; with the C++ module on GitHub 325 pass, 3 skipped.
- 2026-12-26 test version v0.6.0 published as a GitHub pre-release with the portable ZIP.
- 2026-12-26 C++ signature search for Deep Scan (native/cpp/src/signature_scan.cpp, ABI 2, carver `native_search`, tests/test_native_scan.py, tools/benchmark_signature_search.py, CI step). Written without a compiler on the development PC: first compile and test happen in CI. 328 pass, 14 skipped locally.
- 2026-12-26 v0.6.1 published as a GitHub pre-release: one-click adb set-up (adb/platform_tools.py, tests/test_platform_tools.py), phone help dialog, corrected broken/black screen advice. 326 pass, 12 skipped.
- 2026-12-26 simpler UI: Home page, four menu entries + More, one permission question instead of the case form (ui/permission.py), phone page with one status line, technical parts behind switches, Settings limits hidden. New: ui/pages/home.py, ui/permission.py. 333 pass, 14 skipped. Seen only in offscreen renders with test data, not with a real phone.
- 2026-12-26 deleted-photo search saves nothing until Save is clicked (owner's wish): temporary copies in utils/workspace.py, `save_photo_search`, Save button for the shown group. 336 pass, 14 skipped. Not yet tried with a real phone.
- 2026-12-26 contacts, messages and call-log backup (owner's wish; parity with Dr.Fone-style tools, but read-only and honest): adb/personal_data_export.py reads the content providers with `content query` and writes .vcf / .csv, backup_personal_data in services/android_service.py, record_personal_data in services/export_service.py, schema v5 (adb_content export kind), new "Contacts & messages" tab on the Phone page. New: tests/test_personal_data.py. 344 pass, 14 skipped. Not yet tried with a real phone.
- 2026-12-26 deleted-photo search results sorted by type (owner's wish): `CATEGORIES` and `FoundItem.category` in adb/deep_scan.py, type list on the Phone page, one folder per type when saving, `.vcf` files recognised; tab name "Contacts & messages" shown correctly. 346 pass, 14 skipped. Not yet tried with a real phone.
- 2026-12-26 CI fix, tests only: the photo-search and contacts tests save to a short folder (`out` fixture in tests/conftest.py); their paths were 1 character over the Windows limit on the GitHub runner. 346 pass, 14 skipped.
- 2026-12-27 original folders restored when found files are saved (owner's wish): `original_folder` and `original_folders=True` in services/export_service.py, `make_subdir` in utils/paths.py, check box "Keep original folders" on Found files, manifest column original_folder. Fixed: a file named like an existing folder was not saved on Windows. New: tests/test_original_folders.py. 371 pass, 14 skipped. Not yet tried with a real card.
