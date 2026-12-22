"""PNG boundary detection by walking chunks and verifying every CRC-32.

PNG is self-checking: each chunk carries a CRC over its type and data, so a
carved PNG whose chunks all verify is very unlikely to contain foreign bytes.
"""

from __future__ import annotations

import zlib

from recoverx.engines.carving.reader import BLOCK, BoundedReader
from recoverx.engines.carving.types import LIMIT_NOTE, Boundary

SIGNATURE = b"\x89PNG\r\n\x1a\n"
_MAX_CHUNK = 0x7FFFFFFF


def _is_chunk_type(t: bytes) -> bool:
    return len(t) == 4 and all(65 <= c <= 90 or 97 <= c <= 122 for c in t)


def scan_png(reader: BoundedReader) -> Boundary:
    if reader.read(0, 8) != SIGNATURE:
        return Boundary.reject("missing PNG signature")
    pos = 8
    chunks = 0
    crc_failures = 0
    critical_crc_failures = 0
    failed_types: list[str] = []

    def result(length: int, end_found: bool, structure_ok: bool, note: str | None = None) -> Boundary:
        notes = [note] if note else []
        if failed_types:
            notes.append("CRC mismatch in chunk(s): " + ", ".join(failed_types[:10]))
        extra: dict[str, int | str] = {"chunks": chunks, "crc_failures": crc_failures,
                                       "critical_crc_failures": critical_crc_failures}
        if not end_found and length == reader.limit:
            extra["length_is_limit"] = 1
            notes.append(LIMIT_NOTE)
        return Boundary(plausible=True, length=length, end_found=end_found, structure_ok=structure_ok,
                        notes=notes, extra=extra)

    while True:
        reader.cancel.raise_if_cancelled()
        hdr = reader.read(pos, 8)
        if len(hdr) < 8:
            if chunks == 0:
                return Boundary.reject("PNG header not followed by a chunk")
            return result(reader.limit, False, True, "IEND not found: data ended (source end or size limit)")
        length = int.from_bytes(hdr[:4], "big")
        ctype = hdr[4:8]
        if not _is_chunk_type(ctype) or length > _MAX_CHUNK:
            if chunks == 0:
                return Boundary.reject("first PNG chunk header is invalid")
            return result(pos, False, False, f"invalid chunk header at +{pos}")
        if chunks == 0 and (ctype != b"IHDR" or length != 13):
            return Boundary.reject("first PNG chunk is not a 13-byte IHDR")
        if pos + 12 + length > reader.limit:
            return result(reader.limit, False, True, "IEND not found: chunk extends beyond available data")
        crc = zlib.crc32(ctype)
        done = 0
        while done < length:
            reader.cancel.raise_if_cancelled()
            block = reader.read(pos + 8 + done, min(BLOCK, length - done))
            crc = zlib.crc32(block, crc)
            done += len(block)
        stored = int.from_bytes(reader.read(pos + 8 + length, 4), "big")
        if stored != crc & 0xFFFFFFFF:
            crc_failures += 1
            failed_types.append(ctype.decode("ascii"))
            if 65 <= ctype[0] <= 90:  # uppercase first letter = critical chunk
                critical_crc_failures += 1
        chunks += 1
        pos += 12 + length
        if ctype == b"IEND":
            return result(pos, True, True)
