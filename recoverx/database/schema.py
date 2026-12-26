"""Versioned schema migrations tracked with ``PRAGMA user_version``.

Add a new entry to ``MIGRATIONS``; never edit a released migration.
"""

from __future__ import annotations

import sqlite3

MIGRATIONS: list[str] = [
    # --- version 1 -----------------------------------------------------------
    """
    CREATE TABLE operators (
        id          INTEGER PRIMARY KEY,
        username    TEXT NOT NULL UNIQUE,
        role        TEXT NOT NULL DEFAULT 'technician',
        created_at  TEXT NOT NULL
    );

    CREATE TABLE cases (
        id                         INTEGER PRIMARY KEY,
        case_number                TEXT NOT NULL UNIQUE,
        customer_reference         TEXT NOT NULL,
        device_reference           TEXT NOT NULL DEFAULT '',
        authorization_status       TEXT NOT NULL
            CHECK (authorization_status IN ('authorized', 'not_authorized', 'revoked')),
        authorized_by              TEXT,
        authorization_scope        TEXT,
        authorization_recorded_at  TEXT,
        case_status                TEXT NOT NULL DEFAULT 'open' CHECK (case_status IN ('open', 'closed')),
        operator_notes             TEXT NOT NULL DEFAULT '',
        created_at                 TEXT NOT NULL,
        updated_at                 TEXT NOT NULL
    );

    CREATE TABLE sources (
        id                INTEGER PRIMARY KEY,
        case_id           INTEGER NOT NULL REFERENCES cases(id),
        source_type       TEXT NOT NULL CHECK (source_type IN ('disk_image', 'android_adb', 'backup_file')),
        source_path       TEXT NOT NULL,
        source_size       INTEGER,
        source_hash       TEXT,
        hash_algorithm    TEXT NOT NULL DEFAULT 'sha256',
        filesystem_type   TEXT,
        partition_scheme  TEXT,
        feasibility_label TEXT,
        metadata_json     TEXT NOT NULL DEFAULT '{}',
        created_at        TEXT NOT NULL
    );

    CREATE TABLE scans (
        id                   INTEGER PRIMARY KEY,
        case_id              INTEGER NOT NULL REFERENCES cases(id),
        source_id            INTEGER NOT NULL REFERENCES sources(id),
        scan_type            TEXT NOT NULL,
        engine_version       TEXT NOT NULL,
        parameters_json      TEXT NOT NULL DEFAULT '{}',
        status               TEXT NOT NULL CHECK (status IN ('running', 'completed', 'cancelled', 'failed')),
        started_at           TEXT NOT NULL,
        completed_at         TEXT,
        bytes_scanned        INTEGER NOT NULL DEFAULT 0,
        findings_count       INTEGER NOT NULL DEFAULT 0,
        rejected_signatures  INTEGER NOT NULL DEFAULT 0,
        embedded_skipped     INTEGER NOT NULL DEFAULT 0,
        error_message        TEXT
    );

    CREATE TABLE findings (
        id                 INTEGER PRIMARY KEY,
        scan_id            INTEGER NOT NULL REFERENCES scans(id),
        filename           TEXT NOT NULL,
        extension          TEXT NOT NULL,
        file_type          TEXT NOT NULL,
        source_offset      INTEGER NOT NULL,
        file_size          INTEGER NOT NULL,
        validation_status  TEXT NOT NULL,
        validation_detail  TEXT NOT NULL DEFAULT '',
        end_marker_found   INTEGER NOT NULL,
        duplicate_of       INTEGER REFERENCES findings(id),
        content_hash       TEXT NOT NULL,
        created_at         TEXT NOT NULL
    );
    CREATE INDEX idx_findings_scan ON findings(scan_id);

    CREATE TABLE exports (
        id                INTEGER PRIMARY KEY,
        case_id           INTEGER NOT NULL REFERENCES cases(id),
        finding_id        INTEGER REFERENCES findings(id),
        export_kind       TEXT NOT NULL CHECK (export_kind IN ('carved', 'adb_pull')),
        source_reference  TEXT NOT NULL,
        destination_path  TEXT NOT NULL,
        file_size         INTEGER NOT NULL,
        exported_hash     TEXT NOT NULL,
        exported_at       TEXT NOT NULL
    );

    CREATE TABLE audit_logs (
        id            INTEGER PRIMARY KEY,
        case_id       INTEGER REFERENCES cases(id),
        action        TEXT NOT NULL,
        actor         TEXT NOT NULL,
        timestamp     TEXT NOT NULL,
        details_json  TEXT NOT NULL DEFAULT '{}'
    );
    CREATE INDEX idx_audit_case ON audit_logs(case_id);

    -- The audit trail is append-only.
    CREATE TRIGGER audit_no_update BEFORE UPDATE ON audit_logs
        BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END;
    CREATE TRIGGER audit_no_delete BEFORE DELETE ON audit_logs
        BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END;
    """,
    # --- version 2: generated case reports ------------------------------------
    """
    CREATE TABLE reports (
        id             INTEGER PRIMARY KEY,
        case_id        INTEGER NOT NULL REFERENCES cases(id),
        report_format  TEXT NOT NULL CHECK (report_format IN ('html', 'pdf', 'csv')),
        file_path      TEXT NOT NULL,
        sha256         TEXT NOT NULL,
        generated_at   TEXT NOT NULL,
        generated_by   TEXT NOT NULL
    );
    CREATE INDEX idx_reports_case ON reports(case_id);
    """,
    # --- version 3: recovery engines (Quick Scan / Deep Scan candidates) -------
    # Rows from earlier scans carved whole images without an allocation map, so the
    # defaults describe them truthfully: method carved_unmapped, allocation unknown.
    # source_offset is -1 and content_hash '' when a candidate has no content.
    """
    ALTER TABLE findings ADD COLUMN recovery_id TEXT;
    ALTER TABLE findings ADD COLUMN original_name TEXT;
    ALTER TABLE findings ADD COLUMN original_path TEXT;
    ALTER TABLE findings ADD COLUMN recovery_method TEXT NOT NULL DEFAULT 'carved_unmapped';
    ALTER TABLE findings ADD COLUMN allocation_status TEXT NOT NULL DEFAULT 'unknown';
    ALTER TABLE findings ADD COLUMN confidence TEXT;
    ALTER TABLE findings ADD COLUMN completeness TEXT;
    ALTER TABLE findings ADD COLUMN recovery_status TEXT;
    ALTER TABLE findings ADD COLUMN preview_available INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE findings ADD COLUMN failure_reason TEXT;
    ALTER TABLE findings ADD COLUMN storage_source TEXT;
    ALTER TABLE findings ADD COLUMN extents_json TEXT;
    ALTER TABLE findings ADD COLUMN metadata_json TEXT NOT NULL DEFAULT '{}';
    ALTER TABLE scans ADD COLUMN stats_json TEXT NOT NULL DEFAULT '{}';
    """,
    # --- version 4: source identity, scan sessions and checkpoints -------------
    # Older scans keep an empty session_state; fingerprint_json is filled in on the next scan of an older source.
    # owner names the running program (process number and start time), so a crash can be told from a running scan.
    """
    ALTER TABLE sources ADD COLUMN fingerprint_json TEXT;
    ALTER TABLE scans ADD COLUMN session_state TEXT NOT NULL DEFAULT '';
    ALTER TABLE scans ADD COLUMN owner TEXT;
    CREATE TABLE scan_checkpoints (
        scan_id     INTEGER PRIMARY KEY REFERENCES scans(id),
        state_json  TEXT NOT NULL,
        updated_at  TEXT NOT NULL
    );
    CREATE INDEX idx_sources_case ON sources(case_id);
    CREATE INDEX idx_scans_case ON scans(case_id);
    CREATE INDEX idx_exports_case ON exports(case_id);
    """,
    # --- version 5: contacts / messages / call-log backups --------------------
    # Read over Android's content providers rather than pulled as files, so a new export_kind is added.
    # SQLite cannot alter a CHECK constraint in place, so the exports table is rebuilt (no row references it).
    """
    CREATE TABLE exports_new (
        id                INTEGER PRIMARY KEY,
        case_id           INTEGER NOT NULL REFERENCES cases(id),
        finding_id        INTEGER REFERENCES findings(id),
        export_kind       TEXT NOT NULL CHECK (export_kind IN ('carved', 'adb_pull', 'adb_content')),
        source_reference  TEXT NOT NULL,
        destination_path  TEXT NOT NULL,
        file_size         INTEGER NOT NULL,
        exported_hash     TEXT NOT NULL,
        exported_at       TEXT NOT NULL
    );
    INSERT INTO exports_new SELECT * FROM exports;
    DROP TABLE exports;
    ALTER TABLE exports_new RENAME TO exports;
    CREATE INDEX idx_exports_case ON exports(case_id);
    """,
]

SCHEMA_VERSION = len(MIGRATIONS)


def migrate(conn: sqlite3.Connection) -> int:
    """Apply pending migrations in a transaction each; returns the new version."""
    current = conn.execute("PRAGMA user_version").fetchone()[0]
    if current > SCHEMA_VERSION:
        raise RuntimeError(f"Database schema v{current} is newer than this RecoverX (v{SCHEMA_VERSION}).")
    for version in range(current, SCHEMA_VERSION):
        conn.executescript("BEGIN;" + MIGRATIONS[version] + f"; PRAGMA user_version = {version + 1}; COMMIT;")
    return SCHEMA_VERSION
