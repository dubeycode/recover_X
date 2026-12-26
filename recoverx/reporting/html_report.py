"""Self-contained HTML report (no scripts, no external resources).

Every value is HTML-escaped: case data and file names are untrusted text.
The same HTML feeds the PDF renderer, so only CSS that Qt's rich-text
engine understands is used.
"""

from __future__ import annotations

from html import escape

from recoverx.analysis.feasibility import FeasibilityLabel
from recoverx.engines.recovery.model import AllocationStatus, RecoveryMethod, RecoveryStatus
from recoverx.reporting.model import MAX_LISTED_FINDINGS, CaseReport
from recoverx.validation.status import ValidationStatus

_CSS = """
body { font-family: 'Segoe UI', Arial, sans-serif; font-size: 9.5pt; color: #1c2430; }
h1 { color: #c4601f; font-size: 18pt; margin-bottom: 2px; }
h2 { color: #0f1724; font-size: 12.5pt; border-bottom: 1px solid #c4601f; padding-bottom: 2px; margin-top: 18px; }
h3 { font-size: 10.5pt; margin-bottom: 4px; }
table { border-collapse: collapse; width: 100%; margin: 4px 0 8px 0; }
th { background: #e9edf3; text-align: left; padding: 4px; border: 1px solid #c9d1dc; font-size: 8.5pt; }
td { padding: 3px 4px; border: 1px solid #d6dde6; vertical-align: top; font-size: 8.5pt; }
.muted { color: #5f6b7c; }
.mono { font-family: Consolas, 'Courier New', monospace; font-size: 8pt; }
.box { background: #fff6ee; border: 1px solid #e8c4a6; padding: 6px; }
"""


def _e(value: object) -> str:
    return escape("" if value is None else str(value))


def _kv_table(rows: list[tuple[str, object]]) -> str:
    return "<table>" + "".join(f"<tr><th width='28%'>{_e(k)}</th><td>{_e(v)}</td></tr>" for k, v in rows) + "</table>"


def _table(headers: list[str], rows: list[list[object]], mono_cols: tuple[int, ...] = (),
           widths: tuple[int, ...] = ()) -> str:
    """``widths`` in percent. The header row is repeated on every page of the PDF."""
    head = "".join(f"<th width='{widths[i]}%'>{_e(h)}</th>" if widths else f"<th>{_e(h)}</th>"
                   for i, h in enumerate(headers))
    body = "".join(
        "<tr>" + "".join(f"<td class='mono'>{_e(v)}</td>" if i in mono_cols else f"<td>{_e(v)}</td>"
                         for i, v in enumerate(row)) + "</tr>"
        for row in rows)
    return f"<table width='100%'><thead><tr>{head}</tr></thead>{body}</table>"


def _ul(items: list[str]) -> str:
    return "<ul>" + "".join(f"<li>{_e(i)}</li>" for i in items) + "</ul>"


_COMPLETE = {"complete": "yes", "partial": "no", "unknown": "not known", "none": "no content"}


def _label(enum: type, value: str | None) -> str:
    """Readable text of a stored value; results of old scans have none."""
    return enum(value).label if value in enum._value2member_map_ else (value or "-")


def _name(f: dict) -> str:
    original = f["original_path"] or f["original_name"]
    return f"{original} ({f['recovery_id'] or f['filename']})" if original else f["filename"]


def _status(f: dict) -> str:
    """Status, confidence and completeness; scans before version 0.4 recorded none of them."""
    if not f["recovery_status"]:
        return "-"
    return (f"{_label(RecoveryStatus, f['recovery_status'])}; confidence {f['confidence'] or '-'}; "
            f"complete: {_COMPLETE.get(f['completeness'], '-')}")


def _position(f: dict) -> str:
    return "none" if f["source_offset"] < 0 else f"0x{f['source_offset']:X}"


