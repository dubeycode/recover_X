# 24 – Release and updates

**State: design, Phase 14.**

- **Channels:** beta and stable. A build reaches stable unchanged after beta.
- **Manifest:** version, minimum Windows version, package URL, size, SHA-256, notes; signed with an offline key.
- **Client:** check the manifest signature, then the version (no silent downgrade), then size and hash, then the code
  signature. Any failure stops the update with `UPDATE_VERIFICATION_FAILED`.
- **Never** during a scan, an export or a phone operation. The user starts the installation.
- **Rollback:** the previous installer is kept. The database is copied before a migration, because an older version
  refuses a newer schema.
- **Needed from the owner:** a code-signing certificate, a download host, and a safe place for the signing key.

A release requires every point of the directive's section 33, no open critical or high defect, and a completed test on
real media.
