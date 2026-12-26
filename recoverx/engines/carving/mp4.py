"""MP4 / MOV / 3GP boundary detection (ISO base media file format).

An MP4 file is a sequence of top-level boxes (``size``, ``type``). The walk
starts at the ``ftyp`` box, follows box sizes, and stops at the first bytes
that are not a known top-level box. A file is only complete when its sample
index (``moov``) and its media data (``mdat``) were both inside the walk.

HEIF/HEIC images also start with ``ftyp`` but are excluded by brand in the
carver's header pattern.
"""

from __future__ import annotations

import struct

from recoverx.engines.carving.reader import BoundedReader
from recoverx.engines.carving.types import LIMIT_NOTE, Boundary

TOP_LEVEL = {
    b"ftyp", b"moov", b"mdat", b"free", b"skip", b"wide", b"uuid", b"pdin", b"moof", b"mfra", b"meta",
    b"styp", b"sidx", b"ssix", b"prft", b"emsg", b"udta", b"pnot", b"junk",
}


def _extension(brand: bytes) -> str:
    if brand == b"qt  ":
        return "mov"
    if brand.startswith(b"3gp"):
        return "3gp"
    if brand.startswith(b"3g2"):
        return "3g2"
    if brand in (b"M4A ", b"M4B "):
        return "m4a"
    if brand.startswith(b"M4V"):
        return "m4v"
    return "mp4"


#: Bytes kept of a video whose end and index are both missing. Without the index nothing says how long the file was,
#: and every such header would otherwise claim (and hash) everything up to the size limit.
UNINDEXED_BYTES = 64 << 20


def scan_mp4(reader: BoundedReader, unindexed_bytes: int = UNINDEXED_BYTES) -> Boundary:
    head = reader.read(0, 16)
    if len(head) < 16 or head[4:8] != b"ftyp":
        return Boundary.reject("no ftyp box")
    ftyp_size = struct.unpack(">I", head[:4])[0]
    if not 16 <= ftyp_size <= 4096 or ftyp_size % 4:
        return Boundary.reject("implausible ftyp box size")
    brand = head[8:12]
    ext = _extension(brand)
    pos = 0
    seen: list[bytes] = []

    def extra(**more: int | str) -> dict[str, int | str]:
        return {"brand": brand.decode("latin-1"), "ext": ext, "boxes": " ".join(t.decode("latin-1") for t in seen[:40]),
                **more}

    def complete(at: int) -> Boundary:
        if seen == [b"ftyp"]:
            return Boundary.reject("ftyp box not followed by any other box")
        has_index = b"moov" in seen
        has_media = b"mdat" in seen or b"moof" in seen
        notes = []
        if not has_index:
            notes.append("no moov (sample index) box: players cannot open it without repair")
        if not has_media:
            notes.append("no mdat (media data) box")
        return Boundary(plausible=True, length=at, end_found=True, structure_ok=has_index and has_media,
                        notes=notes, extra=extra())

    def truncated(why: str) -> Boundary:
        length, notes = reader.limit, [f"MP4 end not found: {why}", LIMIT_NOTE]
        if b"moov" not in seen and length > unindexed_bytes:
            length = unindexed_bytes
            notes.append(f"no index (moov) found: only the first {unindexed_bytes >> 20} MiB are kept")
        return Boundary(plausible=True, length=length, end_found=False, structure_ok=True, notes=notes,
                        extra=extra(length_is_limit=1))

    while True:
        reader.cancel.raise_if_cancelled()
        h = reader.read(pos, 16)
        if len(h) < 8:
            if pos == reader.limit and b"moov" in seen and (b"mdat" in seen or b"moof" in seen):
                return complete(pos)  # the last box ends exactly where the available data ends
            return truncated("data ended (source end or size limit)")
        size = struct.unpack(">I", h[:4])[0]
        typ = h[4:8]
        if typ not in TOP_LEVEL:
            return complete(pos)
        header = 8
        if size == 1:
            if len(h) < 16:
                return truncated("64-bit box size cut off")
            size = struct.unpack(">Q", h[8:16])[0]
            header = 16
        elif size == 0:
            return truncated(f"'{typ.decode('latin-1')}' box runs to the end of the original file (size 0)")
        if size < header:
            return Boundary(plausible=True, length=pos, end_found=False, structure_ok=False,
                            notes=[f"box at +{pos} has an invalid size {size}"], extra=extra())
        if pos + size > reader.limit:
            seen.append(typ)
            return truncated(f"'{typ.decode('latin-1')}' box extends beyond available data")
        seen.append(typ)
        pos += size
