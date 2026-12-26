# 06 – C++ architecture

**State: first module written, not yet run.** It compiles without warnings with GCC 16 (MinGW-w64). Windows Smart App
Control on the development PC refuses to load it, so its tests run for the first time in GitHub Actions.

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
- **Kept only if** it finds at least as much damage as the Qt check in `tools/measure_damage_detection.py`.
- **Later candidates, each with its own decision:** video frames, HEIC. Licences (LGPL, patents) come first.
