"""Exact-duplicate detection by SHA-256 content hash.

Only byte-identical candidates are duplicates; visually similar images
(resized, re-encoded) are not detected.
"""

from __future__ import annotations

from typing import Generic, TypeVar

K = TypeVar("K")


class DuplicateDetector(Generic[K]):
    def __init__(self) -> None:
        self._first: dict[str, K] = {}

    def check(self, content_hash: str, key: K) -> K | None:
        """Register ``key``; return the key of the first identical item, if any."""
        first = self._first.get(content_hash)
        if first is None:
            self._first[content_hash] = key
        return first
