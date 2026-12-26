"""Contacts / messages / call-log backup over read-only content providers, with a fake adb."""

from __future__ import annotations

import csv
import hashlib
from collections.abc import Sequence
from pathlib import Path

import pytest

from recoverx.adb.adb_client import AdbClient, AdbResult
from recoverx.adb.personal_data_export import (
    DataKind, PersonalDataExporter, build_vcard, parse_content_rows,
)
from recoverx.core.config import AppConfig
from recoverx.core.errors import AuthorizationError, PathPolicyError
from recoverx.database.repository import Repository
from recoverx.services.android_service import AndroidService
from recoverx.services.case_service import CaseService
from recoverx.services.export_service import ExportService

DEVICES = "List of devices attached\nSER1  device product:X model:Pixel_7 transport_id:1\n"

PHONES_OUT = (
    "Row: 0 contact_id=1, data1=+1 555-1234, display_name=John Doe\n"
    "Row: 1 contact_id=1, data1=555-0000, display_name=John Doe\n"
    "Row: 2 contact_id=2, data1=98765, display_name=Amit, Kumar\n"  # comma inside the last column
)
EMAILS_OUT = "Row: 0 contact_id=1, data1=john@example.com, display_name=John Doe\n"
SMS_OUT = (
    "Row: 0 type=1, date=1700000000000, address=+1555, body=Hello, how are you?\n"  # comma inside the body
    "Row: 1 type=2, date=1700000100000, address=+1555, body=Multi\nline body\n"  # body spans two lines
)
CALLS_OUT = (
    "Row: 0 type=2, date=1700000000000, duration=42, number=+1555, name=John\n"
    "Row: 1 type=3, date=1700000200000, duration=0, number=99999, name=NULL\n"
)
DENIED = "Error while accessing provider:sms\njava.lang.SecurityException: Permission Denial: reading sms\n"


class FakePhone:
    def __init__(self, outputs: dict[str, str] | None = None, devices: str = DEVICES) -> None:
        self.outputs = outputs if outputs is not None else {
            "content://com.android.contacts/data/phones": PHONES_OUT,
            "content://com.android.contacts/data/emails": EMAILS_OUT,
            "content://sms": SMS_OUT,
            "content://call_log/calls": CALLS_OUT,
        }
        self.devices = devices
        self.calls: list[list[str]] = []

    def __call__(self, args: Sequence[str], timeout: float) -> AdbResult:
        args = list(args)
        self.calls.append(args)
        if args[:1] == ["devices"]:
            return AdbResult(0, self.devices, "")
        cmd = args[2:] if args[0] == "-s" else args
        if cmd[:3] == ["shell", "content", "query"]:
            uri = cmd[cmd.index("--uri") + 1]
            return AdbResult(0, self.outputs.get(uri, "No result found.\n"), "")
        return AdbResult(1, "", "unknown")


def exporter(phone: FakePhone) -> PersonalDataExporter:
    return PersonalDataExporter(AdbClient(runner=phone))


def test_parse_keeps_commas_and_multiline_values():
    rows = parse_content_rows(SMS_OUT, ("type", "date", "address", "body"))
    assert len(rows) == 2
    assert rows[0]["body"] == "Hello, how are you?"  # comma kept
    assert rows[1]["body"] == "Multi\nline body"  # continuation line joined
    calls = parse_content_rows(CALLS_OUT, ("type", "date", "duration", "number", "name"))
    assert calls[1]["name"] == ""  # NULL -> empty
    assert parse_content_rows("No result found.\n", ("a",)) == []


def test_build_vcard_merges_numbers_and_emails_per_contact():
    text, people = build_vcard(parse_content_rows(PHONES_OUT, ("contact_id", "data1", "display_name")),
                               parse_content_rows(EMAILS_OUT, ("contact_id", "data1", "display_name")))
    assert people == 2
    assert text.count("BEGIN:VCARD") == 2
    john = text.split("END:VCARD")[0]
    assert "FN:John Doe" in john and "TEL;TYPE=CELL:+1 555-1234" in john and "TEL;TYPE=CELL:555-0000" in john
    assert "EMAIL:john@example.com" in john
    assert "FN:Amit\\, Kumar" in text  # comma escaped per vCard


