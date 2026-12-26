"""Streaming SHA-256 with progress and cancellation.

What a hash proves: the bytes hashed now are identical to bytes hashed earlier
with the same algorithm. It does not prove a file is complete, authentic or
the original version of what the user lost.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from pathlib import Path

from recoverx.sources.base import ByteSource
from recoverx.utils.cancel import NEVER, CancelToken

ProgressFn = Callable[[int, int], None]  # (bytes_done, bytes_total)

DEFAULT_CHUNK = 4 * 1024 * 1024


def sha256_source(
    source: ByteSource,
    *,
    chunk_size: int = DEFAULT_CHUNK,
    progress: ProgressFn | None = None,
    cancel: CancelToken = NEVER,
) -> str:
    digest = hashlib.sha256()
    total = source.size
    done = 0
    while done < total:
        cancel.raise_if_cancelled()
        block = source.read_at(done, min(chunk_size, total - done))
        if not block:
            break
        digest.update(block)
        done += len(block)
        if progress:
            progress(done, total)
    return digest.hexdigest()


def sha256_bytes(data: bytes) -> str:
    """SHA-256 of an in-memory buffer (small backups written whole, not streamed)."""
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path, *, chunk_size: int = DEFAULT_CHUNK, cancel: CancelToken = NEVER) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            cancel.raise_if_cancelled()
            block = fh.read(chunk_size)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()
