# 17 – Database design

SQLite, schema version 4 (`recoverx/database/schema.py`): WAL, foreign keys, numbered migrations.
Released migrations are never edited.

| Directive | Today | Plan |
|---|---|---|
| `recovery_sessions`, `engine_versions` | `scans` with `session_state` and `owner` | Done in 0.6.0 |
| `recovery_candidates` | `findings` | Keep |
| `recovered_files` | `exports` | Keep |
| `consent_records` | columns of `cases` | Keep; add a table if one case needs several consents |
| `operation_logs` | `audit_logs` (append-only) | Keep |
| `devices` | `sources` with type `android_adb` | Add in Phase 5 |
| `scan_checkpoints` | same name | Done in 0.6.0 |
| `backup_inventory`, `restore_sessions` | – | Phase 6 |
| `access_recovery_sessions`, `diagnostic_sessions` | – | Phases 7 and 8 |
| `application_settings` | `config.json` | Keep the file |
| `license_cache` | – | Phase 10 |

Existing names stay, so that current databases continue to work. Open point: no deletion of customer data yet. Deletion conflicts with the append-only log, so the
log will keep the action without personal details. File contents and passwords are never stored.
