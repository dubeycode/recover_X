# 05 – Python architecture

Python 3.12, PySide6. Package map: [ARCHITECTURE.md](ARCHITECTURE.md) section 2.

## Done in Phase 1 (0.6.0)

| Item | Where |
|---|---|
| Errors with code, advice and retry flag | `core/errors.py`, [19-api-contracts.md](19-api-contracts.md) |
| Scan states, checkpoints, continue after a crash | `services/session.py`, `services/recovery_service.py` |
| Source fingerprint, checked before each scan | `services/source_identity.py` |
| Sizes from metadata bounded by the volume | `engines/filesystem/`, `engines/allocation.py` |
| Output paths below the Windows limit, free space checked | `utils/paths.py` |
| Pause and resume | `utils/cancel.py` |
| Lock file; test tools only in `requirements-dev.txt`; lint rules | `requirements-lock.txt`, `pyproject.toml` |

Open: decoding in a worker process (ADR-004).

## Rules

- Blocking work runs in `ui/workers.py` tasks with a `CancelToken`.
- Python threads do not speed up the signature search, because the regular-expression engine holds the interpreter
  lock. This is the reason for ADR-002.
