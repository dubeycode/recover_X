# 19 – Contracts

## Errors

`core/errors.py`. Each error has: `code`, message for the user, `details` for the log, `retryable`, `advice`.

| Code | Meaning |
|---|---|
| `NOT_AUTHORIZED` | The case has no recorded authorization |
| `SOURCE_NOT_READABLE`, `SOURCE_CHANGED` | The image cannot be read, or is no longer the registered one |
| `SESSION_NOT_RESUMABLE` | The scan cannot be continued; start a new one |
| `RECOVERY_CANCELLED` | Cancelled by the user |
| `EXPORT_FAILED`, `PATH_REFUSED`, `INSUFFICIENT_STORAGE` | Problems with the output folder |
| `DEVICE_ERROR`, `DEVICE_DISCONNECTED`, `ADB_NOT_FOUND` | Phone and ADB |
| `RECOVERX_ERROR` | Any other explained failure |

Unsupported filesystems and encryption are notes in the scan result, not errors. Codes for backups, licences and updates
come with their phases.

## Native modules

See [08-native-bridge-design.md](08-native-bridge-design.md).

## Commercial API (Phase 10)

The paths under `/api/v1` in the owner's directive are the starting point: `auth`, `products`, `plans`, `licenses`,
`payments`, `releases`, `customer`, `support`. They will be specified in OpenAPI before implementation. Requests carry
licence and version data only: no file names, no hashes of customer files, no phone serial numbers.
