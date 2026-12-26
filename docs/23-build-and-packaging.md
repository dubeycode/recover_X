# 23 – Build and packaging

**State: a portable ZIP can be built and works on the development PC and on GitHub's Windows computers.
Version 0.6.0 also started on a second PC. No installer.**

| Tool | On the development PC (2026-12-26) |
|---|---|
| Python 3.12.10, Node 24.22, ADB (platform-tools 37.0.1) | ✅ |
| MinGW-w64 GCC 16.2 (WinLibs, installed with winget, no administrator rights) | ✅ compiles |
| CMake, GNU Rust compiler, and any program or DLL built here | ❌ refused by Windows Smart App Control |
| Visual Studio Build Tools | Not installed and not needed |

Windows Smart App Control blocks unsigned programs. It stays switched on. Native code is therefore built and tested by
GitHub Actions (`.github/workflows/ci.yml`).

```powershell
winget install --id BrechtSanders.WinLibs.POSIX.UCRT     # compiler
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m tools.build_native
```

## Portable package

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-lock.txt
.\.venv\Scripts\python.exe -m tools.build_portable      # dist\RecoverX-<version>-portable.zip and its SHA-256
```

- Contents: the official embeddable Python (checksum pinned), the Qt and Pillow files RecoverX uses, RecoverX, licence
  texts, `RecoverX.cmd`, `Check RecoverX.cmd` and a short instruction. About 46 MB, 10 seconds to build.
- The script unpacks the finished ZIP into a new folder and runs the self-test there without the PC's `PATH`. It keeps
  the ZIP only if that works.
- A trial build with PyInstaller 6.22 worked, but Smart App Control refused to start the unsigned `RecoverX.exe`. The
  portable package starts because its Python and Qt files are signed by their makers.
- `adb` is not included: Google's SDK licence forbids passing it on. The app downloads it on request (ADR-012).
- The C++ module is optional and is included only if it was built before.
- Open: Windows may warn about or refuse the `.cmd` files after a download from the internet. That needs a test on
  another PC; a signed launcher solves it.

## Plan

- Phase 14: `build-desktop.ps1`, `package-release.ps1`, `verify-release.ps1`; installer, checksums, bill of materials.
- The installer contains the files of the portable package and a signed launcher.
- The installer is tested on clean Windows 10 and 11 systems before release.
