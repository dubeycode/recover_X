# 16 – Security architecture

Images, metadata, backups and phone output are untrusted.

| Threat | Today | Planned |
|---|---|---|
| Changing the source | No write path in the code; images opened `rb` | Keep |
| Damaged sizes in metadata | Compared with the volume; each bad record fails alone | Fuzzing |
| Decoder crash or exploit | ⚠ Pillow runs in the main process | Worker process with limits (ADR-004) |
| Decompression bombs | Limits for pixels, bytes and ZIP expansion; over the limit means "not validated" | Keep |
| Unsafe file names | Cleaned, shortened with their extension, exclusive creation | Keep |
| Formula injection in CSV | Neutralised | Keep |
| Opening recovered programs | Never opened by RecoverX | Warning in the UI |
| Dependencies | Lock file, monthly update requests; CI actions fixed to a commit | `pip-audit`, `cargo audit`, bill of materials |
| Local database | Not encrypted; relies on the Windows account | Decide in Phase 11 for repair shops |
| Logs | JSON; no file contents | Redact serials and customer paths in support exports |
| Licences and updates | – | Signature checks; private keys never in the app |

RecoverX cannot verify ownership. It records the operator's declaration in a log whose rows the app cannot change. A
person with full access to the computer can still edit the database file.
