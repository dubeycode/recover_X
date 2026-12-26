"""Build the portable package: one ZIP that runs on a Windows PC without Python, a compiler or an installation.

    python -m tools.build_portable
    python -m tools.build_portable --out D:\\Packages

The package holds the official embeddable Python (signed by the Python Software Foundation), the Qt and Pillow files
RecoverX uses, and RecoverX itself. Windows Smart App Control refuses an unsigned program such as one made with
PyInstaller, so no program is built here. Qt and Pillow are copied from the environment this script runs in; install
``requirements-lock.txt`` first. See docs/23-build-and-packaging.md.
"""

from __future__ import annotations

import argparse
import compileall
import hashlib
import os
import platform
import py_compile
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from importlib.metadata import distribution
from importlib.util import find_spec
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PYTHON = "3.12.10"
PYTHON_URL = f"https://www.python.org/ftp/python/{PYTHON}/python-{PYTHON}-embed-amd64.zip"
PYTHON_SHA256 = "4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3"

# Only what RecoverX uses. Left out on purpose: Qt add-ons that are not available under the LGPL (the virtual
# keyboard, Charts, ...), Qt WebEngine and the developer tools.
QT_FILES = [
    "__init__.py", "_config.py", "_git_pyside_version.py", "pyside6.abi3.dll", "opengl32sw.dll",
    "QtCore.pyd", "QtGui.pyd", "QtWidgets.pyd", "Qt6Core.dll", "Qt6Gui.dll", "Qt6Widgets.dll", "Qt6Svg.dll",
    "msvcp140*.dll", "vcruntime140*.dll", "concrt140.dll",
    "plugins/platforms/qwindows.dll", "plugins/platforms/qoffscreen.dll", "plugins/styles/*.dll",
    "plugins/iconengines/qsvgicon.dll",
    *(f"plugins/imageformats/q{name}.dll" for name in ("gif", "ico", "jpeg", "svg", "tiff", "webp")),
]
SHIBOKEN_FILES = ["*.py", "*.pyd", "*.dll"]
PILLOW_FILES = ["*.py", "*.pyd"]

START = """@echo off
if not exist "%~dp0runtime\\python\\pythonw.exe" goto missing
start "" "%~dp0runtime\\python\\pythonw.exe" "%~dp0runtime\\app\\main.py"
exit /b 0
:missing
echo RecoverX is not complete. Right-click the ZIP file, choose "Extract All",
echo and start RecoverX.cmd from the extracted folder.
pause
exit /b 1
"""

CHECK = """@echo off
echo Checking RecoverX on this computer...
"%~dp0runtime\\python\\python.exe" "%~dp0runtime\\app\\main.py" --self-test
if errorlevel 1 (echo. & echo PROBLEM: send a picture of this window to the person who gave you RecoverX.) else (echo. & echo Everything works. Start RecoverX.cmd.)
pause
"""

README = """RecoverX {version} - portable version for Windows 10 and 11 (64-bit)

HOW TO START
1. Right-click the ZIP file and choose "Extract All".
2. Open the extracted folder and double-click RecoverX.cmd.

Nothing has to be installed: no Python, no C++, no administrator rights.
If the window does not appear, double-click "Check RecoverX.cmd" and read the message.
If Windows blocks a file, do not switch off its protection. Tell the person who gave you RecoverX.

TO RECOVER A MEMORY CARD
RecoverX reads an image (a complete copy) of the card, not the card itself. Make the image first with an
imaging program, for example FTK Imager: Create Disk Image, type "Raw (dd)". Then open it in RecoverX under
"SD Card Recovery".

IMPORTANT
- Do not save anything on the card or drive you want to recover from.
- Save recovered files on a different drive.
- This is a test version. It has not been tested with real memory cards yet, so keep the original
  card and do not rely on RecoverX as the only way to rescue important files.
- For phones, open "Android Devices" once and click "Set up phone connection". RecoverX then downloads
  the free program "adb" from Google (8 MB). Its licence does not allow it to be included here.
- No USB debugging, or a broken screen? The same page has a help button for that.

RecoverX keeps its settings and results in %LOCALAPPDATA%\\RecoverX.
To remove RecoverX, delete the extracted folder and that folder.

Licence: noncommercial use only, see the "licenses" folder. The Qt libraries (LGPL) are separate files in
runtime\\lib\\PySide6 and may be replaced with your own compatible build.
"""


class BuildError(Exception):
    pass


def embeddable_python(cache: Path) -> Path:
    """The official ZIP, downloaded once; refused unless its checksum is the expected one."""
    path = cache / PYTHON_URL.rsplit("/", 1)[1]
    if not path.is_file():
        cache.mkdir(parents=True, exist_ok=True)
        print(f"downloading {PYTHON_URL}")
        part = path.with_suffix(".part")
        with urllib.request.urlopen(PYTHON_URL, timeout=60) as response, open(part, "wb") as out:
            shutil.copyfileobj(response, out)
        part.replace(path)
    if hashlib.sha256(path.read_bytes()).hexdigest() != PYTHON_SHA256:
        raise BuildError(f"{path} has the wrong checksum; delete it and try again")
    return path


