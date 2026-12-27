# RecoverX

[![CI](https://github.com/dubeycode/recover_X/actions/workflows/ci.yml/badge.svg)](https://github.com/dubeycode/recover_X/actions/workflows/ci.yml)
[![Licence: PolyForm Noncommercial 1.0.0](https://img.shields.io/badge/licence-PolyForm%20Noncommercial%201.0.0-blue)](LICENSE)

Windows desktop application for **authorized** Android shared-storage export and removable-media
(SD card / USB image) recovery. Every result is validated and labelled; nothing is promised that the
storage cannot support.

> RecoverX sells trust, not impossible promises.

**Full user guide (install, every screen, workflows, output locations, troubleshooting):
[docs/USER_GUIDE.md](docs/USER_GUIDE.md)** · **Recovery engine, audit and proof of concept:
[docs/RECOVERY_ENGINE.md](docs/RECOVERY_ENGINE.md)**

**RecoverX 2.0 (in development):** [progress](docs/PROGRESS.md) · [audit](docs/01-existing-system-audit.md) ·
[decisions](docs/DECISIONS.md) · [known limitations](docs/26-known-limitations.md)

## v0.6.0 – honest results and resumable scans

- **Damaged files are noticed far more often.** Photos pass a strict JPEG check. "Complete" is stated only when
  checksums inside the file prove it (PNG, ZIP, Office); for other formats the app says that it cannot know.
- **Pause and continue.** A Deep Scan can be paused, and continued later after a cancel, a crash or a restart.
- **A changed image is refused** instead of being scanned as if it were the registered one.
- **Damaged filesystem records** are skipped one by one; they no longer stop a scan or fill the memory.
- **Reports** show recovery status, confidence, original names and the reason for every limitation.
- Long names and folders no longer break exports, and 10,000 results open in about 0.4 s instead of 3 s.

All ten defects of the [audit](docs/01-existing-system-audit.md#4-confirmed-defects) are fixed. Details:
[changelog](docs/CHANGELOG.md).

## v0.5.0 – core recovery engine in the app

| Capability | Status |
|---|---|
| Allocation map of an image: allocated / unallocated / metadata / unknown / unreadable | ✅ tested |
| **Quick Scan**: deleted FAT12/16/32 entries, exFAT entry sets, ext2/3/4 inodes + directory slack; proven original names; every cluster checked against the FAT/bitmap; content validated | ✅ tested |
| **Deep Scan**: carving of **unallocated space only** (existing files are never reported); optional carving of space without an allocation map, clearly labelled | ✅ tested |
| Carvers + validators: JPEG, PNG, PDF, ZIP/DOCX/XLSX/PPTX/ODF/EPUB, MP4/MOV/3GP, WAV | ✅ tested |
| Result fields: recovery ID, original/generated name, type, size, source, offset/extents, method, allocation, validation, confidence, complete/partial, preview, failure reason | ✅ tested |
| Device Analysis (image and Android) with the reason for every unavailable method | ✅ tested |
| Mandatory proof of concept: delete → invisible → residual bytes → found → exported → SHA-256 equal; negative cases; independent pyfatfs cross-check | ✅ passes |
| SD Card page: Device analysis, Quick Scan, Deep Scan; Results page with every field, filter by recovery status, export under proven original names | ✅ tested (headless UI tests) |
| Android **Deleted photo search**: trash, recycle bins, thumbnails and caches compared with the gallery – only items with evidence of deletion shown by default; sorted by type (photos, videos, audio, documents, contact files); nothing is saved until you click Save | ✅ tested (simulated Android 11 phone) |
| Android **Device analysis**: read-only probes (raw read of userdata, encryption, bootloader, root, SELinux) | ✅ tested (simulated phone); ⚠ to be run on a real phone |

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt     # once: adds pyfatfs for the cross-check
.\.venv\Scripts\python.exe -m tools.poc_deleted_recovery D:\PoC_output # step-by-step demo with real files
```

## What works (milestones 1–2 + recently deleted phone files, v0.3.0)

| Capability | Status |
|---|---|
| Cases with recorded owner authorization, append-only audit log | ✅ tested |
| ADB device detection: authorized / unauthorized / offline / no-permissions / recovery | ✅ tested (fake ADB) |
| Device info via `getprop` / `df` (authorized devices only) | ✅ tested (fake ADB) |
| Export of explicitly selected shared-storage folders (`adb pull`), hashed + manifest | ✅ tested (fake ADB that copies adb's folder behaviour as observed on a real phone) |
| **Recently deleted phone files**: Android 11+ trash (`.trashed-*`, ~30 days) and app recycle bins in shared storage, recovered read-only with original names, erase date shown, hashed + manifest | ✅ tested (fake ADB modelled on a real Android 11 phone; search verified on that phone) |
| **Photo previews from caches** (no root): thumbnail databases (`.thumbdata*`), `.thumbnails` folders and hidden app image caches in shared storage are copied read-only and every preview image is carved out, validated, de-duplicated and shown in a grid; manifest maps each preview to its cache file and offset | ✅ tested (fake ADB with a multi-image thumbnail database) |
| **Contacts, messages & call log backup** (no root): read over Android's content providers (`content query`, read-only) on an unlocked phone — contacts saved as a `.vcf` (vCard 3.0), messages and call log as `.csv`; a provider the phone refuses to a USB client is reported and the rest still saved; hashed + manifest | ✅ tested (fake ADB modelling `content query`, commas and multi-line bodies) |
| Raw disk-image registration: read-only, SHA-256, MBR/GPT, FAT/exFAT/NTFS/ext/F2FS identification | ✅ tested |
| Evidence-based feasibility label (no percentages) | ✅ tested |
| JPEG / PNG / PDF signature carving with structure walking | ✅ tested |
| Validation labels: validated, partially valid, corrupted, incomplete, not validated + exact duplicates | ✅ tested |
| Cancellable background scans with partial results, scan history | ✅ tested |
| Export to a separate drive, no overwrite, hash re-verification, CSV manifest | ✅ tested |
| **Original folders restored on saving** (FAT, exFAT, ext) when the card's own records name them; unknown folders are marked, never guessed | ✅ tested (synthetic images) |
| **Split photos put together**: when a deleted JPEG was stored in several pieces, both scans search the free space nearby for them ([how](docs/31-photo-rebuild.md)) | ✅ tested (generated photos); C++ version ⚠ not run yet |
| PySide6 UI: Home, Phone, Memory card / USB and Found files; under *More*: What happened? (12 situations, honest outlook + right screen), Cases, History, Reports, Overview, Settings, About | ✅ smoke-tested |
| Case reports: HTML + PDF + CSV (findings, exports, audit), facts vs. assumptions, hashed and audited | ✅ tested (v0.2.0) |

Not yet: NTFS/F2FS metadata, SQLite analysis, backup analysis,
GIF/WebP/BMP/AVI carving, reassembly of split files other than photos, signed installer. See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Portable version: nothing to install

**[Download the latest test version](https://github.com/dubeycode/recover_X/releases)**

`RecoverX-<version>-portable.zip` runs on 64-bit Windows 10 and 11 without Python, a compiler or administrator rights:
extract it and double-click `RecoverX.cmd`. Build it with `python -m tools.build_portable`
([details](docs/23-build-and-packaging.md)). The steps below are only for developers.

## Setup (Windows PowerShell)

```powershell
winget install --id Python.Python.3.12 --scope user     # only if Python 3.12 is not installed
git clone https://github.com/dubeycode/recover_X.git
cd recover_X
& "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe" -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

ADB: *Phone → Set up phone connection* downloads it from Google and checks it. RecoverX first looks for `adb.exe` in Settings → `tools\adb.exe`
→ `PATH` → `%LOCALAPPDATA%\Android\Sdk\platform-tools`.

## Run

```powershell
.\.venv\Scripts\python.exe main.py              # start the app
.\.venv\Scripts\python.exe main.py --self-test  # build every screen headlessly and exit
```

## Test

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt    # once: test and build tools
.\.venv\Scripts\python.exe -m pytest            # all tests (synthetic data only)
.\.venv\Scripts\python.exe -m pytest tests\test_carver.py -v
```

## Typical workflow

1. **Home** → choose what you want to get back. The first action asks whose device it is; the answer is recorded.
2. **Memory card / USB** → *Choose image file…* (create the image first with a dedicated imaging tool;
   raw `\\.\PhysicalDrive` access is refused) → *Quick scan*, then *Deep scan* if something is missing.
3. **Found files** → tick → *Save ticked files…* to another drive. *Keep original folders* rebuilds the card's folders.
4. **Phone** → accept the USB-debugging prompt on the phone →
   **Copy files** tab: *Show folders* → tick e.g. DCIM → *Copy ticked folders*;
   **Recently deleted** tab: *Find deleted files* → *Recover ticked files*;
   **Deleted photos** tab: *Search phone*;
   **Contacts & messages** tab: tick what you want → *Back up ticked items*.
5. **More → Reports** → HTML / PDF / CSV. Repair shops record the full job under **More → Cases** first.

What RecoverX does **not** promise: files deleted *permanently* from a phone's internal storage (trash emptied,
older than ~30 days) cannot be recovered over USB on modern Android by any tool (file-based encryption, TRIM).

Data (SQLite DB, JSON-lines logs, settings) lives in `%LOCALAPPDATA%\RecoverX`
(override with `RECOVERX_DATA_DIR`).

## Contributing, security and licence

- [CONTRIBUTING.md](CONTRIBUTING.md) – set-up, rules and pull requests. **Never attach real customer data.**
- [SECURITY.md](SECURITY.md) – report vulnerabilities privately.
- [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md)

### Licence

The source code is public under the [PolyForm Noncommercial License 1.0.0](LICENSE). This is a *source-available* licence,
not an open-source licence, because it does not allow commercial use.

| Allowed for free | Needs a separate commercial licence |
|---|---|
| Private use, study, hobby projects | Repair shops and data-recovery services |
| Schools, charities, public research, government | Use inside a company for its business |
| Changing the code and sharing it under the same terms, not commercially | Selling RecoverX or a product built from it |

This table is only a summary; the licence text decides. For a commercial licence, contact
[@dubeycode](https://github.com/dubeycode). Copies must include the licence and the line in [NOTICE](NOTICE). There is no
warranty. Third-party software: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
