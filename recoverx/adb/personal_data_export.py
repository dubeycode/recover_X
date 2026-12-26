"""Back up contacts, text messages and the call log over standard ADB — read-only.

These do not live as files in shared storage, so ``adb pull`` cannot reach them;
they are kept by Android's *content providers* (small databases that apps share
through a permission-checked interface). Android ships a read-only shell command,
``content query``, that reads a provider and prints its rows. RecoverX uses only
that:

- Contacts:  ``content://com.android.contacts/data/phones`` and ``.../emails``
- Messages:  ``content://sms``  (inbox and sent)
- Call log:  ``content://call_log/calls``

Nothing is written, deleted or changed on the phone. The query runs as the
``shell`` user; some phones (and some vendor ROMs) refuse ``sms``/``call_log`` to
that user, in which case that one backup is reported as unavailable instead of
failing the whole run. The phone must be unlocked with USB debugging accepted —
RecoverX never bypasses a lock, exactly as for every other feature.

Contacts are written as a ``.vcf`` (vCard 3.0) that any phone or Google Contacts
can import; messages and the call log as UTF-8 ``.csv``. Multi-line message
bodies are kept whole; a value that embeds the exact ``", <next column>="`` that
``content query`` uses as a separator is the one case this best-effort parser
cannot split, and is left in the previous field.
"""

from __future__ import annotations

import csv
import logging
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, UTC
from enum import Enum
from pathlib import Path

from recoverx.adb.adb_client import AdbClient
from recoverx.core.errors import PathPolicyError
from recoverx.utils.cancel import NEVER, CancelToken
from recoverx.utils.hashing import sha256_bytes
from recoverx.utils.paths import create_unique_dir, open_new_file, require_space

log = logging.getLogger(__name__)

_ROW = re.compile(r"^Row:\s*\d+\s")
# content query prints provider errors to stdout and still exits 0, so the text is checked, not the exit code.
_PROVIDER_ERROR = re.compile(r"permission denial|securityexception|error while accessing|unknown uri|^error:",
                             re.IGNORECASE | re.MULTILINE)


class DataKind(str, Enum):
    CONTACTS = "contacts"
    SMS = "sms"
    CALL_LOG = "call_log"

    @property
    def label(self) -> str:
        return {"contacts": "Contacts", "sms": "Text messages", "call_log": "Call log"}[self.value]


@dataclass
class BackupFile:
    kind: DataKind
    local_path: Path
    count: int  # contacts: people; sms/call_log: rows
    size: int
    sha256: str


@dataclass
class PersonalDataResult:
    destination: Path
    files: list[BackupFile] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)  # one line per backup that could not be read


def parse_content_rows(text: str, columns: Sequence[str]) -> list[dict[str, str]]:
    """Parse ``content query`` output into row dicts, given the projected column order.

    Values are split on the literal ``", <column>="`` boundaries that the tool inserts between columns, so commas
    *inside* a value are kept. A line without a ``Row:`` prefix is treated as the continuation of the previous row's
    last value (multi-line message bodies). ``NULL`` becomes an empty string.
    """
    raws: list[str] = []
    for line in text.splitlines():
        if _ROW.match(line):
            raws.append(line)
        elif raws:
            raws[-1] += "\n" + line
    rows: list[dict[str, str]] = []
    for raw in raws:
        body = raw[_ROW.match(raw).end():]
        found: list[tuple[int, int, str]] = []  # (match start, value start, column)
        pos = 0
        for i, col in enumerate(columns):
            token = f"{col}=" if i == 0 else f", {col}="
            idx = body.find(token, pos)
            if idx == -1:
                continue
            found.append((idx, idx + len(token), col))
            pos = idx + len(token)
        row: dict[str, str] = {}
        for j, (_start, valstart, col) in enumerate(found):
            end = found[j + 1][0] if j + 1 < len(found) else len(body)
            val = body[valstart:end]
            row[col] = "" if val == "NULL" else val
        if row:
            rows.append(row)
    return rows


def _escape_vcard(text: str) -> str:
    return text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def build_vcard(contacts: list[dict[str, str]], emails: list[dict[str, str]]) -> tuple[str, int]:
    """Merge phone and e-mail rows (both carry ``contact_id``) into one vCard per person. Returns (text, people)."""
    people: dict[str, dict[str, object]] = {}

    def entry(cid: str, name: str) -> dict[str, object]:
        e = people.setdefault(cid or f"_{len(people)}", {"name": name, "tels": [], "emails": []})
        if name and not e["name"]:
            e["name"] = name
        return e

    for r in contacts:
        number = r.get("data1", "").strip()
        if not number:
            continue
        tels = entry(r.get("contact_id", ""), r.get("display_name", "").strip())["tels"]
        if number not in tels:
            tels.append(number)
    for r in emails:
        addr = r.get("data1", "").strip()
        if not addr:
            continue
        box = entry(r.get("contact_id", ""), r.get("display_name", "").strip())["emails"]
        if addr not in box:
            box.append(addr)

    cards: list[str] = []
    for e in people.values():
        if not e["tels"] and not e["emails"]:
            continue
        name = e["name"] or (e["tels"] or e["emails"])[0]
        lines = ["BEGIN:VCARD", "VERSION:3.0", f"FN:{_escape_vcard(name)}"]
        lines += [f"TEL;TYPE=CELL:{_escape_vcard(t)}" for t in e["tels"]]
        lines += [f"EMAIL:{_escape_vcard(a)}" for a in e["emails"]]
        lines.append("END:VCARD")
        cards.append("\r\n".join(lines))
    return ("\r\n".join(cards) + "\r\n" if cards else ""), len(cards)


