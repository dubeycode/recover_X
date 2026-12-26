"""Validators for ZIP (and Office/ODF packages), MP4/MOV and WAV candidates.

A matching signature proves nothing. These validators check the structure
found by the boundary walker and then go one step further:

- ZIP: every member is decompressed and its CRC-32 compared (``zipfile``),
  read in pieces and bounded by a decompressed-size safety limit.
- MP4: the ``moov`` index is parsed; it must contain a movie header and tracks
  whose chunk offsets point inside the carved bytes. Frames are not decoded.
- WAV: the ``fmt`` chunk must describe a sane stream and the ``data`` chunk must
  fit; PCM files are opened with the standard ``wave`` module.
"""

from __future__ import annotations

import io
import struct
import wave
import zipfile

from recoverx.engines.carving.types import Boundary
from recoverx.core.errors import OperationCancelled
from recoverx.sources.base import ByteSource, SourceStream
from recoverx.utils.cancel import NEVER, CancelToken
from recoverx.validation.status import ValidationResult, ValidationStatus

ZIP_MAX_RATIO = 16  # decompressed bytes allowed per byte of decode budget (zip-bomb guard)
ZIP_LARGE_RATIO = 4  # and per byte of an archive that is itself larger than the budget


def _structure_gate(boundary: Boundary, checks: list[str]) -> ValidationResult | None:
    if not boundary.end_found:
        status = ValidationStatus.INCOMPLETE if boundary.structure_ok else ValidationStatus.CORRUPTED
        return ValidationResult(status, "; ".join(boundary.notes) or "end not found", checks)
    return None


# ---------------------------------------------------------------------- ZIP
def validate_zip(data: ByteSource, boundary: Boundary, max_decode_bytes: int,
                 cancel: CancelToken = NEVER) -> ValidationResult:
    checks = ["signature", "local/central header walk", "end-of-central-directory cross-check"]
    gate = _structure_gate(boundary, checks)
    if gate:
        return gate
    try:
        zf = zipfile.ZipFile(io.BufferedReader(SourceStream(data, cancel), 1 << 20))
    except (zipfile.BadZipFile, OSError, ValueError) as exc:
        return ValidationResult(ValidationStatus.CORRUPTED, f"ZIP directory unreadable: {exc}", checks)
    infos = zf.infolist()
    total = sum(i.file_size for i in infos)
    if total > max(max_decode_bytes * ZIP_MAX_RATIO, data.size * ZIP_LARGE_RATIO):
        return ValidationResult(ValidationStatus.NOT_VALIDATED,
                                f"Members would decompress to {total} bytes, above the safety limit; CRCs not checked.",
                                checks)
    checks.append("member decompression + CRC-32")
    bad: list[str] = []
    skipped = 0
    for info in infos:
        if info.flag_bits & 0x1:
            skipped += 1
            continue
        try:
            with zf.open(info) as fh:
                while fh.read(1 << 20):
                    cancel.raise_if_cancelled()
        except OperationCancelled:
            raise
        except NotImplementedError:
            skipped += 1
        except Exception as exc:  # bad CRC, truncated stream, invalid deflate data
            bad.append(f"{info.filename}: {exc}")
    ext = boundary.extra.get("ext", "zip")
    kind = f"{str(ext).upper()} package" if ext != "zip" else "ZIP archive"
    if bad:
        status = ValidationStatus.CORRUPTED if len(bad) == len(infos) else ValidationStatus.PARTIALLY_VALID
        return ValidationResult(status, f"{kind}: {len(bad)} of {len(infos)} member(s) damaged ({bad[0]}).", checks)
    if not boundary.structure_ok:
        return ValidationResult(ValidationStatus.PARTIALLY_VALID,
                                f"{kind}: members intact, but " + "; ".join(boundary.notes), checks)
    note = f" {skipped} encrypted/unsupported member(s) not checked." if skipped else ""
    return ValidationResult(ValidationStatus.VALIDATED,
                            f"{kind} with {len(infos)} member(s); every checked member decompressed with a matching CRC.{note}",
                            checks, verified=not skipped, unverified=note.strip())


# ---------------------------------------------------------------------- MP4
def _boxes(buf: bytes, start: int, end: int):
    pos = start
    while pos + 8 <= end:
        size, typ = struct.unpack_from(">I4s", buf, pos)
        hdr = 8
        if size == 1:
            if pos + 16 > end:
                return
            size = struct.unpack_from(">Q", buf, pos + 8)[0]
            hdr = 16
        elif size == 0:
            size = end - pos
        if size < hdr or pos + size > end:
            return
        yield typ, pos + hdr, pos + size
        pos += size


def _child(buf: bytes, start: int, end: int, path: list[bytes]) -> list[tuple[int, int]]:
    """All boxes matching ``path`` (e.g. [trak, mdia, minf, stbl, stco]) below [start, end)."""
    found = [(start, end)]
    for name in path:
        nxt = []
        for s, e in found:
            nxt.extend((ps, pe) for typ, ps, pe in _boxes(buf, s, e) if typ == name)
        found = nxt
    return found


