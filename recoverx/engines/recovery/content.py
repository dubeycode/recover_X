"""File Validation Engine for reconstructed content.

Given the bytes a metadata record points to (an ``ExtentSource``), decide what
they are and whether they hold together:

1. hash every byte (SHA-256) and detect blank content (all 0x00 / all 0xFF);
2. identify the format from the content's own header (never from the name);
3. walk its structure and run the format validator (same code as carving);
4. compare with the extension the metadata claims: a ``.jpg`` whose first
   cluster does not start with a JPEG header was overwritten or mis-addressed;
5. plain-text files get a light check (decodes as text, no NUL bytes).
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, replace

from recoverx.engines.carving.carver import CarveSettings, boundary_for, sniff_type
from recoverx.engines.carving.reader import BoundedReader
from recoverx.engines.carving.types import FileType
from recoverx.sources.base import ByteSource, SliceSource
from recoverx.utils.cancel import NEVER, CancelToken
from recoverx.validation.status import ValidationResult, ValidationStatus
from recoverx.validation.validator import validate_candidate

TEXT_EXTENSIONS = {"txt", "csv", "log", "md", "json", "xml", "html", "htm", "ini", "cfg", "yaml", "yml", "srt",
                   "vcf", "py", "c", "h", "js", "css", "sql"}
TEXT_CHECK_BYTES = 1 << 20
TEXT_UNVERIFIED = "plain text has no checksum; whether every line is original cannot be proven"


@dataclass
class ContentCheck:
    file_type: str  # FileType value, "text" or "unknown"
    extension: str
    validation: ValidationResult
    end_found: bool
    blank: str | None
    sha256: str


def _hash_and_blank(data: ByteSource, cancel: CancelToken) -> tuple[str, str | None]:
    h = hashlib.sha256()
    zero = ff = True
    pos = 0
    while pos < data.size:
        cancel.raise_if_cancelled()
        block = data.read_at(pos, 4 << 20)
        if not block:
            break
        h.update(block)
        n = len(block)
        zero = zero and block.count(0) == n
        ff = ff and block.count(0xFF) == n
        pos += n
    if pos < data.size:
        zero = ff = False  # short read: content beyond the image end
    blank = "zero-filled (0x00)" if zero and data.size else ("erased (0xFF)" if ff and data.size else None)
    return h.hexdigest(), blank


def _text_check(data: ByteSource) -> ValidationResult:
    sample = data.read_at(0, min(data.size, TEXT_CHECK_BYTES))
    checks = ["text decode", "no NUL bytes"]
    if sample.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            sample.decode("utf-16")
            return ValidationResult(ValidationStatus.VALIDATED, "Decodes as UTF-16 text.", checks,
                                    unverified=TEXT_UNVERIFIED)
        except UnicodeDecodeError as exc:
            return ValidationResult(ValidationStatus.CORRUPTED, f"not valid UTF-16 text: {exc}", checks)
    if b"\x00" in sample:
        return ValidationResult(ValidationStatus.CORRUPTED,
                                "text file contains NUL bytes: content overwritten or not text", checks)
    try:
        sample.decode("utf-8")
        enc = "UTF-8"
    except UnicodeDecodeError as exc:
        if exc.start >= len(sample) - 4 and len(sample) == TEXT_CHECK_BYTES:
            enc = "UTF-8"  # a multi-byte character cut by the sample window
        else:
            try:
                sample.decode("cp1252")
                enc = "Windows-1252"
            except UnicodeDecodeError:
                return ValidationResult(ValidationStatus.CORRUPTED, "bytes do not decode as text", checks)
    scope = "" if data.size <= TEXT_CHECK_BYTES else f" (first {TEXT_CHECK_BYTES} bytes checked)"
    return ValidationResult(ValidationStatus.VALIDATED, f"Decodes as {enc} text{scope}.", checks,
                            unverified=TEXT_UNVERIFIED)


def check_content(data: ByteSource, *, extension_hint: str, settings: CarveSettings,
                  cancel: CancelToken = NEVER) -> ContentCheck:
    digest, blank = _hash_and_blank(data, cancel)
    ext = extension_hint.lower()
    if blank:
        return ContentCheck("unknown", ext, ValidationResult(ValidationStatus.CORRUPTED, f"content is {blank}"),
                            False, blank, digest)
    head = data.read_at(0, 16).ljust(16, b"\x00")
    found = sniff_type(head)
    hinted = FileType.from_extension(ext)
    if found is not None:
        limit = min(data.size, settings.max_bytes.get(found, 64 << 20))
        boundary = boundary_for(found, BoundedReader(data, 0, limit, cancel), settings.pdf_update_lookahead)
        if not boundary.plausible:
            result = ValidationResult(ValidationStatus.CORRUPTED,
                                      f"{found.label} header present, but the structure after it is invalid: "
                                      + "; ".join(boundary.notes), ["signature", "structure walk"])
            return ContentCheck(found.value, ext or found.extension, result, False, None, digest)
        result = validate_candidate(found, SliceSource(data, 0, boundary.length), boundary,
                                    max_decode_bytes=settings.max_decode_bytes, cancel=cancel)
        notes = []
        if boundary.end_found and boundary.length < data.size:
            notes.append(f"{data.size - boundary.length} byte(s) after the format's end marker")
        if hinted is not None and hinted is not found:
            notes.append(f"name says .{ext}, content is {found.label}")
        if notes:
            result = replace(result, detail=result.detail + " (" + "; ".join(notes) + ")")
        refined = str(boundary.extra.get("ext") or found.extension)
        return ContentCheck(found.value, ext or refined, result, boundary.end_found, None, digest)
    if hinted is not None:
        result = ValidationResult(
            ValidationStatus.CORRUPTED,
            f"name says .{ext}, but the content does not start with a {hinted.label} header: the first cluster was "
            "overwritten, or the content is not where the metadata points", ["signature"])
        return ContentCheck(hinted.value, ext, result, False, None, digest)
    if ext in TEXT_EXTENSIONS:
        result = _text_check(data)
        return ContentCheck("text", ext, result, result.status is ValidationStatus.VALIDATED, None, digest)
    return ContentCheck("unknown", ext, ValidationResult(
        ValidationStatus.UNSUPPORTED, f"no validator for .{ext or '(no extension)'} files: content reconstructed "
                                      "but its integrity cannot be checked"), False, None, digest)
