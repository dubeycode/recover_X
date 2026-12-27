# RecoverX – Architecture, Decisions & Roadmap

Living document. It merges the *Product Concept v1.0* PDF and the *Master Development Prompt*, and records
where the implementation deliberately differs from them. Update the **Status** section with every milestone.

> RecoverX 2.0 planning starts from this document: [03-system-architecture.md](03-system-architecture.md),
> [DECISIONS.md](DECISIONS.md), [PROGRESS.md](PROGRESS.md).

## 1. Language decision: Python now, native code only when measured

- The whole product is **Python 3.12 + PySide6** (both source documents agree on this).
- The carving hot path runs in C: header search is one compiled `re.finditer` **per file type** per 8 MiB chunk
  (a single alternation of all types loses the regex prefix scan and ran at only ~25–47 MiB/s – corrected in v0.4.0),
  end-marker search uses `bytes.find`, CRC uses `zlib.crc32`, hashing uses `hashlib`. Python only runs per
  *candidate*, not per byte. Measured Deep Scan: ≈240 MiB/s (docs/RECOVERY_ENGINE.md §7.4).
- **Rust is deferred** until profiling shows a bottleneck that Python can't fix. One optional C++ module checks JPEG data
  strictly and searches signatures for Deep Scan (same result as the Python search) ([06-cpp-architecture.md](06-cpp-architecture.md)); RecoverX works without it.
  The `ByteSource` interface (`size`, `read_at`) is the seam: a native reader or scanner can be swapped in without
  touching services or UI. Candidates for a native module later: raw-device reading, ext4/F2FS parsing.
  The search for split photos is a separate C++ program with a Python version beside it ([31-photo-rebuild.md](31-photo-rebuild.md)).

## 2. Layers (UI never contains recovery logic)

```
ui/            PySide6 pages, theme, QThreadPool workers (cancellable)
services/      case, scan, session (states, checkpoints), source_identity,
               recovery (Quick/Deep/Device Analysis), export, android, report  ← the only API the UI calls
security/      authorization gate (every service checks it)
engines/       allocation.py (allocation map, region classes)
               filesystem/ (partition analyzer, fat, exfat, ext4, volumes)
               carving/ (carver + jpeg, png, pdf, zip, mp4, wav walkers, reader)
               recovery/ (logical, metadata_engine = Quick Scan, deep_engine = Deep Scan, content, model, analysis)
validation/    status enum, image/pdf/zip/mp4/wav validators, duplicate detector
analysis/      feasibility (qualitative labels + reasons)
adb/           adb client (injectable runner), device manager, shared-storage export policy
sources/       ByteSource, BytesSource, SliceSource, ExtentSource, DiskImageSource (read-only)
database/      versioned SQLite migrations (PRAGMA user_version), repository
core/ utils/   config, errors, JSON logging, cancellation, hashing, path safety
tools/         developer-only: rx_images (synthetic FAT/exFAT/ext4 images with driver-faithful deletion),
               poc_deleted_recovery (step-by-step proof of concept)
```

The recovery engine architecture, the audit that led to it, the rules and the proof of concept are in
**[RECOVERY_ENGINE.md](RECOVERY_ENGINE.md)**.

## 3. Key design decisions

