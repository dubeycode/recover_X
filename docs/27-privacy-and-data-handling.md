# 27 – Privacy and data handling

The app uses the internet for one thing only: when the user clicks **Set up phone connection** and agrees, it downloads
`adb` from `dl.google.com`. No data of the user or the phone is sent; Google sees an ordinary download. `adb` itself talks
to the phone and a local server process.

| Data | Where | Kept until |
|---|---|---|
| Cases: customer reference, who authorized, scope, notes | `%LOCALAPPDATA%\RecoverX\recoverx.db` | No delete function yet |
| Results: names, folders, times, hashes, positions | Same database | Same |
| File contents | Only in the export folder the user chose | The user deletes them |
| Audit log | Same database, append-only | Permanent |
| Logs: may contain local paths, phone serials, error texts | `logs\`, 5 MB each, 5 older files | Rotated |

Planned: deletion of a case with its results and exports list, retention periods for repair shops (Phase 11), and a
support export with serials and paths removed. Telemetry, if added, is off by default and contains no file or device
data. Recovered files are never uploaded; a cloud feature would need separate consent.

Repair shops process personal data of their customers. Which local law applies (for example India's DPDP Act or the
GDPR) must be checked by the owner before the Technician edition is sold.
