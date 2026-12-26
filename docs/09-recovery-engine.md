# 09 – Recovery engine

The working engine, its rules and its proof of concept are in [RECOVERY_ENGINE.md](RECOVERY_ENGINE.md). This page
covers the 2.0 changes.

## Pipeline

| Step of the directive | Today |
|---|---|
| Source selection, authorization, read-only opening | ✅ |
| Source integrity | ✅ hash at registration, fingerprint before every scan |
| Filesystem analysis, candidate discovery, signatures | ✅ |
| Classification, validation | ✅ limits: [26-known-limitations.md](26-known-limitations.md) |
| Duplicates, preview, selection, separate destination, final hash, report | ✅ |

## Integrity label (ADR-005)

The rules work since 0.6.0: `ValidationResult.verified` and `no_damage_found` decide completeness and confidence, and the
reason is shown with each result. A separate label in the UI comes with the redesign (Phase 9).

| Label | Condition |
|---|---|
| Verified | Checksums cover all content and match (PNG, ZIP members) |
| Likely valid | Strict decode without warnings, or full structure check, but no checksum of all content |
| Partially recoverable | Some content is missing or damaged, the rest is usable |
| Corrupted | Structure or decoding fails |
| Unsupported | No validator |
| Unverified | A check was not run, for example because of a safety limit. The reason is shown |

"Complete" is used only with *Verified*. Confidence stays a
heuristic in words, never a percentage.

## Session states

`CREATED → VALIDATING_SOURCE → READY → SCANNING ⇄ PAUSED → SCAN_COMPLETED`, or an early end as `CANCELLED`, `FAILED` or
`INTERRUPTED` (the program ended during the scan). Export has its own service and its own audit entries; the states
`RECOVERING`, `VERIFYING` and `COMPLETED` of the directive are therefore not used yet.

**Continue:** a Deep Scan saves its position about every 2 seconds, together with the statistics. It continues only if
the source fingerprint, the settings and the engine version are unchanged. The results equal those of an uninterrupted
scan (`tests/test_phase1_sessions.py`). A Quick Scan takes seconds and is simply repeated.

## Scan modes

Quick, Deep and Selective (file types) exist. Missing: Custom (size limits, dates from filesystem records only, CPU and
memory limits) and Backup ([13-backup-recovery.md](13-backup-recovery.md)).