| Topic | Decision | Why |
|---|---|---|
| Carved data on disk | Findings store *offset + length + SHA-256* only; bytes are read from the image at preview/export time | No temporary copies of customer data |
| Boundary detection | Walk format structure (JPEG segments/scans, PNG chunks + CRC, PDF `%%EOF` + incremental updates) instead of "first footer" | Avoids cutting JPEGs at EXIF thumbnails; PNG CRCs prove chunk integrity |
| False positives | Hits whose following bytes don't follow the format are rejected and counted, not stored | Keeps results honest without flooding the list |
| Embedded files | Hits inside an already **validated** candidate are skipped and counted | Thumbnails/images inside PDFs are not double-reported; unvalidated spans never hide other files |
| Duplicates | Stored as `duplicate_of` alongside the real validation status | "Duplicate" never hides whether the bytes are valid |
| Export safety | New folder per export, `xb` exclusive file creation, different drive by default, never inside the image's folder, re-hash must equal scan-time hash | Source is never overwritten; changed sources are detected |
| Authorization | Case requires *authorized by* + *scope* + explicit confirmation; enforced in services, not only UI | Cannot be bypassed by another UI or script |
| Audit | `audit_logs` has triggers that abort UPDATE/DELETE | Append-only history |
| Raw devices | `\\.\PhysicalDriveN` refused in MVP | Operator images the card first; original is preserved |
| ADB export | Only below `/sdcard` (user 0); root, `Android`, `Android/data`, `Android/obb` refused; remote shell args `shlex.quote`d | User-accessible shared storage only |
| ADB folder copy | `adb pull` into a local folder name that does not exist yet | adb copies a folder *into* an existing local folder (DCIM/DCIM), *as* a new one otherwise (seen on a real phone) |
| Recently deleted phone files | One fixed remote `find … -exec stat` lists `.trashed-<expiry>-<name>` files (Android 11+ MediaStore trash) and files inside recycle-bin folders (hidden folder names containing trash/recycle, plus known plain names); classified in Python; Android/data and Android/obb pruned; each file `adb pull`ed to a reserved, never-overwritten local name; original name restored; marker line proves the search completed | The only deleted data a non-rooted modern phone still holds; permanently deleted files are cryptographically erased (FBE per-file keys) and TRIMmed, so the app does not pretend otherwise |
| Contacts / messages / call log | Read-only `content query` of the contacts, `sms` and `call_log` content providers (fixed URIs and projections, free-text column placed last); rows parsed on the `", <column>="` boundaries the tool inserts, multi-line bodies rejoined; written as vCard 3.0 (`.vcf`) and `.csv`; a provider the `shell` user is refused is reported per-item and skipped, not fatal | These are live provider rows, not files, so `adb pull` cannot reach them; nothing is written to the phone and a lock is never bypassed; deleted contacts/messages are **not** recovered (they sit in app-private databases) |
| Feasibility | Labels: favorable / possible with limitations / low / not accessible / insufficient evidence, with sampled factors | No validated statistical model exists, so no percentages |
| Previews | Only on explicit click, decoded by Pillow with a 64 MP pixel limit, thumbnail only | Privacy + decompression-bomb protection |
| Allocation-aware Deep Scan (v0.4.0) | Carve only unallocated clusters/blocks of parsed filesystems; space without an allocation map only on request and labelled `carved_unmapped` | Carving whole images reported existing files as if recovered |
| Quick Scan = metadata only (v0.4.0) | Reads deleted FAT/exFAT/ext records; shares no traversal code with Deep Scan | The two modes must find different evidence, not run the same walk |
| Original names (v0.4.0) | Kept only when proven: LFN checksum, intact exFAT set checksum, ext slack name of a freed inode | A guessed name presented as original would be a fabricated fact |
| Recovery status (v0.4.0) | `assess()` is the single rule set; *Recoverable* only after reconstruction **and** validation; confidence high/medium/low/none with reasons | One place to audit; no percentages |
| Extents (v0.4.0) | Findings store `extents_json`; export/preview read through `ExtentSource` | exFAT FAT chains and skipped clusters are not contiguous |
| Schema change vs. prompt | Added `validation_detail`, `end_marker_found`, `duplicate_of`, scan counters, `export_kind`; dropped `confidence_label` | A free-text "confidence" invited made-up certainty; detail lists the checks that actually ran |

## 4. Dependencies

| Package | Why |
|---|---|
| PySide6 | Desktop UI (required by both documents) |
| Pillow | Full decoding to validate JPEG/PNG and to render bounded previews |
| pytest, ruff, cmake, ninja (dev only) | Tests, lint, optional C++ module |
| pyfatfs 1.1.0 (dev only, `requirements-dev.txt`) | Independent FAT implementation to cross-check the engine on images RecoverX did not write |

Standard library covers SQLite, hashing, zlib CRC, regex, subprocess (ADB).

## 5. Roadmap (do not skip)

| # | Milestone | Status |
|---|---|---|
| 1 | Foundation + MVP core: UI shell, cases/authorization, ADB detection & export, disk-image source, JPG/PNG/PDF carving, validation, scan history, safe export | ✅ done (v0.1.0) |
| 2 | Reports: PDF + CSV case report (methods, findings, limitations, hashes, facts vs. assumptions) | ✅ done (v0.2.0) |
| 3 | Core recovery engine: FAT12/16/32, exFAT, ext2/3/4 parsers, allocation maps, Quick Scan (deleted records), allocation-aware Deep Scan, ZIP/DOCX/MP4/MOV/WAV carvers, candidate model, Device Analysis, proof of concept | ✅ engine done (v0.4.0) – **UI integration next** |
| 3b | UI integration: SD Card page modes, Results columns; Android Deleted photo search + Device analysis | ✅ done (v0.5.0) |
| 3c | Report columns for the new fields ✅ (v0.6.0); verification on an owner's real SD card and phone | next |
| 4 | More carvers: GIF, BMP, WebP, AVI (RIFF), TXT heuristics; NTFS / F2FS metadata; JPEG fragment reassembly (✅ baseline photos, unreleased) | planned |
| 5 | SQLite analyzer: header, B-tree pages, freelist, WAL, deleted-record *candidates* | planned |
| 6 | Backup analysis: documented, owner-provided formats only, with fixtures | planned |
| 7 | Commercial readiness: portable ZIP (done), signed installer, retention/secure-delete controls, editions, independent validation | planned |

