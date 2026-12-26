# 04 – Folder structure

Proposed in ADR-001. Folders are created when their phase starts, not as empty scaffolding.

| Directive | Here | From |
|---|---|---|
| `apps/desktop` | `recoverx/ui`, `main.py` | exists |
| `core/python/orchestration`, `recovery` | `recoverx/services`, `recoverx/engines` | exists |
| `core/python/devices` | `recoverx/adb` | exists |
| `core/python/validation`, `reporting`, `security`, `database`, `configuration` | `recoverx/validation`, `reporting`, `security`, `database`, `core` | exists |
| `core/python/backups`, `access_recovery`, `diagnostics`, `repair`, `licensing` | `recoverx/<same name>` | phases 6, 7, 8, 8, 10 |
| `core/rust`, `core/cpp` | `native/rust`, `native/cpp` | phase 2 |
| `services/commercial-api` | same | phase 10 |
| `apps/website`, `customer-portal`, `admin-portal` | same | phase 12 |
| `resources/file-signatures`, `device-capabilities` | `recoverx/resources/…` (shipped with the package) | phases 3 and 5 |
| `tests/unit`, `integration`, … | `tests/` (flat today; split when it helps) | – |
| `scripts/` | `scripts/` | phase 2 |
| Developer tools | `tools/` | exists |