def test_backup_writes_vcf_and_csv_with_hashes(tmp_path):
    phone = FakePhone()
    result = exporter(phone).backup("SER1", list(DataKind), tmp_path, "case1_personal")
    by_name = {f.local_path.name: f for f in result.files}
    assert set(by_name) == {"contacts.vcf", "messages.csv", "call_log.csv"}
    assert by_name["contacts.vcf"].count == 2 and by_name["messages.csv"].count == 2
    assert by_name["call_log.csv"].count == 2 and result.errors == []
    for f in result.files:
        data = f.local_path.read_bytes()
        assert len(data) == f.size and hashlib.sha256(data).hexdigest() == f.sha256
    with open(by_name["messages.csv"].local_path, newline="", encoding="utf-8") as fh:
        sms = list(csv.DictReader(fh))
    assert sms[0]["direction"] == "Received" and sms[0]["message"] == "Hello, how are you?"
    assert sms[1]["direction"] == "Sent" and sms[1]["message"] == "Multi\nline body"
    # every content query is read-only; nothing that writes to the phone was run
    assert all("pull" not in c and "rm" not in c for c in phone.calls)
    assert all(c[c.index("query") + 1] == "--uri" for c in phone.calls if "query" in c)


def test_refused_provider_is_reported_not_fatal(tmp_path):
    phone = FakePhone({**FakePhone().outputs, "content://sms": DENIED})
    result = exporter(phone).backup("SER1", [DataKind.CONTACTS, DataKind.SMS], tmp_path, "x")
    assert {f.kind for f in result.files} == {DataKind.CONTACTS}
    assert len(result.errors) == 1 and "Text messages" in result.errors[0]


def test_backup_refuses_empty_selection(tmp_path):
    with pytest.raises(PathPolicyError):
        exporter(FakePhone()).backup("SER1", [], tmp_path, "x")


@pytest.fixture
def svc(data_dir: Path):
    cfg = AppConfig.load()
    cfg.operator_name = "tester"
    repo = Repository(cfg.db_path)
    cases = CaseService(repo, "tester")
    phone = FakePhone()
    android = AndroidService(repo, cfg, ExportService(repo, cfg), client=AdbClient(runner=phone))
    case = cases.create_case(customer_reference="Phone-1", device_reference="Pixel", authorized_by="Owner",
                             authorization_scope="Back up contacts", owner_authorization_confirmed=True)
    return repo, cases, android, case, phone


def test_service_backup_records_manifest_exports_and_audit(svc, tmp_path):
    repo, _cases, android, case, _ = svc
    result = android.backup_personal_data(case.id, "SER1", list(DataKind), tmp_path, case.case_number)
    assert len(result.files) == 3
    with open(result.destination / "manifest.csv", newline="", encoding="utf-8") as fh:
        rows = {r["data"]: r for r in csv.DictReader(fh)}
    assert rows["Contacts"]["items"] == "2" and rows["Contacts"]["file"] == "contacts.vcf"
    exports = repo.query("SELECT * FROM exports WHERE case_id=?", (case.id,))
    assert len(exports) == 3 and all(e["export_kind"] == "adb_content" for e in exports)
    actions = [r["action"] for r in repo.query("SELECT action FROM audit_logs WHERE case_id=? ORDER BY id", (case.id,))]
    assert actions[-2:] == ["adb_personal_data_started", "adb_personal_data_exported"]
    copies = ExportService(repo, AppConfig.load()).phone_copies(case.id)
    assert copies and copies[0]["kind"] == "personal_data"


def test_service_requires_authorized_case(svc, tmp_path):
    repo, cases, android, case, _ = svc
    cases.close_case(case.id)
    with pytest.raises(AuthorizationError):
        android.backup_personal_data(case.id, "SER1", [DataKind.CONTACTS], tmp_path, case.case_number)
