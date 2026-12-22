"""PDF boundary detection.

A PDF ends with ``%%EOF``; incremental updates append more objects and another
``%%EOF``. We take the first ``%%EOF`` and then extend to a later one only when
it follows within ``update_lookahead`` bytes, is preceded by a ``startxref``
(i.e. looks like an incremental update) and no new ``%PDF-`` header appears in
between. Search also stops at the next ``%PDF-`` header.

Linearized ("Fast Web View") PDFs carry an early first-page ``%%EOF``; their
total length ``/L`` from the linearization dictionary is used instead, but only
when a ``%%EOF`` is actually found at that length.

Limitations: fragmented PDFs, updates larger than the look-ahead window, and
PDFs containing an uncompressed embedded ``%PDF-`` are carved incompletely.
"""

from __future__ import annotations

import re

from recoverx.engines.carving.reader import BoundedReader
from recoverx.engines.carving.types import LIMIT_NOTE, Boundary

SIGNATURE = b"%PDF-"
_HEADER = re.compile(rb"%PDF-[12]\.\d")
_TOKENS = re.compile(rb"%%EOF|%PDF-")
# Linearization dictionary (first object of a "Fast Web View" PDF) and its /L total file length.
_LINEARIZED = re.compile(rb"<<[^>]{0,200}?/Linearized\s+[\d.]+[^>]{0,400}?/L\s+(\d{1,15})\b", re.DOTALL)


def _eol_len(reader: BoundedReader, at: int) -> int:
    tail = reader.read(at, 2)
    if tail.startswith(b"\r\n"):
        return 2
    if tail[:1] in (b"\n", b"\r"):
        return 1
    return 0


def scan_pdf(reader: BoundedReader, update_lookahead: int = 4 * 1024 * 1024) -> Boundary:
    head = reader.read(0, 8)
    if not _HEADER.match(head):
        return Boundary.reject("not a PDF header with a version number")
    version = head[5:8].decode("ascii", "replace")
    hit = reader.search(_TOKENS, 5)
    if hit is None:
        return Boundary(
            plausible=True,
            length=reader.limit,
            end_found=False,
            structure_ok=True,
            notes=["%%EOF not found before source end or size limit", LIMIT_NOTE],
            extra={"version": version, "length_is_limit": 1},
        )
    idx, token = hit
    if token == b"%PDF-":
        return Boundary(
            plausible=True,
            length=idx,
            end_found=False,
            structure_ok=True,
            notes=["another PDF header appears before any %%EOF"],
            extra={"version": version},
        )
    notes: list[str] = []
    linearized = False
    lin = _LINEARIZED.search(reader.read(0, 1024))
    if lin:
        declared = int(lin.group(1))
        if declared > reader.limit:
            return Boundary(
                plausible=True,
                length=reader.limit,
                end_found=False,
                structure_ok=True,
                notes=[f"linearized PDF declares {declared} bytes, beyond the source end or size limit"],
                extra={"version": version, "linearized": 1, "length_is_limit": 1},
            )
        # Trust /L only when a %%EOF really ends there; otherwise fall back to searching.
        if declared > idx and reader.find(b"%%EOF", max(0, declared - 1100), declared + 2) >= 0:
            end = declared
            linearized = True
            notes.append("linearized PDF: length taken from /L and confirmed by %%EOF")
        else:
            notes.append("linearization length /L not confirmed by a %%EOF; used generic search")
    if not linearized:
        end = idx + 5
        end += _eol_len(reader, end)
    updates = 0
    while update_lookahead > 0:
        nxt = reader.search(_TOKENS, end, end + update_lookahead)
        if nxt is None or nxt[1] == b"%PDF-":
            break
        if reader.find(b"startxref", end, nxt[0]) < 0:
            break
        end = nxt[0] + 5
        end += _eol_len(reader, end)
        updates += 1
    return Boundary(
        plausible=True,
        length=end,
        end_found=True,
        structure_ok=True,
        notes=notes + ([f"{updates} incremental update(s) included"] if updates else []),
        extra={"version": version, "incremental_updates": updates, "linearized": int(linearized)},
    )
