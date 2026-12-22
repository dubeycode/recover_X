"""Path safety: output naming, volume separation and containment checks."""

from __future__ import annotations

import os
import re
from pathlib import Path

_INVALID_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED = {"CON", "PRN", "AUX", "NUL"} | {f"COM{i}" for i in range(1, 10)} | {f"LPT{i}" for i in range(1, 10)}


def safe_component(name: str, *, max_len: int = 120, fallback: str = "unnamed") -> str:
    """Turn untrusted text into a single safe Windows file-name component."""
    cleaned = _INVALID_CHARS.sub("_", name).strip().rstrip(". ")
    cleaned = cleaned.replace("..", "_")
    if not cleaned:
        cleaned = fallback
    stem = cleaned.split(".")[0].upper()
    if stem in _RESERVED:
        cleaned = f"_{cleaned}"
    return cleaned[:max_len]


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
    safe = safe_component(filename)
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
    raise FileExistsError(f"Could not create a unique file for {safe!r} in {directory}")
