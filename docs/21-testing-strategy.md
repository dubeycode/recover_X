# 21 – Testing strategy

| Layer | Today | Gap |
|---|---|---|
| Python | 422 tests; lint with ruff | – |
| Proof of concept | Delete → find → export → same SHA-256; negative cases | Real media |
| UI | Headless smoke tests, `main.py --self-test` | Interaction, scaling |
| Android | Simulated phone | Real devices |
| C++ | Test programs (JPEG check, signature search, split photos) and sanitizer job | Split photos: first run in CI |
| Security | Unsafe names, bombs, damaged structures | Fuzzing of the parsers |
| CI | `.github/workflows/ci.yml`: lint, Windows with and without the C++ module, sanitizers | Not run yet: starts with the first push |

Rules:

- Only synthetic data, or media whose owner agreed. No destructive action on a real device.
- A confirmed defect first gets a test that fails. Tests are not skipped or weakened to make the suite pass.
- The tests can run in parallel groups of files; each uses its own temporary folder.

```powershell
.\.venv\Scripts\python.exe -m pytest                            # everything
.\.venv\Scripts\python.exe -m tools.measure_damage_detection    # how reliably damage in photos is noticed
.\.venv\Scripts\python.exe -m tools.measure_photo_rebuild       # how many split photos are put together; run it alone
```

## Accuracy benchmark (Phase 3)

A generated set of files with known hashes, deleted and then partly overwritten in controlled ways. Reported per
filesystem and format: exact, partial, false "complete", missed, duplicates. **The first target is zero damaged files
labelled complete.** Results from generated images are not presented as success rates for real devices.
