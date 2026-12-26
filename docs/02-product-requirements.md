# 02 – Product requirements

The owner's master directive is the full requirement. This page records what the audit found for each objective.

| # | Objective | State | Gap |
|---|---|---|---|
| 1 | Genuine recovery | Exists for FAT, exFAT, ext, 6 format families | NTFS, more formats, real-media checks |
| 2, 3, 6 | Speed, memory, large files | Measured; streaming design | Parallel scan |
| 4, 5, 7 | Accuracy, fewer corrupt outputs, validation | Stricter checks since 0.6.0 | Real camera files; frame checks for videos |
| 8 | Authorized Android devices | Exists for shared storage | More device checks |
| 9, 10 | Images, removable storage | Images only | Direct reading of a card needs its own design; today the user images it first |
| 11 | Backup recovery | Missing | Phase 6 |
| 12 | Forgotten-password assistance | Missing | Phase 7, guidance only |
| 13, 14 | Diagnostics, restoration | Read-only device analysis exists | Phases 7 and 8 |
| 15 | Design | Functional dark UI | Phase 9 |
| 16, 17 | Licensing, technician workflow | Cases and consent exist | Phases 10 and 11 |
| 18, 19 | Documentation, tests | Exist | CI missing |
| 20 | Release pipeline | Missing | Phase 14 |

**Not requirements, by rule:** lock or encryption bypass, factory reset protection bypass, reading private app data,
rooting, or a promise that data can be recovered.
