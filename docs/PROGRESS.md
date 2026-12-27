# Progress

Source of truth for completed, pending, blocked and verified work. "Verified" means a command was run and its result seen.

| Phase | State | Notes |
|---|---|---|
| 0 – Audit | **Done 2026-12-26** | [Audit](01-existing-system-audit.md) |
| 1 – Core architecture | **Done 2026-12-26** | Report below. D-01 and D-08 to D-10 were fixed early |
| Public repository | **Files done** | Licence chosen by the owner: PolyForm Noncommercial 1.0.0 (ADR-008). Public on GitHub since 2026-12-26 |
| 2 – Native integration | **Partly done** | C++ module and CI run and pass on GitHub since 2026-12-26. Worker process (ADR-004) open. Rust deferred (ADR-002) |
| 3 – Recovery engine | Started | Strict JPEG check done. Split photos (JPEG) are put together since 2026-12-27; the C++ program for it has not run yet. Open: more formats, NTFS, real cards |
| 4 – Performance | Pending | Bulk allocation maps done; parallel search waits for ADR-002 |
| 5 – Android devices | Pending | Needs a test phone for verification |
| 6 – Backup recovery | Pending | Needs sample backups |
| 7 – Access Recovery | Pending | Guidance only (ADR-007) |
| 8 – Device Care | Pending | |
| 9 – Desktop redesign | Started | Screens simplified 2026-12-26 ([design](18-desktop-ui-design.md)). Light theme, scaling and keyboard checks open |
| 10 – Commercial backend | Pending | Needs owner decisions on hosting, payments and what is sold (ADR-008) |
| 11 – Technician center | Pending | Cases and consent already exist as a base |
| 12 – Website and portals | Pending | |
| 13 – Security and regression | Pending | |
| 14 – Release engineering | Started | Portable ZIP done 2026-12-26 (`tools/build_portable.py`) and published as test version, latest v0.6.1. Installer needs a code-signing certificate |

## Needed from the owner

1. Commercial licence terms and a contact address for buyers (Phase 10).
2. On GitHub: switch on private vulnerability reporting, and protect `main` so that CI must pass.
3. An SD card with deliberately deleted test files (FAT32 and exFAT), and real camera photos.

## Phase 1 report

1. **Phase:** 1 – Core architecture, with the defect fixes of Phase 3 and the repository set-up.
2. **Completed:** D-01 to D-10; scan states, checkpoints, pause and continue; source fingerprint; error codes; path rules;
   report fields; settings for all size limits; licence, contribution rules and CI workflow.
3. **Files created:** `services/session.py`, `services/source_identity.py`, `utils/process.py`,
   `validation/jpeg_strict.py`, `recoverx/native/`, `native/cpp/`, three test files, three tools, the repository files.
4. **Files modified:** filesystem parsers, allocation map, carver, recovery engines, validators, services, reports,
   database schema (version 4), SD Card, Settings and About pages, documents.
5. **Architectural decisions:** ADR-008 to ADR-011.
6. **Dependencies added:** none for users. Development: ruff, CMake, Ninja.
7. **Tests executed:** the full suite, `main.py --self-test`, lint, benchmark, damage measurement; a PDF report was
   checked by eye.
8. **Test results:** 326 passed, 12 skipped: 9 need the C++ module, 3 do not apply to grey pictures. With the module, on
   GitHub: 335 passed, 3 skipped. Lint clean.
9. **Benchmark results:** [22-performance-benchmarks.md](22-performance-benchmarks.md). Scans are slightly slower because
   of the strict check; large allocation maps and the Results page are much faster.
10. **Security considerations:** sizes from damaged media are bounded; decoding still runs in the main process.
11. **Known limitations:** [26-known-limitations.md](26-known-limitations.md).
12. **Outstanding bugs:** none known. 28 of 240 generated photos with foreign data were not noticed; they are therefore
    never called complete.
13. **Blockers:** Windows Smart App Control prevents native code from running on the development PC. It was not switched
    off.
14. **Next:** the worker process, then more formats and NTFS.

## Phase 0 report

Audit, defect reproduction, performance baseline and documentation; no product code was changed. 168 tests passed. ADR-001
to ADR-007. Baseline: commit `aedd6c7`, the start of branch `recoverx-2.0`.
