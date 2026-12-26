"""Synthetic fixtures. All test data is generated; no real customer media is used."""

from __future__ import annotations

import io
import os
import random
import struct
import zlib
from pathlib import Path

import pytest
from PIL import Image, PngImagePlugin

# Headless Qt ("offscreen") has no font database of its own; without this, PDFs
# rendered in tests contain only missing-glyph boxes.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_WIN_FONTS = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
if _WIN_FONTS.is_dir():
    os.environ.setdefault("QT_QPA_FONTDIR", str(_WIN_FONTS))


def make_jpeg(w: int = 64, h: int = 48, seed: int = 1, quality: int = 90) -> bytes:
    rnd = random.Random(seed)
    img = Image.linear_gradient("L").resize((w, h)).convert("RGB")
    px = img.load()
    for _ in range(w * h // 8):  # some texture so entropy data has FF00 stuffing
        px[rnd.randrange(w), rnd.randrange(h)] = (rnd.randrange(256), rnd.randrange(256), rnd.randrange(256))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=quality)
    return buf.getvalue()


def make_jpeg_with_embedded_thumbnail() -> bytes:
    """A JPEG whose APP1 segment contains a complete smaller JPEG (like EXIF thumbnails)."""
    main = make_jpeg(80, 60, seed=7)
    thumb = make_jpeg(16, 12, seed=8)
    payload = b"Exif\x00\x00" + thumb
    app1 = b"\xff\xe1" + struct.pack(">H", len(payload) + 2) + payload
    return main[:2] + app1 + main[2:]


def make_png(w: int = 32, h: int = 24, color: tuple[int, int, int] = (10, 120, 200), text: str | None = None) -> bytes:
    img = Image.new("RGB", (w, h), color)
    img.putpixel((1, 1), (255, 0, 0))
    info = None
    if text is not None:
        info = PngImagePlugin.PngInfo()
        info.add_text("Comment", text)
    buf = io.BytesIO()
    img.save(buf, "PNG", pnginfo=info)
    return buf.getvalue()