## 6g. Status – unreleased (2026-12-27): split photos

- Quick Scan and Deep Scan put baseline JPEG photos together whose pieces lie in different free clusters
  (`engines/recovery/photo_rebuild.py`, search in `jpeg_rebuild.py` and `native/cpp/src/jpeg_rebuild.cpp`). ADR-013,
  [31-photo-rebuild.md](31-photo-rebuild.md). Engine version `recovery-0.6.0`; no schema change.
- 407 tests pass, 15 are skipped (they need the C++ code). **Not yet verified** with a real card. The C++ program compiles but has not
  been run: Windows refuses it on the development PC, so its first run is in CI.

## 6f. Status – unreleased (2026-12-27): original folders

- `ExportService.export_findings(original_folders=True)` rebuilds the folders below the status folder; the *Found files*
  page has a check box for it, on by default. `utils/paths.py:make_subdir` creates the folders from untrusted names: no
  way out of the destination, too long paths shortened, clashes between a file and a folder numbered.
- No schema change: the folder was already stored in `findings.metadata_json`, so it also works for older Quick Scans.
- 371 tests pass, 14 are skipped. **Not yet verified** with a real card.

## 6e. Status – v0.6.0 (2026-12-26): audit defects fixed, scan sessions, public repository

- All ten defects of the [audit](01-existing-system-audit.md#4-confirmed-defects) are fixed.
- New: `services/session.py` and `services/source_identity.py` (schema 4), `validation/jpeg_strict.py`,
  `recoverx/native` with `native/cpp`, `utils/process.py`; pause, resume and *Continue scan* on the SD Card page.
- "Complete" needs a checksum (ADR-010). Reports contain all v0.4 result fields.
- Licence, contribution rules and CI workflow (ADR-008).
- 326 tests pass on the development PC, 12 are skipped (9 of them need the C++ module, which Windows refuses there).
- The C++ module and the CI workflow pass on GitHub.
- **Not yet verified:** real cards and camera photos.

## 6d. Status – v0.5.0 (2026-12-22): engine in the app, Android search and probes

- SD Card page (now *Memory card / USB*): *Device analysis* (now *Check image*), *Quick Scan*, *Deep Scan* (+ "also search space without an allocation map",
  off by default) replace the v0.3 whole-image carve; live list shows ID, name, method, allocation, status,
  confidence. Results page: new columns, filter by the six recovery statuses (older scans listed separately),
  *Select recoverable*, full detail panel (`RichText` widget, wraps and scrolls).
- Android: the *Photo previews* tab listed every preview found (on the owner's phone ≈1,455, almost all of photos
  still in the gallery). Replaced by *Deleted photo search* (`adb/deep_scan.py`, now wired and tested): every
  image is compared with the gallery (MediaStore ids, dHash); default view shows only items with evidence of
  deletion (trash copies → *Backup available*, previews of photos no longer in the gallery → *Partially
  recoverable*). New *Device analysis* tab (`adb/capabilities.py`): read-only probes – one-block `dd` read of
  userdata into `/dev/null`, `id`, `getenforce`, `su` lookup (never executed), `/proc/mounts`, crypto and
  bootloader properties.
- `ThumbnailCacheScanner` remains as a module (tests) but is no longer on a screen.
- Since 2026-12-26 a search keeps nothing by itself: its copies live in `<data_dir>/temp` (`utils/workspace.py`) and are
  removed by the next search, another phone, closing the app, or the next start after a crash (a lock file protects a
  second running RecoverX). Saving is a separate step, `AndroidService.save_photo_search`; only it adds `exports` rows.
- Fixed after the first run on the owner's phone (Infinix X675): the deleted-photo search hung while copying 1,460
  gallery thumbnails. `AdbClient.run_cancellable` read adb's output only after exit; a multi-file `adb pull` prints a
  line per file, filled the 4 KiB Windows pipe after ~40 files and blocked forever. Output is now drained while
  waiting (`communicate(timeout=…)` loop, cancel still works); the gallery step reports progress. Regression tests
  use a real child process with 200 KB of output (the old logic reproducibly deadlocks on it).
- 168 tests pass. Verified on the real phone: adb itself pulls 20 thumbnails in 0.24 s.

## 6c. Status – v0.4.0 (2026-12-22): core recovery engine

- Audit (docs/RECOVERY_ENGINE.md §2): the image scan carved every byte without an allocation map, so existing files
  could be reported like recovered ones; no filesystem metadata was read; only JPEG/PNG/PDF.
- New: `engines/allocation.py`, `engines/filesystem/{fat,exfat,ext4,volumes,common}.py`,
  `engines/recovery/*`, `engines/carving/{zip,mp4,wav}.py`, `validation/media_validators.py`,
  `sources.ExtentSource`, `services/recovery_service.py`, schema v3 (candidate fields + `scans.stats_json`),
  `tools/rx_images.py`, `tools/poc_deleted_recovery.py`, `requirements-dev.txt`.
- Carver: region-restricted carving, one regex per type (~10× faster), ZIP member headers not re-reported,
  lone `ftyp` rejected. Export: extents, proven original names, refuses candidates without content, manifest with
  method/allocation/confidence/status (formula-neutralised: names come from untrusted disks).
- Fixed during testing: ext4 inode fields were unpacked 2 bytes off (missing `uid`).
- Proof of concept and negative cases pass; independent pyfatfs cross-check passes. 161 tests pass.
- **Not yet:** UI uses the old whole-image carve scan; v0.4.0 engines are reachable through `RecoveryService` and the
  PoC tool only. Not verified on images made by real Windows/Android formatters.

## 6b. Status – v0.3.0 (2026-12-07): recently deleted phone files

- New `recoverx/adb/deleted_items.py`, `AndroidService.scan_deleted_items / export_deleted_items`,
  `ExportService.record_adb_deleted_export` (manifest with original name, phone path, erase date), audit actions
  `adb_deleted_items_scanned / _export_started / _exported / _export_aborted`, report facts for both.
  Exports reuse `export_kind='adb_pull'` (no schema change); the source reference holds the phone path.
- Android page (now *Phone*): *Current files* (now *Copy files*) and *Recently deleted* tabs; shared destination, cancel, progress and log.
- Fixed: folder export produced `DCIM/DCIM/...` with real adb (fake ADB in tests mirrored the wrong behaviour;
  it now models real adb).
- Checked on a real phone (Infinix HOT 11 2022, Android 11, FBE, not rooted): device states, the search command
  (found 3 `.trashed-*` files), adb pull layout. 0 of 1,546 thumbnails were orphaned: Android 11 deletes thumbnails
  with the media, so thumbnail caches are not offered as a recovery source.
- Not yet seen on a device: recycle-bin folder names of other brands (from public documentation).
- 104 automated tests pass.

## 6. Status – milestone 2 (2026-12-07, v0.2.0, engine carver-0.1.1)

- Reports (`recoverx/reporting/`, `services/report_service.py`, Reports page): built only from recorded data;
  HTML (all values escaped, no scripts/external resources), PDF via Qt `QTextDocument` → `QPdfWriter` (no new
  dependency), CSV for findings / exports / audit with spreadsheet-formula neutralisation. Sections: case &
  authorization, summary, **observed facts**, **interpretation & assumptions**, sources (hash, layout, feasibility),
  scans (engine version, parameters), findings (first 500; CSV has all), exports with hashes, limitations, audit trail.
  Each report goes into a new folder; every file is SHA-256 hashed, stored in the `reports` table (schema v2) and
  audited. Closed cases can be reported; cases without authorization cannot.
- PDF output checked visually on the native Windows platform; tests extract PDF text to make sure real glyphs are
  rendered (headless Qt needs `QT_QPA_FONTDIR`, set in tests and `--self-test`).
- 91 automated tests pass.

## 6a. Status – milestone 1 (2026-12-07)

- 84 automated tests pass (`pytest`), all on synthetic data: carving ground truth, chunk-boundary signatures,
  thumbnails, truncation, CRC damage, PDF updates/bad xref, false positives, size limits, cancellation, pixel bombs,
  partition layouts, feasibility, ADB parsing/policy (fake runner), end-to-end case→scan→export, audit immutability,
  path safety, UI smoke.
- **Not yet verified on real hardware:** ADB against a physical phone, scans of real multi-GB SD images
  (performance unmeasured). Do this before claiming production readiness.
- Known limitations at that time: no fragment reassembly; 512-byte sector assumption; FAT/exFAT names not recovered yet;
  incomplete candidates can be as large as the per-type limit (flagged `length_is_limit` and explained in the
  result detail); a PDF containing an uncompressed embedded `%PDF-` is cut at that header (reported incomplete);
  hits inside a *partially valid* or unvalidated candidate are still reported separately, so e.g. images inside a
  damaged PDF can appear both inside it and as their own candidates.
- Review 2026-12-07 (docs/REVIEW_carving_export.md) fixes: linearized PDFs use the confirmed `/L` length;
  sources are size-checked once and refusals apply to every finding; export audit records
  completed / cancelled / failed truthfully, manifest failures are reported; a file whose DB record fails is removed;
  PNG IHDR must be 13 bytes; JPEG scan data jumps straight to the next real marker.
