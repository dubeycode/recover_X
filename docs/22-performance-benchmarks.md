# 22 – Performance and damage detection

Measured 2026-12-26: Python 3.12.10, Intel Core i5-13420H (12 logical CPUs), 15.7 GB RAM, Windows 11. Median of 3 runs
unless noted. Synthetic data; files were in the system cache, so **these numbers measure the engine, not a disk or card
reader**.

## Speed (`tools/benchmark_baseline.py`)

| Measurement | 0.5.0 | 0.6.0 |
|---|---|---|
| Deep Scan, 256 MiB FAT32 card, 50 deleted and 50 existing photos | 185 MiB/s | 175 MiB/s |
| Quick Scan of the same card (50 files, full decode) | 0.33 s | 0.51 s |
| Peak memory, Deep Scan / Quick Scan | 43 / 31 MiB | 56 / 45 MiB |
| Allocation map, 2.1 million clusters (1 run) | 0.38 s | 0.13 s |
| Allocation map, 8.4 million clusters, and counting free ones (1 run) | 1.8 s + 0.9 s | 0.67 s + 0.15 s |
| Cancel delay during signature search, longest | 23 ms | 19 ms |
| 16 video headers without an end in 128 MiB | 2.1 s | 1.12 s |
| Results page, 10,000 rows: window blocked | about 3 s | 0.42 s |

The strict JPEG check decodes each photo a second time. That is why scans are slightly slower and use more memory; it was
accepted because it finds the damage below. Signature search alone (351–395 MiB/s) and SHA-256 (1,312 MiB/s) were
measured with 0.5.0 only.

Many card readers and USB sticks deliver less than 175 MiB/s, so a faster engine would not shorten those scans. Images on
an SSD would benefit. The best chance is parallel work (ADR-002).

## Damage detection

`tools/measure_damage_detection.py`: 60 generated photos per JPEG kind, each damaged in several ways. Check: Qt's
libjpeg-turbo warnings and the search for empty areas.

| JPEG kind | Part zeroed | Random bytes | Data of another photo | Undamaged photos flagged |
|---|---|---|---|---|
| Baseline | 240 of 240 | 240 of 240 | **212 of 240** | 0 of 60 |
| With restart markers | 240 of 240 | 240 of 240 | 240 of 240 | 0 of 60 |
| Progressive | 239 of 240 | 240 of 240 | 240 of 240 | 0 of 60 |

The C++ module, measured in GitHub Actions, noticed 215 of 240 baseline photos with data of another photo and 240 of 240
zeroed progressive photos; the other figures are the same.

The first CI run showed that this table alone was too optimistic about zeros: in very detailed photos, zeros can fill as
many blocks as the data they replaced. In a separate check with 30 such photos, zeros in three places each, 35 of 90
cases passed Qt's check. The search for empty areas closes this gap for baseline photos with standard tables.

So a check without findings is not proof. RecoverX says "no damage found" and never "complete" for a JPEG. These are
generated photos, not a success rate for real cards.

## Not measured

Real cards and drives, real camera photos, images over 1 GiB, CPU and disk use, UI response during a scan, Android
transfer speed, the speed of the C++ module. No speed-up from native code is claimed.

```powershell
.\.venv\Scripts\python.exe -m tools.benchmark_baseline --json baseline.json   # about 30 s
.\.venv\Scripts\python.exe -m tools.measure_damage_detection
```
