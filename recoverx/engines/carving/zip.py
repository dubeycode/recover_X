"""ZIP boundary detection (also DOCX/XLSX/PPTX, ODF, EPUB, APK, JAR).

Walks the archive from its first local file header: each local header gives the
compressed size of its member (or, with a data descriptor, the size is found
after the data), then the central directory, then the End Of Central Directory
record whose counts and offsets must agree with what the walk saw.

Office/ODF/EPUB packages are ZIPs; the extension is refined from member names
(``word/`` -> docx ...) or the ODF/EPUB ``mimetype`` member, stored in
``Boundary.extra['ext']``.

Limitations: a ZIP whose first member is preceded by other data (self-extracting
archives) is carved from the first member; split/spanned archives are not joined.
"""

from __future__ import annotations

import re
import struct

from recoverx.engines.carving.reader import BoundedReader
from recoverx.engines.carving.types import LIMIT_NOTE, Boundary

SIGNATURE = b"PK\x03\x04"
_LOCAL, _CENTRAL, _EOCD = b"PK\x03\x04", b"PK\x01\x02", b"PK\x05\x06"
_Z64_EOCD, _Z64_LOC, _DESCRIPTOR = b"PK\x06\x06", b"PK\x06\x07", b"PK\x07\x08"
_NEXT_RECORD = re.compile(rb"PK(?:\x07\x08|\x03\x04|\x01\x02|\x05\x06)")
# Compression methods defined by APPNOTE.TXT (0-20, 93-99).
_METHODS = set(range(0, 21)) | set(range(93, 100))
_MAX_DESCRIPTOR_TRIES = 64
_ODF_MIME = {
    b"application/vnd.oasis.opendocument.text": "odt",
    b"application/vnd.oasis.opendocument.spreadsheet": "ods",
    b"application/vnd.oasis.opendocument.presentation": "odp",
    b"application/epub+zip": "epub",
}


def _extension(names: list[bytes], mimetype: bytes | None) -> str:
    if mimetype:
        for prefix, ext in _ODF_MIME.items():
            if mimetype.startswith(prefix):
                return ext
    if b"[Content_Types].xml" in names:
        tops = {n.split(b"/", 1)[0] for n in names}
        if b"word" in tops:
            return "docx"
        if b"xl" in tops:
            return "xlsx"
        if b"ppt" in tops:
            return "pptx"
    if b"AndroidManifest.xml" in names and b"classes.dex" in names:
        return "apk"
    if b"META-INF/MANIFEST.MF" in names:
        return "jar"
    return "zip"


def _zip64_sizes(extra: bytes, usize: int, csize: int) -> tuple[int, int]:
    pos = 0
    while pos + 4 <= len(extra):
        hid, hlen = struct.unpack_from("<HH", extra, pos)
        if hid == 0x0001:
            body = extra[pos + 4 : pos + 4 + hlen]
            i = 0
            if usize == 0xFFFFFFFF and i + 8 <= len(body):
                usize = struct.unpack_from("<Q", body, i)[0]
                i += 8
            if csize == 0xFFFFFFFF and i + 8 <= len(body):
                csize = struct.unpack_from("<Q", body, i)[0]
            return usize, csize
        pos += 4 + hlen
    return usize, csize


