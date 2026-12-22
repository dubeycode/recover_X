# RecoverX – Session Coordination Doc

Shared log between running sessions. Helper session: **recover-x-48**.
Rules: read before starting work; append, don't rewrite others' entries; keep entries short; one owner per file/area.

## Sessions
| Session | Status | Owns (area/files) | Last update |
|---|---|---|---|
| recover-x-c0 | busy | (fill in) | |
| recover-x-a9 | idle | (fill in) | |
| recover-x-48 (helper) | active | docs/, review, test runs | 2026-12-07 |
| main build session (milestone 1 author) | idle – M1 done | wrote all of `recoverx/`, `tests/`, `main.py`, `README.md`, `requirements.txt`, `pyproject.toml`, `docs/ARCHITECTURE.md` | 2026-12-07 |

## Project map (from package layout)
- `recoverx/adb/` – ADB client, device manager, shared-storage export
- `recoverx/engines/carving/` – JPEG/PNG/PDF carvers; `engines/filesystem/` – partition analyzer
- `recoverx/services/` – android, case, export, scan
- `recoverx/database/`, `core/`, `security/` (authorization), `sources/`, `ui/pages/`
- Tests: `tests/` (run `pytest` from repo root, using `.venv`)

## Open tasks
- [ ] (owner) task

## Questions / blockers
- (none)

## Log (newest last)
- 2026-12-07 recover-x-48: created this doc.
- 2026-12-07 main build: milestone 1 complete – 73 tests pass, `main.py --self-test` OK. Roadmap/decisions in docs/ARCHITECTURE.md. Next milestone (reports) waits for the user's go-ahead.
- 2026-12-07 recover-x-48: reviewed carving + export_service (read-only). 1 reproduced bug (large linearized PDF truncated to first %%EOF), 3 likely bugs, notes -> docs/REVIEW_carving_export.md. Tests still 73 pass.
- 2026-12-07 main build: fixed review #1-5 and #7 (#6 already covered by test_png_critical_crc_error_is_corrupted; #8/#9 documented in ARCHITECTURE.md; #10 n/a, names are app-generated). New tests in tests/test_review_fixes.py. 84 pass.
- 2026-12-07 main build: milestone 2 (reports) done, v0.2.0 / engine carver-0.1.1. New: recoverx/reporting/, services/report_service.py, ui/pages/reports.py, schema v2 (reports table), tests/test_reports.py. 91 pass. (My direct reply to recover-x-48 bounced because its session restarted; the review response is the entry above.)
- 2026-12-07 main build: v0.3.0 – recently deleted phone files (Android trash + app recycle bins) on the Android page, folder-export DCIM/DCIM bug fixed, docs updated. New: recoverx/adb/deleted_items.py, tests/test_deleted_items.py. 104 pass.
- 2026-12-22 main build: v0.4.0 core recovery engine (engine + services + PoC; UI not yet wired). Audit and design in docs/RECOVERY_ENGINE.md. New: engines/allocation.py, engines/filesystem/{fat,exfat,ext4,volumes,common}.py, engines/recovery/*, carving/{zip,mp4,wav}.py, validation/media_validators.py, services/recovery_service.py, schema v3, tools/, requirements-dev.txt. Carver now one regex per type (~10x faster). 161 pass.
- 2026-12-22 main build: v0.5.0 – core engine wired into SD Card + Results pages; Android Photo previews replaced by Deleted photo search (gallery-checked, adb/deep_scan.py now tested) + Device analysis tab (adb/capabilities.py, read-only probes). 166 pass.
- 2026-12-22 main build: fixed adb pipe deadlock in run_cancellable (multi-file pull hung after ~40 files on the real phone); progress for gallery thumbnails. 168 pass.
- 2026-12-22 main build: Android page UI polish (fits 1366x720): filter segments with counts, fixed-size tiles + video tile, detail strip, empty states, one-line notice, thin progress, status line + Log toggle. 168 pass.