def _detail(f: dict) -> str:
    """The reason a result is limited, and the checks that ran, without repeating the same text."""
    reason, checks = f["failure_reason"] or "", f["validation_detail"] or ""
    return checks if not reason or reason in checks else reason if checks in reason else f"{reason}. {checks}"


def _ts(v: str | None) -> str:
    return (v or "").replace("T", " ")[:19]


def render_html(r: CaseReport) -> str:
    c = r.case
    t = r.totals
    parts: list[str] = [
        "<!DOCTYPE html><html><head><meta charset='utf-8'>",
        f"<title>RecoverX report {_e(c['case_number'])}</title><style>{_CSS}</style></head><body>",
        "<h1>RecoverX Recovery Report</h1>",
        f"<p class='muted'>Case {_e(c['case_number'])} · generated {_e(_ts(r.generated_at))} UTC by {_e(r.generated_by)} · "
        f"RecoverX {_e(r.recoverx_version)} (engine {_e(r.engine_version)})</p>",
        "<p class='box'>This report states what was examined, how, what was found and what could be validated. "
        "It does not guarantee that any file is complete or original. Observed facts and interpretations are listed "
        "separately.</p>",
        "<h2>1. Case &amp; authorization</h2>",
        _kv_table([
            ("Case number", c["case_number"]), ("Customer reference", c["customer_reference"]),
            ("Device / media", c["device_reference"] or "-"), ("Case status", c["case_status"]),
            ("Authorization status", c["authorization_status"]), ("Authorized by", c["authorized_by"]),
            ("Authorized scope", c["authorization_scope"]),
            ("Authorization recorded (UTC)", _ts(c["authorization_recorded_at"])),
            ("Case created (UTC)", _ts(c["created_at"])), ("Operator notes", c["operator_notes"] or "-"),
        ]),
        "<h2>2. Summary</h2>",
        _table(["Candidates", "Validated", "Partially valid", "Corrupted", "Incomplete", "Not validated",
                "Exact duplicates", "Exported files"],
               [[t["candidates"], t["validated"], t["partially_valid"], t["corrupted"], t["incomplete"],
                 t["not_validated"], t["exact_duplicates"], t["exported_files"]]]),
        "<h3>Observed facts</h3>", _ul(r.facts),
        "<h3>Interpretation &amp; assumptions</h3>", _ul(r.assumptions or ["None."]),
        "<h2>3. Sources examined</h2>",
    ]
    if not r.sources:
        parts.append("<p class='muted'>No sources were registered.</p>")
    for s in r.sources:
        m = s["metadata"]
        if s["source_type"] == "disk_image":
            rows: list[tuple[str, object]] = [
                ("Type", "Disk image (opened read-only)"), ("Path", s["source_path"]),
                ("Size", f"{s['source_size']:,} bytes"), ("SHA-256 at registration", s["source_hash"]),
                ("Image modified (UTC)", _ts(m.get("modified_utc"))), ("Partition scheme", s["partition_scheme"]),
                ("File systems identified", s["filesystem_type"] or "none"),
            ]
            if m.get("container_warning"):
                rows.append(("Container warning", m["container_warning"]))
            parts.append(f"<h3>Source #{s['id']}</h3>" + _kv_table(rows))
            if m.get("partitions"):
                parts.append(_table(["#", "Type", "Start offset", "Size (bytes)", "File system"],
                                    [[p["index"], p["type_name"], f"{p['start_offset']:,}", f"{p['size_bytes']:,}",
                                      p["filesystem"] or "-"] for p in m["partitions"]]))
            f = m.get("feasibility")
            if f:
                label = f.get("label")
                label = FeasibilityLabel(label).label if label in FeasibilityLabel._value2member_map_ else label
                parts.append(f"<p><b>Feasibility (qualitative):</b> {_e(label)}</p>" + _ul(f.get("reasons", [])))
                parts.append(_kv_table(list(f.get("factors", {}).items())))
        else:
            parts.append(f"<h3>Source #{s['id']}</h3>" + _kv_table(
                [("Type", "Android device via ADB" if s["source_type"] == "android_adb" else s["source_type"]),
                 ("Reference", s["source_path"])] + [(k.replace("_", " ").capitalize(), v) for k, v in m.items()]))

    parts.append("<h2>4. Scans</h2>")
    if r.scans:
        parts.append(_table(
            ["Scan", "Source", "Method", "Engine", "Status", "Started (UTC)", "Completed (UTC)", "Bytes scanned",
             "Candidates", "By type", "Rejected hits", "Error"],
            [[f"#{s['id']}", f"#{s['source_id']}", s["scan_type"], s["engine_version"], s["status"],
              _ts(s["started_at"]), _ts(s["completed_at"]), f"{s['bytes_scanned']:,}", s["findings_count"],
              ", ".join(f"{k}: {v}" for k, v in s["by_type"].items()) or "-", s["rejected_signatures"],
              s["error_message"] or ""] for s in r.scans]))
        for s in r.scans:
            p = s["parameters"]
            if p:
                parts.append(f"<p class='muted'>Scan #{s['id']} parameters: "
                             f"{_e(', '.join(f'{k}={v}' for k, v in p.items()))}</p>")
    else:
        parts.append("<p class='muted'>No scans were run.</p>")

    parts.append("<h2>5. Findings</h2>")
    if r.findings:
        if len(r.findings) > MAX_LISTED_FINDINGS:
            parts.append(f"<p class='muted'>First {MAX_LISTED_FINDINGS} of {len(r.findings)} listed; "
                         f"findings.csv contains all of them.</p>")
        ids = {f["id"]: f["filename"] for f in r.findings}
        parts.append(_table(
            ["File", "Recovery status", "Found by", "Offset", "Size (bytes)", "Check", "SHA-256", "Reason and checks"],
            [[_name(f), _status(f), f"{_label(RecoveryMethod, f['recovery_method'])}; "
              f"space: {_label(AllocationStatus, f['allocation_status']).lower()}",
              _position(f), f"{f['file_size']:,}", ValidationStatus(f["validation_status"]).label
              + (f"; duplicate of {ids.get(f['duplicate_of'], '?')}" if f["duplicate_of"] else ""),
              f["content_hash"], _detail(f)] for f in r.listed_findings],
            mono_cols=(6,), widths=(16, 14, 14, 7, 7, 8, 12, 22)))
        parts.append("<p class='muted'>" + " ".join(
            f"<b>{_e(s.label)}:</b> {_e(s.explanation)}" for s in ValidationStatus
            if s not in (ValidationStatus.FOUND, ValidationStatus.DUPLICATE)) + "</p>")
    else:
        parts.append("<p class='muted'>No candidates recorded.</p>")

    parts.append("<h2>6. Exports</h2>")
    if r.exports:
        parts.append(_table(["Kind", "Source", "Destination", "Size (bytes)", "SHA-256", "Exported (UTC)"],
                            [[e["export_kind"], e["source_reference"], e["destination_path"], f"{e['file_size']:,}",
                              e["exported_hash"], _ts(e["exported_at"])] for e in r.exports], mono_cols=(4,)))
    else:
        parts.append("<p class='muted'>No files were exported.</p>")

    parts.append("<h2>7. Technical limitations</h2>" + _ul(r.limitations))
    parts.append("<h2>8. Audit trail</h2>" + _table(
        ["Time (UTC)", "Action", "Operator", "Details"],
        [[_ts(a["timestamp"]), a["action"], a["actor"], ", ".join(f"{k}={v}" for k, v in a["details"].items())]
         for a in r.audit]))
    parts.append("<p class='muted'>About hashes: a matching SHA-256 shows the bytes are identical to those hashed "
                 "earlier. It does not show that a file is complete, authentic or the original.</p>")
    parts.append("</body></html>")
    return "".join(parts)
