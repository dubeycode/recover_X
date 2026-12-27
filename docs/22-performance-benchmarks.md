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

## Split photos

`tools/measure_photo_rebuild.py`, 2026-12-27, **Python version**, limit 10 seconds per photo (the application allows 20).
Four generated photos of 2 megapixels per card, all of the same "camera", between text, random data and empty clusters.
Photos put together correctly, 32 KB clusters, three cards:

| JPEG kind | 2 pieces | 3 pieces | 4 pieces in mixed order |
|---|---|---|---|
| Baseline | 12 of 12 | 9 of 12 | 0 of 12 |
| With restart markers | 12 of 12 | 12 of 12 | 12 of 12 |
| Without colour subsampling, own code tables | 12 of 12 | 11 of 12 | 6 of 12 |

- **No wrong photo** was returned in 162 cases with all pieces present and 108 cases with an overwritten piece (random data
  or another photo of the same camera). That is a small sample of generated photos, not a guarantee.
- Every photo that was not found ran out of time. Smaller clusters mean more combinations: 22 of 36 with 16 KB clusters
  (one card), and only 4 of 18 with 4 KB clusters (one card, 20 seconds).
- Six photos of 12 megapixels (1.2 to 2.2 MB, 2 pieces, 32 KB clusters, 20 seconds) were tried with an earlier version: four
  were found and two ran out of time. Real camera photos are often larger.
- The results depend on the speed of the PC. The C++ program has not been measured yet; CI prints its table.

## Not measured

Real cards and drives, real camera photos, images over 1 GiB, CPU and disk use, UI response during a scan, Android
transfer speed, the speed of the C++ module. No speed-up from native code is claimed.

```powershell
.\.venv\Scripts\python.exe -m tools.benchmark_baseline --json baseline.json   # about 30 s
.\.venv\Scripts\python.exe -m tools.measure_damage_detection
```
