"""Build the optional native module and program, run their tests and put them where the application loads them from.

    python -m tools.build_native
    python -m tools.build_native --skip-tests

Needs a C++20 compiler: MinGW-w64 on Windows, GCC or Clang elsewhere. CMake and Ninja come from
``requirements-dev.txt``. No administrator rights are needed. Windows with Smart App Control switched on refuses
unsigned programs, which includes a module built here; the application then simply works without it (see
docs/08-native-bridge-design.md).
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CPP = ROOT / "native" / "cpp"
TARGET = ROOT / "recoverx" / "native" / "bin"
WINDOWS = os.name == "nt"
SUFFIX = ".dll" if WINDOWS else (".dylib" if sys.platform == "darwin" else ".so")


class BuildError(Exception):
    pass


def tool(name: str, *preferred: Path | None) -> str | None:
    """Full path of a program: the ``preferred`` folders first, then PATH, then this Python environment."""
    file = name + (".exe" if WINDOWS else "")
    for folder in filter(None, preferred):
        if (folder / file).is_file():
            return str(folder / file)
    here = Path(sys.executable).parent / file
    return shutil.which(name) or (str(here) if here.is_file() else None)


def mingw_bin() -> Path | None:
    """The bin folder of a MinGW-w64 installed with winget (winget does not always add it to PATH)."""
    found = shutil.which("g++")
    if found:
        return Path(found).parent
    packages = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Packages"
    hits = sorted(packages.glob("BrechtSanders.WinLibs*/mingw64/bin/g++.exe"))
    return hits[-1].parent if hits else None


def run(cmd: list[str], cwd: Path, env: dict[str, str]) -> None:
    print("+", " ".join(cmd), flush=True)
    try:
        code = subprocess.run(cmd, cwd=cwd, env=env).returncode
    except OSError as exc:  # for example refused by Smart App Control
        raise BuildError(f"{Path(cmd[0]).name} could not be started: {exc}") from exc
    if code:
        raise BuildError(f"{Path(cmd[0]).stem} failed")


def install(built: Path, name: str) -> None:
    if not built.is_file():
        raise BuildError(f"the build did not produce {built}")
    TARGET.mkdir(parents=True, exist_ok=True)
    try:
        shutil.copy2(built, TARGET / name)
    except PermissionError as exc:
        raise BuildError(f"{name} is in use; close RecoverX and build again") from exc
    print(f"installed {TARGET / name}")


def build_cpp(env: dict[str, str], test: bool) -> None:
    gnu = mingw_bin() if WINDOWS else None
    cmake, ninja = tool("cmake", gnu), tool("ninja", gnu)  # MinGW packages usually bring matching versions
    if not cmake or not ninja:
        raise BuildError("CMake or Ninja is missing: pip install -r requirements-dev.txt")
    build = CPP / "build"
    args = [cmake, "-S", str(CPP), "-B", str(build), "-G", "Ninja", f"-DCMAKE_MAKE_PROGRAM={ninja}",
            "-DCMAKE_BUILD_TYPE=Release"]
    if gnu:
        args.append(f"-DCMAKE_CXX_COMPILER={(gnu / 'g++.exe').as_posix()}")
    run(args, CPP, env)
    run([cmake, "--build", str(build)], CPP, env)
    if test:
        run([str(Path(cmake).with_name("ctest" + (".exe" if WINDOWS else ""))), "--test-dir", str(build),
             "--output-on-failure"], CPP, env)
    program = "rx_rebuild" + (".exe" if WINDOWS else "")
    for name in (f"rx_media{SUFFIX}", program):
        install(build / name, name)


def main() -> int:
    ap = argparse.ArgumentParser(description="Build RecoverX's native module.")
    ap.add_argument("--skip-tests", action="store_true")
    a = ap.parse_args()
    env = dict(os.environ)
    if WINDOWS and (gnu := mingw_bin()):
        env["PATH"] = f"{gnu}{os.pathsep}{env['PATH']}"
    try:
        build_cpp(env, not a.skip_tests)
    except BuildError as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
