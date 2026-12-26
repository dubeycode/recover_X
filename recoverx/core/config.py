"""Application configuration stored as JSON in the per-user data directory.

Nothing here is customer data. The data directory defaults to
``%LOCALAPPDATA%\\RecoverX`` and can be overridden with ``RECOVERX_DATA_DIR``
(used by the tests to isolate state).
"""

from __future__ import annotations

import getpass
import json
import logging
import os
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

APP_NAME = "RecoverX"
MiB = 1024 * 1024

log = logging.getLogger(__name__)


def default_data_dir() -> Path:
    override = os.environ.get("RECOVERX_DATA_DIR")
    if override:
        return Path(override)
    local = os.environ.get("LOCALAPPDATA")
    if local:
        return Path(local) / APP_NAME
    return Path.home() / f".{APP_NAME.lower()}"


def _default_operator() -> str:
    try:
        return getpass.getuser()
    except Exception:  # getuser can fail in unusual environments
        return "operator"


# (minimum, maximum) accepted for integer settings loaded from disk.
_INT_BOUNDS: dict[str, tuple[int, int]] = {
    "chunk_size": (64 * 1024, 256 * MiB),
    "jpeg_max_bytes": (64 * 1024, 2048 * MiB),
    "png_max_bytes": (64 * 1024, 2048 * MiB),
    "pdf_max_bytes": (64 * 1024, 4096 * MiB),
    "zip_max_bytes": (64 * 1024, 8192 * MiB),
    "mp4_max_bytes": (64 * 1024, 65536 * MiB),
    "wav_max_bytes": (64 * 1024, 8192 * MiB),
    "pdf_update_lookahead": (0, 512 * MiB),
    "max_decode_bytes": (1 * MiB, 1024 * MiB),
    "adb_timeout_seconds": (2, 600),
}


@dataclass
class AppConfig:
    """User-adjustable settings. Unknown or out-of-range values on disk are ignored."""

    data_dir: Path = field(default_factory=default_data_dir)
    operator_name: str = field(default_factory=_default_operator)
    adb_path: str = ""  # empty -> auto-detect
    adb_timeout_seconds: int = 20
    chunk_size: int = 8 * MiB
    jpeg_max_bytes: int = 64 * MiB
    png_max_bytes: int = 64 * MiB
    pdf_max_bytes: int = 256 * MiB
    zip_max_bytes: int = 512 * MiB
    mp4_max_bytes: int = 2048 * MiB
    wav_max_bytes: int = 1024 * MiB
    pdf_update_lookahead: int = 4 * MiB
    max_decode_bytes: int = 64 * MiB
    # Recovered output must go to a different volume than the source by default.
    allow_same_volume_export: bool = False

    @property
    def db_path(self) -> Path:
        return self.data_dir / "recoverx.db"

    @property
    def log_dir(self) -> Path:
        return self.data_dir / "logs"

    @property
    def temp_dir(self) -> Path:
        """Working copies that are only shown, not saved; emptied by RecoverX itself."""
        return self.data_dir / "temp"

    @property
    def config_path(self) -> Path:
        return self.data_dir / "config.json"

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.log_dir.mkdir(parents=True, exist_ok=True)

    @classmethod
    def load(cls, data_dir: Path | None = None) -> AppConfig:
        cfg = cls(data_dir=data_dir or default_data_dir())
        try:
            raw = json.loads(cfg.config_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return cfg
        except (OSError, ValueError) as exc:
            log.warning("config unreadable, using defaults", extra={"fields": {"error": str(exc)}})
            return cfg
        if not isinstance(raw, dict):
            return cfg
        known = {f.name: f for f in fields(cls) if f.name != "data_dir"}
        for key, value in raw.items():
            if key not in known:
                continue
            current = getattr(cfg, key)
            if isinstance(current, bool):
                if isinstance(value, bool):
                    setattr(cfg, key, value)
            elif isinstance(current, int):
                lo, hi = _INT_BOUNDS.get(key, (0, 2**62))
                if isinstance(value, int) and not isinstance(value, bool) and lo <= value <= hi:
                    setattr(cfg, key, value)
            elif isinstance(current, str) and isinstance(value, str):
                setattr(cfg, key, value[:1024])
        return cfg

    def save(self) -> None:
        self.ensure_dirs()
        data = asdict(self)
        data.pop("data_dir")
        tmp = self.config_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.replace(tmp, self.config_path)
