"""WAV (RIFF/WAVE) boundary detection.

The RIFF header states the file length; the chunk list inside (``fmt ``,
``data``, ``LIST``...) must add up to that length.
"""

from __future__ import annotations

import struct

from recoverx.engines.carving.reader import BoundedReader
from recoverx.engines.carving.types import LIMIT_NOTE, Boundary

SIGNATURE = b"RIFF"
_MAX_CHUNKS = 10_000


def _is_chunk_id(cid: bytes) -> bool:
    return len(cid) == 4 and all(0x20 <= c <= 0x7E for c in cid)


def scan_wav(reader: BoundedReader) -> Boundary:
    head = reader.read(0, 12)
    if len(head) < 12 or head[:4] != b"RIFF" or head[8:12] != b"WAVE":
        return Boundary.reject("not a RIFF/WAVE header")
    riff = struct.unpack("<I", head[4:8])[0]
    if riff < 4 + 8 + 16:
        return Boundary.reject("RIFF size too small for a WAV file")
    total = 8 + riff + (riff & 1)
    pos = 12
    extra: dict[str, int | str] = {}
    chunks: list[str] = []
    notes: list[str] = []
    structure_ok = True
    for _ in range(_MAX_CHUNKS):
        reader.cancel.raise_if_cancelled()
        if pos + 8 > min(total, reader.limit):
            break
        h = reader.read(pos, 8)
        cid, size = h[:4], struct.unpack("<I", h[4:8])[0]
        if not _is_chunk_id(cid):
            if not chunks:
                return Boundary.reject("first WAV chunk id is not text")
            structure_ok = False
            notes.append(f"invalid chunk id at +{pos}")
            break
        chunks.append(cid.decode("ascii"))
        if cid == b"fmt " and size >= 16:
            fmt, channels, rate, _bps, align, bits = struct.unpack("<HHIIHH", reader.read(pos + 8, 16))
            extra.update(format_tag=fmt, channels=channels, sample_rate=rate, block_align=align, bits=bits)
        elif cid == b"data":
            extra.update(data_offset=pos + 8, data_size=size)
        if pos + 8 + size > total:
            structure_ok = False
            notes.append(f"chunk '{cid.decode('ascii')}' extends past the RIFF length")
            break
        pos += 8 + size + (size & 1)
    extra["chunks"] = " ".join(chunks[:20])
    if "format_tag" not in extra:
        structure_ok = False
        notes.append("no fmt chunk")
    if "data_size" not in extra and total <= reader.limit:
        structure_ok = False
        notes.append("no data chunk")
    if total > reader.limit:
        extra["length_is_limit"] = 1
        return Boundary(plausible=True, length=reader.limit, end_found=False, structure_ok=structure_ok,
                        notes=notes + [f"RIFF header declares {total} bytes, beyond available data", LIMIT_NOTE],
                        extra=extra)
    if structure_ok and pos != total:
        notes.append(f"chunks end at +{pos}, RIFF length is {total}")
        structure_ok = False
    return Boundary(plausible=True, length=total, end_found=True, structure_ok=structure_ok, notes=notes, extra=extra)
