# 28 – Development roadmap

Order follows section 32 of the directive. State: [PROGRESS.md](PROGRESS.md).

| Phase | Result | Done when |
|---|---|---|
| 1 ✅ | Error codes, session states, checkpoints, source identity, limits for damaged metadata, path fixes | D-02 to D-07 tests pass without markers; resume gives the same results as an uninterrupted scan |
| 2 | C++ JPEG check, CI, worker process | CI builds and tests it; a killed worker does not stop the app |
| 3 | Strict media checks, integrity label, more formats, NTFS, accuracy benchmark | D-01 and D-08 tests pass ✅; no damaged file labelled complete in the benchmark; one real FAT32 and one real exFAT card checked |
| 4 | Parallel signature search | ADR-002 condition met, or the module is dropped |
| 5 | Device service | Checked on at least two phone brands |
| 6 | Backup Center | Each format has samples and damage tests |
| 7 | Access Recovery | Every procedure has a checked official source |
| 8 | Device Care | Read-only; checked on real phones |
| 9 | New UI, light and dark | D-09 fixed ✅; keyboard and scaling checks done |
| 10 | Backend and licences | Offline and failure tests pass |
| 11 | Technician Center | Customer data can be deleted |
| 12 | Website and portals | Claims match the known limitations |
| 13 | Security and regression | No open critical or high defect |
| 14 | Installer and signed updates | Tested on clean Windows 10 and 11 |