def _ts(millis: str) -> str:
    try:
        return datetime.fromtimestamp(int(millis) / 1000, UTC).strftime("%Y-%m-%d %H:%M:%S")
    except (ValueError, OverflowError, OSError):
        return millis


_SMS_TYPE = {"1": "Received", "2": "Sent", "3": "Draft", "4": "Outbox", "5": "Failed", "6": "Queued"}
_CALL_TYPE = {"1": "Incoming", "2": "Outgoing", "3": "Missed", "4": "Voicemail", "5": "Rejected", "6": "Blocked"}


def _csv_safe(value: str) -> str:
    """Message and contact text is not chosen by RecoverX: stop a spreadsheet reading it as a formula."""
    return "'" + value if value[:1] in ("=", "+", "-", "@", "\t", "\r") else value


@dataclass
class _Spec:
    kind: DataKind
    uri: str
    columns: tuple[str, ...]


# Free-text columns (names, message bodies) are placed LAST so everything after their marker to the next
# column boundary — or end of row — is captured, commas and all.
_CONTACTS = _Spec(DataKind.CONTACTS, "content://com.android.contacts/data/phones",
                  ("contact_id", "data1", "display_name"))
_EMAILS = _Spec(DataKind.CONTACTS, "content://com.android.contacts/data/emails",
                ("contact_id", "data1", "display_name"))
_SMS = _Spec(DataKind.SMS, "content://sms", ("type", "date", "address", "body"))
_CALLS = _Spec(DataKind.CALL_LOG, "content://call_log/calls", ("type", "date", "duration", "number", "name"))


class PersonalDataExporter:
    def __init__(self, client: AdbClient) -> None:
        self.client = client

    def _query(self, serial: str, spec: _Spec, *, timeout: float) -> list[dict[str, str]]:
        """Run one read-only ``content query``. Raises ``RuntimeError`` with a plain message if the phone refuses it."""
        out = self.client.run(
            ["shell", "content", "query", "--uri", spec.uri, "--projection", ":".join(spec.columns)],
            serial=serial, timeout=timeout, check=False)
        if _PROVIDER_ERROR.search(out):
            msg = next((l.strip() for l in out.splitlines() if l.strip()), "access refused")
            raise RuntimeError(msg[:200])
        if "No result found" in out:
            return []
        return parse_content_rows(out, spec.columns)

    def backup(
        self,
        serial: str,
        kinds: Sequence[DataKind],
        dest_parent: Path,
        folder_name: str,
        *,
        progress: Callable[[str], None] | None = None,
        cancel: CancelToken = NEVER,
        timeout: float = 180.0,
    ) -> PersonalDataResult:
        wanted = list(dict.fromkeys(kinds))
        if not wanted:
            raise PathPolicyError("Nothing selected to back up.")
        if not dest_parent.is_dir():
            raise PathPolicyError(f"Destination does not exist: {dest_parent}")
        require_space(dest_parent, 8 << 20)  # these are small text files; guard against a full disk
        dest = create_unique_dir(dest_parent, folder_name)
        result = PersonalDataResult(dest)

        for kind in wanted:
            cancel.raise_if_cancelled()
            if progress:
                progress(f"Reading {kind.label.lower()} from the phone…")
            try:
                if kind is DataKind.CONTACTS:
                    phones = self._query(serial, _CONTACTS, timeout=timeout)
                    try:
                        emails = self._query(serial, _EMAILS, timeout=timeout)
                    except RuntimeError:
                        emails = []  # e-mails are optional; numbers are the point
                    text, count = build_vcard(phones, emails)
                    self._write_text(result, kind, "contacts.vcf", text, count)
                elif kind is DataKind.SMS:
                    rows = self._query(serial, _SMS, timeout=timeout)
                    body = self._csv(["date_utc", "direction", "address", "message"],
                                     [[_ts(r.get("date", "")), _SMS_TYPE.get(r.get("type", ""), r.get("type", "")),
                                       r.get("address", ""), r.get("body", "")] for r in rows])
                    self._write_text(result, kind, "messages.csv", body, len(rows))
                else:
                    rows = self._query(serial, _CALLS, timeout=timeout)
                    body = self._csv(["date_utc", "type", "number", "name", "duration_seconds"],
                                     [[_ts(r.get("date", "")), _CALL_TYPE.get(r.get("type", ""), r.get("type", "")),
                                       r.get("number", ""), r.get("name", ""), r.get("duration", "")] for r in rows])
                    self._write_text(result, kind, "call_log.csv", body, len(rows))
            except RuntimeError as exc:
                result.errors.append(f"{kind.label}: {exc} (this phone does not allow it over USB).")
            if progress:
                last = next((f for f in result.files if f.kind is kind), None)
                if last is not None:
                    progress(f"{kind.label}: {last.count} saved.")
        log.info("personal-data backup finished",
                 extra={"fields": {"files": len(result.files), "errors": len(result.errors)}})
        return result

    def _write_text(self, result: PersonalDataResult, kind: DataKind, name: str, text: str, count: int) -> None:
        data = text.encode("utf-8")
        path, fh = open_new_file(result.destination, name)
        with fh:
            fh.write(data)
        result.files.append(BackupFile(kind, path, count, len(data), sha256_bytes(data)))

    @staticmethod
    def _csv(header: list[str], rows: list[list[str]]) -> str:
        import io

        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(header)
        w.writerows([[_csv_safe(v) for v in r] for r in rows])
        return buf.getvalue()
