# 03 – System architecture

```text
Desktop UI (PySide6)                    recoverx/ui
      │  calls services only
Orchestration (Python)                  recoverx/services, security, database, reporting
      │
      ├── Python   parsers, format walkers, status rules, ADB     recoverx/engines, validation, adb
      ├── Rust     signature search, allocation maps  (planned)   native/rust
      └── C++      strict JPEG check  (optional, in testing)       native/cpp
      │
Unified results: candidate → validation → export → report
      │
Commercial backend (planned, optional while offline)              services/commercial-api
```

The current layers are described in [ARCHITECTURE.md](ARCHITECTURE.md) section 2 and the engine in
[RECOVERY_ENGINE.md](RECOVERY_ENGINE.md). Rules for 2.0:

- The UI never contains recovery logic, and services never import the UI.
- `ByteSource` (`size`, `read_at`) stays the only way to read a source. It has no write method.
- `assess()` stays the only place that decides status and confidence. Native code returns facts, not labels.
- Python must work without the native modules: every native function has a replacement, and the result page says which checks
  ran.
- A licensing or network failure never interrupts a running recovery.