def make_linearized_pdf(padding: int, declared_length: int | None = None) -> bytes:
    """Linearized-style PDF: linearization dict + first-page trailer with an early %%EOF,
    ``padding`` bytes of page data, then the main body/xref and the final %%EOF."""
    header = b"%PDF-1.5\n%\xe2\xe3\xcf\xd3\n"
    lin = b"9 0 obj\n<< /Linearized 1 /L @@@@@@@@@@ /H [ 0 0 ] /O 3 /E 0 /N 1 /T 0 >>\nendobj\n"
    first = b"xref\n9 1\n0000000016 00000 n \ntrailer\n<< /Size 10 /Root 1 0 R >>\nstartxref\n0\n%%EOF\n"
    line = b"%" + b"p" * 99 + b"\n"
    pad = line * (padding // len(line))
    pdf = make_pdf(prefix=header + lin + first + pad)
    length = len(pdf) if declared_length is None else declared_length
    return pdf.replace(b"@@@@@@@@@@", b"%010d" % length)


def make_pdf(body_text: str = "RecoverX test", prefix: bytes = b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n") -> bytes:
    """Minimal valid PDF with a correct xref table and startxref."""
    stream = f"BT /F1 12 Tf 72 720 Td ({body_text}) Tj ET".encode()
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
    ]
    out = bytearray(prefix)
    offsets = []
    for i, body in enumerate(objs, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    for off in offsets:
        out += b"%010d 00000 n \n" % off
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    return bytes(out)


def append_pdf_update(pdf: bytes) -> bytes:
    """Append an incremental-update section (new xref + startxref + %%EOF)."""
    out = bytearray(pdf)
    obj_off = len(out)
    out += b"5 0 obj\n<< /Producer (update) >>\nendobj\n"
    xref = len(out)
    out += b"xref\n5 1\n%010d 00000 n \ntrailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (obj_off, xref)
    return bytes(out)


def png_chunk(ctype: bytes, data: bytes, good_crc: bool = True) -> bytes:
    crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
    if not good_crc:
        crc ^= 0xDEADBEEF
    return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)


def _box(typ: bytes, payload: bytes) -> bytes:
    return struct.pack(">I", 8 + len(payload)) + typ + payload


def make_mp4(media_bytes: int = 4000, seed: int = 5, brand: bytes = b"isom", moov_first: bool = True) -> bytes:
    """Minimal ISO-BMFF file: ftyp, moov (mvhd + one track with stco) and mdat; chunk offsets point into mdat."""
    media = random.Random(seed).randbytes(media_bytes)
    ftyp = _box(b"ftyp", brand + struct.pack(">I", 0x200) + brand + b"mp41")
    chunks = 4
    csize = media_bytes // chunks

    def build(mdat_payload_start: int) -> bytes:
        mvhd = _box(b"mvhd", bytes(4) + struct.pack(">IIII", 0, 0, 1000, 2500) + bytes(80))
        tkhd = _box(b"tkhd", bytes(4) + bytes(80))
        stco = _box(b"stco", bytes(4) + struct.pack(">I", chunks)
                    + b"".join(struct.pack(">I", mdat_payload_start + i * csize) for i in range(chunks)))
        stsz = _box(b"stsz", bytes(4) + struct.pack(">II", csize, chunks))
        stbl = _box(b"stbl", _box(b"stsd", bytes(8)) + stsz + stco)
        minf = _box(b"minf", stbl)
        mdia = _box(b"mdia", _box(b"mdhd", bytes(24)) + minf)
        return _box(b"moov", mvhd + _box(b"trak", tkhd + mdia))

    if moov_first:
        moov_len = len(build(0))
        moov = build(len(ftyp) + moov_len + 8)
        return ftyp + moov + _box(b"mdat", media)
    start = len(ftyp) + 8
    return ftyp + _box(b"mdat", media) + build(start)


def make_wav(frames: int = 8000, rate: int = 8000, seed: int = 4) -> bytes:
    import wave
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(random.Random(seed).randbytes(frames * 2))
    return buf.getvalue()


def make_zip(members: dict[str, bytes] | None = None, compress: bool = True) -> bytes:
    import zipfile
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED if compress else zipfile.ZIP_STORED) as z:
        for name, data in (members or {"readme.txt": b"RecoverX test archive\n" * 40,
                                       "data/values.csv": b"a,b\n1,2\n" * 300}).items():
            z.writestr(name, data)
    return buf.getvalue()


def make_docx() -> bytes:
    return make_zip({
        "[Content_Types].xml": b'<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>',
        "_rels/.rels": b'<?xml version="1.0"?><Relationships/>',
        "word/document.xml": b'<?xml version="1.0"?><w:document><w:body>RecoverX</w:body></w:document>' * 20,
    })


def noise(n: int, seed: int = 99) -> bytes:
    return random.Random(seed).randbytes(n)


@pytest.fixture
def make() -> dict:
    return {
        "jpeg": make_jpeg, "jpeg_thumb": make_jpeg_with_embedded_thumbnail, "png": make_png, "pdf": make_pdf,
        "pdf_update": append_pdf_update, "noise": noise, "chunk": png_chunk, "pdf_linearized": make_linearized_pdf,
        "mp4": make_mp4, "wav": make_wav, "zip": make_zip, "docx": make_docx,
    }


@pytest.fixture
def data_dir(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> Path:
    d = tmp_path_factory.mktemp("d") / "app"  # short: report folders must fit the Windows path limit on every PC
    monkeypatch.setenv("RECOVERX_DATA_DIR", str(d))
    return d


@pytest.fixture
def out(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Empty folder to save to. Its path is short, unlike tmp_path, which contains the name of the test."""
    return tmp_path_factory.mktemp("o")
