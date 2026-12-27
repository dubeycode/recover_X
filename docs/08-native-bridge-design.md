# 08 – Native bridge design

**State: in use for one optional module with two functions (JPEG check, signature search)** (`recoverx/native`, [06-cpp-architecture.md](06-cpp-architecture.md)).

The directive lists operations such as `start_scan`, `pause_scan` and `restore_selected_files`. They belong to the
**Python session service**, which owns the database, authorization and export rules. Native modules stay small and
without state, so they are easy to test and replace.

- **Interface:** C functions loaded with `ctypes` from `recoverx/native/bin/`. Build: `python -m tools.build_native`.
- **Version check:** the library reports its interface number. A different number, a missing file or a refused load means
  that the module is not used. *About* shows the state.
- **Switch off:** set `RECOVERX_NO_NATIVE=1`.
- **Errors:** functions return facts and error numbers; Python decides status and confidence.
- **Cancel and progress:** calls are short (one file). Longer work will be called chunk by chunk, with the cancel token
  checked in between.
- **Long work is a program:** `rx_rebuild` gets a job as text lines on standard input and answers on standard output.
  RecoverX can end it at any time, checks every line of the answer, and uses its Python version when the program is
  missing, blocked or gives no usable answer.
- **Isolation:** decoders move to a worker process with ADR-004.

## Windows Smart App Control

When it is switched on, Windows refuses unsigned programs and libraries, including ones built on the same PC (error
4551). RecoverX then works without the module and the program. The decision is made per file: of the programs built on the
development PC, some small ones ran and `rx_rebuild` was refused. Do not switch the protection off for RecoverX: it cannot always be
switched on again without resetting Windows. A signed release (Phase 14) solves this for users.