def scan_zip(reader: BoundedReader) -> Boundary:
    pos = 0
    locals_ = centrals = 0
    first_central: int | None = None
    central_end = 0
    names: list[bytes] = []
    mimetype: bytes | None = None
    notes: list[str] = []

    def truncated(why: str) -> Boundary:
        if locals_ == 0:
            return Boundary.reject(f"ZIP header not followed by a complete member ({why})")
        # ``walked``: bytes proven to belong to this archive (its members' headers lie inside them).
        return Boundary(plausible=True, length=reader.limit, end_found=False, structure_ok=True,
                        notes=[f"End of central directory not found: {why}", LIMIT_NOTE],
                        extra={"members": locals_, "length_is_limit": 1, "walked": min(pos, reader.limit),
                               "ext": _extension(names, mimetype)})

    def broken(at: int, why: str) -> Boundary:
        if locals_ == 0:
            return Boundary.reject(f"invalid ZIP structure right after header ({why})")
        return Boundary(plausible=True, length=at, end_found=False, structure_ok=False,
                        notes=[f"Structure broken at +{at}: {why}"],
                        extra={"members": locals_, "walked": at, "ext": _extension(names, mimetype)})

    while True:
        reader.cancel.raise_if_cancelled()
        sig = reader.read(pos, 4)
        if len(sig) < 4:
            return truncated("data ended (source end or size limit)")
        if sig == _LOCAL:
            if centrals:
                return broken(pos, "local header after the central directory started")
            h = reader.read(pos, 30)
            if len(h) < 30:
                return truncated("local header cut off")
            ver, flags, method, _t, _d, _crc, csize, usize, nlen, xlen = struct.unpack_from("<HHHHHIIIHH", h, 4)
            if (ver & 0xFF) > 63 or method not in _METHODS or nlen == 0:
                return broken(pos, "implausible local header (version, method or empty name)")
            name = reader.read(pos + 30, nlen)
            extra = reader.read(pos + 30 + nlen, xlen)
            if len(name) < nlen or len(extra) < xlen:
                return truncated("member name cut off")
            data_start = pos + 30 + nlen + xlen
            usize, csize = _zip64_sizes(extra, usize, csize)
            zip64 = csize > 0xFFFFFFFF or usize > 0xFFFFFFFF
            if flags & 0x08 and csize == 0:
                # Sizes are only in the data descriptor after the data: find the next record and check the size.
                nxt = _find_descriptor_end(reader, data_start, zip64)
                if nxt is None:
                    return truncated("data descriptor of a streamed member not found")
                pos = nxt
            else:
                pos = data_start + csize
                if pos > reader.limit:
                    return truncated("member data extends beyond available data")
                if flags & 0x08:
                    pos += (4 if reader.read(pos, 4) == _DESCRIPTOR else 0) + (20 if zip64 else 12)
            if locals_ == 0 and name == b"mimetype" and method == 0:
                mimetype = reader.read(data_start, 64)
            locals_ += 1
            if len(names) < 4096:
                names.append(name)
            continue
        if sig == _CENTRAL:
            h = reader.read(pos, 46)
            if len(h) < 46:
                return truncated("central directory header cut off")
            nlen, xlen, clen = struct.unpack_from("<HHH", h, 28)
            if first_central is None:
                first_central = pos
            pos += 46 + nlen + xlen + clen
            central_end = pos
            centrals += 1
            continue
        if sig == _Z64_EOCD:
            h = reader.read(pos + 4, 8)
            if len(h) < 8:
                return truncated("ZIP64 end record cut off")
            pos += 12 + struct.unpack("<Q", h)[0]
            continue
        if sig == _Z64_LOC:
            pos += 20
            continue
        if sig == _EOCD:
            h = reader.read(pos, 22)
            if len(h) < 22:
                return truncated("end of central directory record cut off")
            _disk, _cddisk, _n_disk, n_total, cd_size, cd_off, clen = struct.unpack_from("<HHHHIIH", h, 4)
            end = pos + 22 + clen
            if end > reader.limit:
                return truncated("archive comment extends beyond available data")
            ok = True
            if first_central is None:
                ok = False
                notes.append("no central directory entries")
            else:
                if n_total != 0xFFFF and n_total != centrals:
                    ok = False
                    notes.append(f"end record lists {n_total} entries, walk found {centrals}")
                if cd_off != 0xFFFFFFFF and cd_off != first_central:
                    ok = False
                    notes.append("central directory offset in end record does not match (data before the archive?)")
                if cd_size != 0xFFFFFFFF and cd_size != central_end - first_central:
                    ok = False
                    notes.append("central directory size in end record does not match")
            if centrals != locals_:
                ok = False
                notes.append(f"{locals_} local headers but {centrals} central entries")
            return Boundary(plausible=True, length=end, end_found=True, structure_ok=ok, notes=notes,
                            extra={"members": locals_, "ext": _extension(names, mimetype)})
        return broken(pos, "unexpected bytes where a ZIP record should start")


def _find_descriptor_end(reader: BoundedReader, data_start: int, zip64: bool) -> int | None:
    """Offset just after the data descriptor of a streamed member, verified by its compressed size."""
    search_from = data_start
    dlen = 20 if zip64 else 12
    for _ in range(_MAX_DESCRIPTOR_TRIES):
        hit = reader.search(_NEXT_RECORD, search_from)
        if hit is None:
            return None
        at, token = hit
        if token == _DESCRIPTOR:
            body = reader.read(at + 4, dlen)
            csize = struct.unpack_from("<Q" if zip64 else "<I", body, 4)[0] if len(body) == dlen else -1
            if csize == at - data_start:
                return at + 4 + dlen
        else:  # a header directly after a descriptor without signature
            body = reader.read(at - dlen, dlen) if at - dlen >= data_start else b""
            if len(body) == dlen:
                csize = struct.unpack_from("<Q" if zip64 else "<I", body, 4)[0]
                if csize == at - dlen - data_start:
                    return at
        search_from = at + 1
    return None
