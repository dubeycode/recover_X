"""Bounded, block-cached reader over a candidate region of a ``ByteSource``.

Format parsers walk forward from a header using many tiny reads and searches;
this reader serves them from a small cache of 1 MiB blocks so the underlying
image is read roughly once, and it never reads past the per-type size limit.
"""

from __future__ import annotations

import re
from collections import OrderedDict

from recoverx.sources.base import ByteSource
from recoverx.utils.cancel import NEVER, CancelToken

BLOCK = 1 << 20
OVERLAP = 64  # max needle length supported by find()/search()


class BoundedReader:
    def __init__(self, source: ByteSource, start: int, max_len: int, cancel: CancelToken = NEVER) -> None:
        self.source = source
        self.start = start
        #: number of bytes available to the parser (bounded by limit and source end)
        self.limit = max(0, min(max_len, source.size - start))
        self.cancel = cancel
        self._cache: OrderedDict[int, bytes] = OrderedDict()

    def _block(self, index: int) -> bytes:
        blk = self._cache.get(index)
        if blk is not None:
            self._cache.move_to_end(index)
            return blk
        base = index * BLOCK
        blk = self.source.read_at(self.start + base, min(BLOCK + OVERLAP, self.limit - base))
        self._cache[index] = blk
        if len(self._cache) > 3:
            self._cache.popitem(last=False)
        return blk

    def read(self, rel: int, n: int) -> bytes:
        """Read ``n`` bytes at relative offset ``rel`` (shorter at the limit)."""
        if rel < 0 or n <= 0 or rel >= self.limit:
            return b""
        n = min(n, self.limit - rel)
        if n <= OVERLAP:
            index = rel // BLOCK
            blk = self._block(index)
            off = rel - index * BLOCK
            return blk[off : off + n]
        return self.source.read_at(self.start + rel, n)

    def find(self, needle: bytes, rel_from: int, rel_stop: int | None = None) -> int:
        """Relative offset of the first ``needle`` fully inside [from, stop), or -1."""
        if not 0 < len(needle) <= OVERLAP:
            raise ValueError("needle length out of range")
        stop = self.limit if rel_stop is None else min(rel_stop, self.limit)
        pos = max(0, rel_from)
        while pos < stop:
            self.cancel.raise_if_cancelled()
            index = pos // BLOCK
            base = index * BLOCK
            blk = self._block(index)
            i = blk.find(needle, pos - base, min(len(blk), stop - base))
            if i >= 0:
                return base + i
            pos = base + BLOCK
        return -1

    def search(self, pattern: re.Pattern[bytes], rel_from: int, rel_stop: int | None = None) -> tuple[int, bytes] | None:
        """First regex match (start, matched bytes) fully inside [from, stop)."""
        stop = self.limit if rel_stop is None else min(rel_stop, self.limit)
        pos = max(0, rel_from)
        while pos < stop:
            self.cancel.raise_if_cancelled()
            index = pos // BLOCK
            base = index * BLOCK
            blk = self._block(index)
            m = pattern.search(blk, pos - base, min(len(blk), stop - base))
            if m:
                return base + m.start(), m.group(0)
            pos = base + BLOCK
        return None
