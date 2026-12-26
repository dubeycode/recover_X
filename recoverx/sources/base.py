"""The ``ByteSource`` abstraction.

Every engine reads through this interface, which only offers positional reads.
There is deliberately no write method: sources are read-only by construction.
A future native (C++/Rust) reader or a raw-device reader only needs to
implement ``size`` and ``read_at``.
"""

from __future__ import annotations

import io
from abc import ABC, abstractmethod

from recoverx.utils.cancel import NEVER, CancelToken


class ByteSource(ABC):
    """Random-access, read-only sequence of bytes."""

    @property
    @abstractmethod
    def size(self) -> int: ...

    @abstractmethod
    def read_at(self, offset: int, length: int) -> bytes:
        """Return up to ``length`` bytes at ``offset``; shorter only at end of source."""

    def close(self) -> None:  # noqa: B027 - optional hook
        pass

    def __enter__(self) -> ByteSource:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


class BytesSource(ByteSource):
    """In-memory source, used by validators and tests."""

    def __init__(self, data: bytes) -> None:
        self._data = bytes(data)

    @property
    def size(self) -> int:
        return len(self._data)

    def read_at(self, offset: int, length: int) -> bytes:
        if offset < 0 or length < 0:
            raise ValueError("negative offset/length")
        return self._data[offset : offset + length]


class ExtentSource(ByteSource):
    """A file reconstructed from ``(offset, length)`` extents of a parent source.

    Used when filesystem metadata says a file's content sits in several
    non-adjacent places (e.g. an exFAT cluster chain). Reads never go outside
    the listed extents; an extent beyond the parent's end reads short.
    """

    def __init__(self, parent: ByteSource, extents: list[tuple[int, int]]) -> None:
        if any(o < 0 or n < 0 for o, n in extents):
            raise ValueError("negative extent")
        self._parent = parent
        self._extents = [(o, n) for o, n in extents if n > 0]
        self._starts: list[int] = []
        total = 0
        for _, n in self._extents:
            self._starts.append(total)
            total += n
        self._size = total

    @property
    def size(self) -> int:
        return self._size

    @property
    def extents(self) -> list[tuple[int, int]]:
        return list(self._extents)

    def read_at(self, offset: int, length: int) -> bytes:
        if offset < 0 or length < 0:
            raise ValueError("negative offset/length")
        out: list[bytes] = []
        end = min(self._size, offset + length)
        pos = offset
        for (eoff, elen), estart in zip(self._extents, self._starts):
            if pos >= end:
                break
            if estart + elen <= pos:
                continue
            rel = pos - estart
            n = min(elen - rel, end - pos)
            chunk = self._parent.read_at(eoff + rel, n)
            out.append(chunk)
            if len(chunk) < n:  # parent ended inside this extent
                break
            pos += n
        return b"".join(out)


class SliceSource(ByteSource):
    """A window ``[offset, offset+length)`` of another source (no copying)."""

    def __init__(self, parent: ByteSource, offset: int, length: int) -> None:
        if offset < 0 or length < 0:
            raise ValueError("negative offset/length")
        self._parent = parent
        self._offset = offset
        self._length = max(0, min(length, parent.size - offset))

    @property
    def size(self) -> int:
        return self._length

    def read_at(self, offset: int, length: int) -> bytes:
        if offset < 0 or length < 0:
            raise ValueError("negative offset/length")
        if offset >= self._length:
            return b""
        length = min(length, self._length - offset)
        return self._parent.read_at(self._offset + offset, length)


class SourceStream(io.RawIOBase):
    """A ``ByteSource`` as a read-only file object, for libraries that want one. Every read can be cancelled."""

    def __init__(self, source: ByteSource, cancel: CancelToken = NEVER) -> None:
        super().__init__()
        self._source = source
        self._cancel = cancel
        self._pos = 0

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        base = {io.SEEK_SET: 0, io.SEEK_CUR: self._pos, io.SEEK_END: self._source.size}[whence]
        if base + offset < 0:
            raise ValueError("negative seek position")
        self._pos = base + offset
        return self._pos

    def tell(self) -> int:
        return self._pos

    def readinto(self, buffer) -> int:  # type: ignore[override]
        self._cancel.raise_if_cancelled()
        data = self._source.read_at(self._pos, len(buffer))
        buffer[: len(data)] = data
        self._pos += len(data)
        return len(data)
