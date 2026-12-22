"""JPEG boundary detection by walking the marker structure.

Rather than searching for the first ``FF D9`` after ``FF D8`` (which stops
early inside EXIF thumbnails), we follow segment lengths until Start-of-Scan,
skip entropy-coded data (stuffed ``FF 00`` and restart markers), handle
progressive files with multiple scans, and stop at End-of-Image.

Limitation: a fragmented JPEG whose middle was overwritten may still parse;
structure walking cannot detect substituted entropy data.
"""

from __future__ import annotations

import re

from recoverx.engines.carving.reader import BoundedReader
from recoverx.engines.carving.types import LIMIT_NOTE, Boundary

SIGNATURE = b"\xff\xd8\xff"
# Next real marker inside entropy-coded data: FF followed by anything except
# 00 (byte stuffing), D0-D7 (restart markers) or FF (fill byte).
_MARKER = re.compile(rb"\xff[^\x00\xd0-\xd7\xff]")
_SOF = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}


def scan_jpeg(reader: BoundedReader) -> Boundary:
    if reader.read(0, 3) != SIGNATURE:
        return Boundary.reject("missing JPEG SOI signature")
    pos = 2
    segments = 0
    seen_sof = False
    scans = 0

    def truncated(at: int, why: str) -> Boundary:
        if segments < 2 and scans == 0:
            return Boundary.reject(f"no valid JPEG segment after header ({why})")
        length = min(max(at, 0), reader.limit)
        notes = [f"End-of-Image marker not found: {why}"]
        extra: dict[str, int | str] = {"segments": segments, "scans": scans}
        if length == reader.limit:
            extra["length_is_limit"] = 1
            notes.append(LIMIT_NOTE)
        return Boundary(plausible=True, length=length, end_found=False, structure_ok=True, notes=notes, extra=extra)

    def broken(at: int, why: str) -> Boundary:
        if segments < 2 and scans == 0:
            return Boundary.reject(f"invalid JPEG structure right after header ({why})")
        return Boundary(
            plausible=True,
            length=at,
            end_found=False,
            structure_ok=False,
            notes=[f"Structure broken at +{at}: {why}"],
            extra={"segments": segments, "scans": scans},
        )

    while True:
        reader.cancel.raise_if_cancelled()
        mk = reader.read(pos, 2)
        if len(mk) < 2:
            return truncated(reader.limit, "data ended (source end or size limit)")
        if mk[0] != 0xFF:
            return broken(pos, f"expected marker, found 0x{mk[0]:02X}")
        m = mk[1]
        if m == 0xFF:  # fill byte
            pos += 1
            continue
        if m == 0xD9:  # EOI
            if not scans:
                return broken(pos, "End-of-Image before any scan data")
            return Boundary(
                plausible=True,
                length=pos + 2,
                end_found=True,
                structure_ok=seen_sof,
                notes=[] if seen_sof else ["no Start-of-Frame segment seen"],
                extra={"segments": segments, "scans": scans},
            )
        if 0xD0 <= m <= 0xD7 or m == 0x01:  # standalone markers
            pos += 2
            continue
        if m == 0x00 or m == 0xD8:
            return broken(pos, f"invalid marker 0xFF{m:02X}")
        lb = reader.read(pos + 2, 2)
        if len(lb) < 2:
            return truncated(reader.limit, "segment header cut off")
        seglen = int.from_bytes(lb, "big")
        if seglen < 2:
            return broken(pos, "segment length < 2")
        segments += 1
        if m in _SOF:
            seen_sof = True
        pos += 2 + seglen
        if pos > reader.limit:
            return truncated(reader.limit, "segment extends beyond available data")
        if m != 0xDA:
            continue
        # Entropy-coded data after SOS: find the next real marker.
        scans += 1
        hit = reader.search(_MARKER, pos)
        if hit is None:
            return truncated(reader.limit, "scan data has no terminating marker")
        pos = hit[0]
