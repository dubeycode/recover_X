"""Path safety: output naming, path length, volume separation and containment checks.

Windows Explorer and many programs cannot open a path of 260 or more characters, and ``adb`` cannot write one. Output
names and folders are therefore shortened to fit instead of creating files the customer cannot open; the manifest
always lists the complete original name and path.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
from collections.abc import Iterable
from pathlib import Path

from recoverx.core.errors import InsufficientStorageError, PathPolicyError

_INVALID_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED = {"CON", "PRN", "AUX", "NUL"} | {f"COM{i}" for i in range(1, 10)} | {f"LPT{i}" for i in range(1, 10)}


MAX_PATH = 250  # longest output path; below the Windows limit of 259 so that a "_1234" suffix still fits
FILE_ROOM = 40  # part of it kept free for the file name when folders are created
MAX_DEST = 160  # longest path of an output folder; leaves room for sub-folders
_LIMITED = os.name == "nt"


def _units(text: str) -> int:
    """Length as Windows counts it (UTF-16 units: most emoji count twice)."""
    return len(text) + sum(1 for c in text if ord(c) > 0xFFFF)


def _cut(text: str, limit: int) -> str:
    text = text[:limit]
    while _units(text) > limit:
        text = text[:-1]
    return text.rstrip(". ")


def shorten(name: str, limit: int) -> str:
    """``name`` in at most ``limit`` characters, keeping its extension (the file type depends on it)."""
    if _units(name) <= limit:
        return name
    stem, dot, ext = name.rpartition(".")
    if dot and stem and 0 < _units(ext) <= 10 and _units(ext) + 2 <= limit:
        return f"{_cut(stem, limit - _units(ext) - 1) or '_'}.{ext}"
    return _cut(name, limit) or "_"


def safe_component(name: str, *, max_len: int = 120, fallback: str = "unnamed") -> str:
    """Turn untrusted text into a single safe Windows file-name component."""
    cleaned = _INVALID_CHARS.sub("_", name).strip().rstrip(". ")
    cleaned = cleaned.replace("..", "_")
    if not cleaned:
        cleaned = fallback
    stem = cleaned.split(".")[0].upper()
    if stem in _RESERVED:
        cleaned = f"_{cleaned}"
    return shorten(cleaned, max_len)


def safe_subdir(root: Path, segments: Iterable[str]) -> Path:
    """``root`` plus untrusted folder names. A folder path that would become too long is replaced by one short folder
    (the last name and a checksum of the whole path, so two different folders never become the same)."""
    parts = [safe_component(s) for s in segments if s]
    if not parts:
        return root
    full = root.joinpath(*parts)
    limit = MAX_PATH - FILE_ROOM
    if not _LIMITED or _units(str(full.absolute())) <= limit:
        return full
    digest = hashlib.sha256("/".join(parts).encode("utf-8", "surrogatepass")).hexdigest()[:8]
    short = root / f"{shorten(parts[-1], 12)}_{digest}"
    return short if _units(str(short.absolute())) <= limit else root


def make_subdir(root: Path, segments: Iterable[str]) -> Path:
    """Create ``safe_subdir(root, segments)``. A saved file can already have the name of a folder that is needed (on the
    card one of them was deleted before the other was made); that folder then gets a number, the file stays."""
    current = root
    for part in safe_subdir(root, segments).relative_to(root).parts:
        for i in range(0, 10_000):
            candidate = current / (part if i == 0 else f"{part}_{i}")
            try:
                candidate.mkdir(exist_ok=True)
            except FileExistsError:
                continue  # a file has this name
            current = candidate
            break
        else:
            raise FileExistsError(f"Could not create a folder for {part!r} in {current}")
    return current


def fits(path: Path) -> bool:
    """Can Windows programs open this path?"""
    return not _LIMITED or _units(str(path.absolute())) <= MAX_PATH


def require_space(dest: Path, needed: int) -> None:
    """Refuse an export that cannot fit, before anything is written."""
    free = shutil.disk_usage(dest).free
    if needed > free:
        raise InsufficientStorageError(f"Not enough free space in {dest}: {needed / 1e6:,.0f} MB are needed and "
                                       f"{free / 1e6:,.0f} MB are free. Choose another drive or select fewer files.")


def is_within(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def _existing_ancestor(path: Path) -> Path:
    p = path.resolve()
    while not p.exists() and p.parent != p:
        p = p.parent
    return p


def same_volume(a: Path, b: Path) -> bool:
    """True when both paths live on the same volume (drive / mount)."""
    pa, pb = _existing_ancestor(a), _existing_ancestor(b)
    try:
        return os.stat(pa).st_dev == os.stat(pb).st_dev
    except OSError:
        return os.path.splitdrive(str(pa))[0].casefold() == os.path.splitdrive(str(pb))[0].casefold()


def create_unique_dir(parent: Path, name: str) -> Path:
    """Create a new directory under ``parent``; never reuses an existing one."""
    base = safe_component(name)
    length = _units(str((parent / base).absolute()))
    if _LIMITED and length > MAX_DEST:
        raise PathPolicyError(f"The path of the destination folder is {length - MAX_DEST} characters too long for "
                              "Windows. Choose a folder with a short path, for example D:\\Recovered.")
    for i in range(0, 10_000):
        candidate = parent / (base if i == 0 else f"{base}_{i}")
        try:
            candidate.mkdir(parents=False, exist_ok=False)
            return candidate
        except FileExistsError:
            continue
    raise FileExistsError(f"Could not create a unique directory for {base!r} in {parent}")


def unused_path(parent: Path, name: str) -> Path:
    """A path below ``parent`` that does not exist yet (``name``, ``name_1``, ...); nothing is created."""
    base = safe_component(name)
    for i in range(0, 10_000):
        candidate = parent / (base if i == 0 else f"{base}_{i}")
        if not candidate.exists():
            return candidate
    raise FileExistsError(f"No free name for {base!r} in {parent}")


def open_new_file(directory: Path, filename: str):
    """Open a new file exclusively ('xb'); adds a numeric suffix on conflicts.

    Returns ``(path, file_object)``. Existing files are never overwritten.
    """
    room = MAX_PATH - _units(str(directory.absolute())) - 1 if _LIMITED else 120
    if room < 16:
        raise PathPolicyError(f"The folder path is too long for Windows: {directory}")
    safe = safe_component(filename, max_len=min(120, room))
    stem, dot, ext = safe.rpartition(".")
    if not dot:
        stem, ext = safe, ""
    for i in range(0, 10_000):
        name = safe if i == 0 else (f"{stem}_{i}.{ext}" if ext else f"{stem}_{i}")
        path = directory / name
        try:
            return path, open(path, "xb")
        except FileExistsError:
            continue
        except PermissionError:
            if not path.is_dir():  # Windows reports a folder of this name as "permission denied"
                raise
    raise FileExistsError(f"Could not create a unique file for {safe!r} in {directory}")
