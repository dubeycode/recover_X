# 06 – C++ architecture

**State: first module works in GitHub Actions** (since 2026-12-26, with and without sanitizers). Windows Smart App
Control on the development PC refuses to load it, so it is only tested there.

`native/cpp` contains one library, `rx_media` (interface version 2), with two jobs, and one program, `rx_rebuild`. They
have no dependencies.

1. **Strict JPEG check** (`src/jpeg_check.cpp`): walk the compressed data of a JPEG and report where it contradicts itself.
2. **Signature search** (`src/signature_scan.cpp`, `rx_find_signatures`): find where JPEG, PNG, PDF, ZIP, MP4 and WAV
   headers start in a block of bytes. It reports exactly what the regular expressions in `engines/carving/carver.py`
   report (same positions, same non-overlap rule); `tests/test_native_scan.py` checks this on random blocks and on whole
   carver runs. It is used by Deep Scan for every 8 MiB block, and Python searches the old way when the module is missing or
   a block has more than 65,536 hits (`CarveSettings.native_search=False` forces the Python way).

**The program `rx_rebuild`** (`src/jpeg_rebuild.cpp`, `src/rebuild_main.cpp`) searches for the pieces of a split photo with
the A* algorithm and a binary heap ([31-photo-rebuild.md](31-photo-rebuild.md)). It is a program, not a function of the
library, because the search takes seconds: it can be stopped at any time, and a crash cannot take RecoverX down.
**State: compiles without warnings; not run yet.** Both versions of the search must give the same pieces
(`tests/test_photo_rebuild.py`).

Parsers, file-structure walkers and validators are not rewritten in C++; they work, and they handle hostile input more
safely in Python. The speed of the search is measured by `python -m tools.benchmark_signature_search` (CI prints it).

- **Interface:** plain C functions (`include/rx_media.h`), called with `ctypes`. It works with any compiler and any
  Python version, so MinGW-w64 is enough and Visual Studio is not needed.
- **Rules:** C++20, no owning raw pointers, `std::span` for all input, no exception crosses the interface, warnings are
  errors.
- **Without the module** RecoverX uses Qt's libjpeg-turbo and its warnings (`validation/jpeg_strict.py`). The result
  detail names the check that ran.
- **Tests:** `tests/jpeg_check_test.cpp` (cut, damaged and random input), `tests/signature_scan_test.cpp` (every type, near misses, brands, limits), `tests/jpeg_rebuild_test.cpp` (split, mixed, missing and damaged pieces), again on Linux with the address and
  undefined-behaviour sanitizers; `tests/test_phase1_integrity.py` through Python.
- **Kept only if** it finds at least as much damage as the Qt check in `tools/measure_damage_detection.py`. It does
  ([22-performance-benchmarks.md](22-performance-benchmarks.md#damage-detection)).
- **Zeros** can be valid codes and fill the right number of blocks. Neither decoder can notice that, so
  `jpeg_strict.py` looks for empty areas itself, whichever check ran.
- **Later candidates, each with its own decision:** video frames, HEIC. Licences (LGPL, patents) come first.
