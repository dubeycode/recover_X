# 24 – Release and updates

**State: test versions are published by hand as [GitHub pre-releases](https://github.com/dubeycode/recover_X/releases); the rest is design, Phase 14.**

- **Test version:** CI is green on the commit, the portable ZIP is built from it with `tools/build_portable.py`, and ZIP
  and SHA-256 are attached to the tag `v<version>`. It stays a pre-release until the conditions below are met.

- **Channels:** beta and stable. A build reaches stable unchanged after beta.
- **Manifest:** version, minimum Windows version, package URL, size, SHA-256, notes; signed with an offline key.
- **Client:** check the manifest signature, then the version (no silent downgrade), then size and hash, then the code
  signature. Any failure stops the update with `UPDATE_VERIFICATION_FAILED`.
- **Never** during a scan, an export or a phone operation. The user starts the installation.
- **Rollback:** the previous installer is kept. The database is copied before a migration, because an older version
  refuses a newer schema.
- **Needed from the owner:** a code-signing certificate, a download host, and a safe place for the signing key.

A stable release requires every point of the directive's section 33, no open critical or high defect, and a completed test on
real media.