def validate_mp4(data: ByteSource, boundary: Boundary, max_decode_bytes: int) -> ValidationResult:
    checks = ["ftyp", "top-level box walk"]
    gate = _structure_gate(boundary, checks)
    if gate:
        return gate
    if not boundary.structure_ok:
        return ValidationResult(ValidationStatus.CORRUPTED, "; ".join(boundary.notes), checks)
    # Locate moov and mdat ranges with a top-level walk that reads only box headers.
    moov: tuple[int, int, int] | None = None  # start, end, header length
    media: list[tuple[int, int]] = []
    pos = 0
    while pos + 8 <= data.size:
        h = data.read_at(pos, 16)
        size, typ = struct.unpack_from(">I4s", h, 0)
        hdr = 8
        if size == 1:
            size, hdr = struct.unpack_from(">Q", h, 8)[0], 16
        if size < hdr:
            break
        if typ == b"moov":
            moov = (pos, pos + size, hdr)
        elif typ == b"mdat":
            media.append((pos + hdr, pos + size))
        pos += size
    if moov is None:
        return ValidationResult(ValidationStatus.CORRUPTED, "no moov box", checks)
    if moov[1] - moov[0] > max(max_decode_bytes, 1 << 20):
        return ValidationResult(ValidationStatus.NOT_VALIDATED, "moov box larger than the decode safety limit.", checks)
    buf = data.read_at(moov[0], moov[1] - moov[0])
    ms, me = moov[2], len(buf)
    checks.append("moov index parse")
    mvhd = _child(buf, ms, me, [b"mvhd"])
    traks = _child(buf, ms, me, [b"trak"])
    if not mvhd or not traks:
        return ValidationResult(ValidationStatus.CORRUPTED, "moov has no movie header or no tracks", checks)
    s = mvhd[0][0]
    if buf[s] == 1:
        timescale, duration = struct.unpack_from(">IQ", buf, s + 20)
    else:
        timescale, duration = struct.unpack_from(">II", buf, s + 12)
    seconds = duration / timescale if timescale else 0.0
    fragmented = bool(_child(buf, ms, me, [b"mvex"]))
    offsets: list[int] = []
    for ts, te in traks:
        for cs, ce in _child(buf, ts, te, [b"mdia", b"minf", b"stbl", b"stco"]):
            n = struct.unpack_from(">I", buf, cs + 4)[0]
            n = min(n, (ce - cs - 8) // 4)
            offsets.extend(struct.unpack_from(f">{n}I", buf, cs + 8))
        for cs, ce in _child(buf, ts, te, [b"mdia", b"minf", b"stbl", b"co64"]):
            n = struct.unpack_from(">I", buf, cs + 4)[0]
            n = min(n, (ce - cs - 8) // 8)
            offsets.extend(struct.unpack_from(f">{n}Q", buf, cs + 8))
    checks.append("chunk offsets inside mdat")
    if not offsets and not fragmented:
        return ValidationResult(ValidationStatus.CORRUPTED, "tracks have no chunk offset table", checks)
    outside = [o for o in offsets if not any(a <= o < b for a, b in media)]
    if outside:
        status = ValidationStatus.INCOMPLETE if max(outside) >= data.size else ValidationStatus.CORRUPTED
        return ValidationResult(status, f"{len(outside)} of {len(offsets)} chunk offsets point outside the media data "
                                        "(file truncated, fragmented on disk, or carved from a different start).", checks)
    return ValidationResult(ValidationStatus.VALIDATED,
                            f"{len(traks)} track(s), {seconds:.1f} s; all {len(offsets)} chunk offsets inside the media data."
                            " Frames not decoded.", checks,
                            unverified="the video and audio data itself is not checked; damaged scenes are possible")


# ---------------------------------------------------------------------- WAV
def validate_wav(data: ByteSource, boundary: Boundary, max_decode_bytes: int) -> ValidationResult:
    checks = ["RIFF/WAVE header", "chunk walk"]
    gate = _structure_gate(boundary, checks)
    if gate:
        return gate
    if not boundary.structure_ok:
        return ValidationResult(ValidationStatus.CORRUPTED, "; ".join(boundary.notes), checks)
    e = boundary.extra
    channels, rate, align, bits = (int(e.get(k, 0)) for k in ("channels", "sample_rate", "block_align", "bits"))
    checks.append("format sanity")
    if not (1 <= channels <= 32 and 1000 <= rate <= 768_000 and align > 0):
        return ValidationResult(ValidationStatus.CORRUPTED,
                                f"implausible format: {channels} channel(s), {rate} Hz, block align {align}", checks)
    data_size = int(e.get("data_size", 0))
    seconds = data_size / (rate * align)
    detail = f"{channels} channel(s), {rate} Hz, {bits}-bit, {seconds:.1f} s"
    if int(e.get("format_tag", 0)) in (1, 0xFFFE) and data.size <= max_decode_bytes:
        checks.append("opened with wave module")
        try:
            with wave.open(io.BytesIO(data.read_at(0, data.size))) as w:
                frames = w.getnframes()
                w.readframes(frames)
        except (wave.Error, EOFError, struct.error) as exc:
            return ValidationResult(ValidationStatus.CORRUPTED, f"{detail}; wave module refused it: {exc}", checks)
    if data_size % align:
        return ValidationResult(ValidationStatus.PARTIALLY_VALID, f"{detail}; data length is not a whole number of frames.",
                                checks)
    return ValidationResult(ValidationStatus.VALIDATED, detail + ". Audio samples not checked for content.", checks,
                            unverified="WAV has no checksum; damaged passages are possible")