def copy_package(name: str, patterns: list[str], lib: Path) -> None:
    spec = find_spec(name)
    if spec is None or spec.origin is None:
        raise BuildError(f"{name} is missing: pip install -r requirements-lock.txt")
    source = Path(spec.origin).parent
    for pattern in patterns:
        files = sorted(source.glob(pattern))
        if not files:
            raise BuildError(f"{name}: {pattern} not found; this version of {name} is laid out differently")
        for file in files:
            target = lib / name / file.relative_to(source)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(file, target)


def assemble(folder: Path, version: str, cache: Path) -> None:
    runtime = folder / "runtime"
    python, lib, app = runtime / "python", runtime / "lib", runtime / "app"
    with zipfile.ZipFile(embeddable_python(cache)) as z:
        z.extractall(python)
    # With this file Python ignores any other Python, and its settings, on the PC.
    (python / "python312._pth").write_text("python312.zip\n.\n../lib\n../app\n", encoding="ascii")

    copy_package("PySide6", QT_FILES, lib)
    copy_package("shiboken6", SHIBOKEN_FILES, lib)
    copy_package("PIL", PILLOW_FILES, lib)

    shutil.copytree(ROOT / "recoverx", app / "recoverx", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy2(ROOT / "main.py", app)
    if not compileall.compile_dir(str(runtime), quiet=1, stripdir=str(runtime),
                                  invalidation_mode=py_compile.PycInvalidationMode.CHECKED_HASH):
        raise BuildError("a source file could not be compiled")

    licenses = folder / "licenses"
    licenses.mkdir()
    for file in ("LICENSE", "NOTICE", "THIRD_PARTY_NOTICES.md"):
        shutil.copy2(ROOT / file, licenses / f"RecoverX-{file}{'' if '.' in file else '.txt'}")
    for file in (ROOT / "packaging" / "licenses").glob("*.txt"):
        shutil.copy2(file, licenses)
    shutil.copy2(python / "LICENSE.txt", licenses / "Python-LICENSE.txt")
    pillow = distribution("pillow")
    texts = [f for f in pillow.files or [] if f.name == "LICENSE"]
    if not texts:
        raise BuildError("the licence text of Pillow was not found")
    shutil.copy2(str(pillow.locate_file(texts[0])), licenses / "Pillow-LICENSE.txt")

    for name, text in (("RecoverX.cmd", START), ("Check RecoverX.cmd", CHECK),
                       ("READ ME FIRST.txt", README.format(version=version))):
        (folder / name).write_text(text, encoding="ascii", newline="\r\n")


def clean_environment(data: Path) -> dict[str, str]:
    """What a PC without any developer tools has."""
    windows = os.environ["SYSTEMROOT"]
    keep = {k: v for k, v in os.environ.items() if k.upper() in {
        "SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "TEMP", "TMP", "USERPROFILE", "USERNAME", "COMSPEC"}}
    return keep | {"PATH": f"{windows}\\System32;{windows}", "RECOVERX_DATA_DIR": str(data)}


def verify(zip_path: Path) -> None:
    """Unpack the finished ZIP into a new folder and start RecoverX from there."""
    with tempfile.TemporaryDirectory(prefix="rx portable ", ignore_cleanup_errors=True) as tmp:
        with zipfile.ZipFile(zip_path) as z:
            z.extractall(tmp)
        runtime = next(Path(tmp).glob("*/runtime"))
        done = subprocess.run([str(runtime / "python" / "python.exe"), str(runtime / "app" / "main.py"), "--self-test"],
                              cwd=tmp, env=clean_environment(Path(tmp) / "data"), capture_output=True, text=True,
                              timeout=120)
        if done.returncode or "self-test OK" not in done.stdout:
            raise BuildError(f"the package does not start (exit {done.returncode}):\n{done.stdout}{done.stderr}")
        print(done.stdout.strip())


def build(out: Path) -> Path:
    if sys.platform != "win32" or platform.machine() != "AMD64" or sys.version_info[:2] != (3, 12):
        raise BuildError("the package can only be built with 64-bit Python 3.12 on Windows")
    from recoverx import __version__

    name = f"RecoverX-{__version__}-portable"
    out.mkdir(parents=True, exist_ok=True)
    target = out / f"{name}.zip"
    with tempfile.TemporaryDirectory(prefix="rx_build_") as tmp:
        folder = Path(tmp) / name
        assemble(folder, __version__, ROOT / "build" / "downloads")
        part = target.with_suffix(".part")
        with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED) as z:
            for file in sorted(p for p in folder.rglob("*") if p.is_file()):
                z.write(file, file.relative_to(tmp))
    verify(part)
    part.replace(target)
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    target.with_suffix(".zip.sha256").write_text(f"{digest}  {target.name}\n", encoding="ascii", newline="\n")
    print(f"{target}  {target.stat().st_size / 1e6:.0f} MB\nSHA-256 {digest}")
    return target


def main() -> int:
    ap = argparse.ArgumentParser(description="Build the portable RecoverX package.")
    ap.add_argument("--out", type=Path, default=ROOT / "dist")
    try:
        build(ap.parse_args().out)
    except (BuildError, OSError, subprocess.SubprocessError) as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
