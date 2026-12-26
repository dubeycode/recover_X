# 06 – C++ architecture

**State: first module works in GitHub Actions** (since 2026-12-26, with and without sanitizers). Windows Smart App
Control on the development PC refuses to load it, so it is only tested there.

`native/cpp` contains one library, `rx_media`, with one job: walk the compressed data of a JPEG and report where it
contradicts itself. It has no dependencies. Parsers and carvers are not rewritten in C++; they work, and they handle
hostile input more safely in Python.

- **Interface:** plain C functions (`include/rx_media.h`), called with `ctypes`. It works with any compiler and any
  Python version, so MinGW-w64 is enough and Visual Studio is not needed.
- **Rules:** C++20, no owning raw pointers, `std::span` for all input, no exception crosses the interface, warnings are
  errors.
- **Without the module** RecoverX uses Qt's libjpeg-turbo and its warnings (`validation/jpeg_strict.py`). The result
  detail names the check that ran.
- **Tests:** `tests/jpeg_check_test.cpp` (cut, damaged and random input), again on Linux with the address and
  undefined-behaviour sanitizers; `tests/test_phase1_integrity.py` through Python.
- **Kept only if** it finds at least as much damage as the Qt check in `tools/measure_damage_detection.py`. It does
  ([22-performance-benchmarks.md](22-performance-benchmarks.md#damage-detection)).
- **Zeros** can be valid codes and fill the right number of blocks. Neither decoder can notice that, so
  `jpeg_strict.py` looks for empty areas itself, whichever check ran.
- **Later candidates, each with its own decision:** video frames, HEIC. Licences (LGPL, patents) come first.
