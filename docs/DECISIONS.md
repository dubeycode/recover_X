# Architecture decisions

Each entry answers the six questions of the directive. Status: **accepted** (follows from the audit) or **proposed**
(needs the owner's agreement). Earlier decisions are in [ARCHITECTURE.md](ARCHITECTURE.md) section 3.

## ADR-001 – Keep the `recoverx/` package; add native code and services beside it (accepted, in use)

- **Problem:** The directive proposes `apps/`, `core/python/`, `core/cpp/`, `core/rust/`. Moving about 60 working
  modules would touch every import and test without improving recovery.
- **Choice:** `recoverx/` stays. New code goes to `native/rust/`, `native/cpp/`, `services/commercial-api/` and `apps/`
  when its phase starts. Mapping: [04-folder-structure.md](04-folder-structure.md).
- **Alternatives:** full move now (large change, no user benefit); a new repository (loses tests and history).
- **Limits:** the layout differs from the directive's example, which asks to adapt it after the audit.
- **Security:** none.
- **Test:** the existing suite passes unchanged.

## ADR-002 – Rust for parallel scanning, only after measurement (deferred)

- **Problem:** Deep Scan runs at about 185 MiB/s on one core; signature search takes about half of the time.
- **Choice:** a Rust module (PyO3, Maturin) for signature search first, then allocation maps. It returns offsets;
  Python keeps the format walkers and the status rules.
- **Alternatives:** Python processes (copying and start-up cost, no new toolchain); C++ (less memory safety for
  untrusted input); no change (enough for SD cards read through USB).
- **Limits:** no gain when the disk is slower than the scanner. Hashing stays in `hashlib`, which is already C code.
- **Security:** no `unsafe` in our crates unless documented; panics are caught at the boundary.
- **Test:** same offsets as the Python search on the same inputs, and `tools/benchmark_baseline.py` before and after.
  **It is dropped if the full Deep Scan is not at least twice as fast.**

## ADR-003 – C++ for strict media decoding (changed by ADR-009)

- **Problem:** D-01. Pillow hides the warnings that show a JPEG is damaged.
- **Choice:** a small pybind11 module on libjpeg-turbo that returns the warning count and the last good row. Other
  libraries (video frames, HEIC) are considered one at a time.
- **Alternatives:** Qt's JPEG reader reports the warnings through a process-wide message handler: useful to prove the
  idea, too fragile for production. A pure Rust decoder would need its own comparison.
- **Limits:** warnings do not prove that intact-looking data is original. Damage that decodes cleanly stays invisible.
- **Security:** decoders process hostile data, so they run in the worker process of ADR-004.
- **Test:** the D-01 tests, plus a set of intact real camera photos that must not be flagged.

## ADR-004 – Untrusted decoding in a worker process (proposed)

- **Problem:** a crash in a native decoder would end the desktop app and the running scan.
- **Choice:** one supervised worker process with a time limit and a memory limit (Windows job object). A crash marks
  that file "not validated" and starts a new worker.
- **Alternatives:** threads (no protection from crashes); one process per file (slow on Windows).
- **Limits:** extra start-up time and message overhead, to be measured.
- **Security:** main reason for the decision.
- **Test:** a worker that is killed, hangs or uses too much memory must not stop a scan.

## ADR-005 – Two separate labels: recovery status and integrity (proposed)

- **Problem:** the directive asks for Verified / Likely valid / Partially recoverable / Corrupted / Unsupported /
  Unverified. The product already has six recovery statuses chosen by the owner.
- **Choice:** keep the six statuses and add an integrity label ([09-recovery-engine.md](09-recovery-engine.md)).
  "Verified" is used only when checksums cover all content.
- **Alternatives:** replacing the statuses (would break stored scans and the owner's earlier decision).
- **Limits:** two labels need a clear explanation in the UI.
- **Security:** none.
- **Test:** a table test over `assess()`; no format without full checks may say "complete".

## ADR-006 – Commercial backend as one modular NestJS application, not started before Phase 10 (accepted)

- **Problem:** licensing and payments need a server.
- **Choice:** one application with modules, as the directive specifies.
- **Alternatives:** microservices (no need for separate deployment); a hosted licensing service (worth comparing on
  cost before Phase 10).
- **Limits:** needs hosting, a payment provider and legal texts that only the owner can supply.
- **Security:** never receives recovered files, file names or device credentials.
- **Test:** API tests, webhook signature tests, licence tests with wrong and expired signatures.

## ADR-007 – Access Recovery is guidance only (accepted)

- **Problem:** owners forget their screen lock.
- **Choice:** identify the device state, show official procedures and their data-loss consequences, record consent.
- **Alternatives:** lock removal or bypass: refused by the directive and by the project's rules.
- **Limits:** in many cases data that was never backed up is lost with the reset, and the app must say so.
- **Security:** no credentials are entered in or stored by RecoverX.
- **Test:** no code path may send a command that changes a device; texts are reviewed for false promises.

## ADR-008 – PolyForm Noncommercial License 1.0.0 (accepted, chosen by the owner on 2026-12-26)

- **Problem:** the repository was public without a licence, so nobody could use the code. The owner wants public code and
  also plans paid editions.
- **Choice:** PolyForm Noncommercial 1.0.0. The code is public; commercial use needs a separate licence.
- **Alternatives:** GPL-3.0 or Apache-2.0 (open source, but anyone may use them commercially for free).
- **Limits:** this is source-available, not open source as defined by the OSI, and must not be advertised as open source.
  Programmes and package collections that accept only open-source licences will refuse it. A published version keeps its
  licence.
- **Security:** public code makes the claims about read-only access checkable.
- **Test:** `LICENSE` equals the official text; `pyproject.toml`, `README.md` and `CONTRIBUTING.md` name the same licence.

## ADR-009 – Strict JPEG check through Qt now, small C++ module as an option (accepted)

- **Problem:** D-01 had to be fixed without a tool chain that the development PC allows to run.
- **Choice:** Qt's libjpeg-turbo is already installed and reports the warnings. A dependency-free C++ checker with a plain
  C interface and `ctypes` replaces it only where it loads. MinGW-w64 builds it.
- **Alternatives:** pybind11 and Visual Studio (large installation, administrator rights, one build per Python version).
- **Limits:** Qt's warnings arrive through a message handler for the whole process; messages that do not belong
  to a check are passed on unchanged.
- **Security:** decoding stays in the main process until ADR-004.
- **Test:** `tools/measure_damage_detection.py`, `tests/test_phase1_integrity.py`.

## ADR-010 – "Complete" needs a checksum (accepted)

- **Problem:** a file can decode without a warning and still contain foreign data.
- **Choice:** `complete` only when checksums inside the file cover its content. Everything else is `unknown` with a reason.
- **Alternatives:** trusting the strict check (28 of 240 generated cases would be wrong).
- **Limits:** most photos now say "unknown", which needs an explanation in the user guide.
- **Security:** none.
- **Test:** `tests/test_audit_defects.py`, `tests/test_phase1_integrity.py`.

## ADR-011 – Shorten output paths instead of using long Windows paths (accepted)

- **Problem:** exports failed above 259 characters.
- **Choice:** names and folders are shortened, the extension stays, the full name goes to the manifest.
- **Alternatives:** `\\?\` paths. Many programs, among them older viewers, could not open the exported files.
- **Limits:** `adb pull` of whole folders creates its own names; RecoverX can only explain a failure.
- **Security:** shortened names pass the same cleaning.
- **Test:** `tests/test_audit_defects.py`.

## ADR-012 – Download adb from Google on request (accepted)

- **Problem:** the portable package failed on other PCs with "adb.exe was not found".
- **Choice:** after the user accepted Google's terms, the app downloads one fixed version from `dl.google.com`, compares
  its SHA-256 and unpacks only the files `adb` needs into the data folder.
- **Alternatives:** including `adb` in the package (Google's SDK licence, section 3.4, forbids it); asking users to install
  it (failed in practice); always the newest version (its content could not be checked).
- **Limits:** one click and internet are needed once per PC; a new version needs a new checksum in the code.
- **Security:** a changed or damaged file is refused, also when the user supplies it. The files are signed by Google.
- **Test:** `tests/test_platform_tools.py`, `tests/test_ui_smoke.py`.

## ADR-013 – Search for split photos in a program of its own, with a Python version beside it (accepted)

- **Problem:** photos stored in several pieces were found damaged although all their data was still on the card.
- **Choice:** an A* search over the free clusters. The C++ version is a separate program, not a library function. The Python
  version follows the same rules and is used where Windows refuses the program.
- **Alternatives:** only C++ (would do nothing on PCs with Smart App Control); a function in `rx_media` (could not be
  stopped, and a crash would end RecoverX); joining neighbouring free clusters only (misses most real cases).
- **Limits:** two versions must be kept equal; a test compares them. The Python version is too slow for many large photos and for 4 KB clusters.
- **Security:** the program reads the image only, and gets no other rights or data. Its answer is checked like foreign
  input. This is not yet the general worker process of ADR-004.
- **Test:** `tests/test_photo_rebuild.py`, `native/cpp/tests/jpeg_rebuild_test.cpp`, `tools/measure_photo_rebuild.py`.
