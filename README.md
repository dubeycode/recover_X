# RecoverX

Windows desktop application for **authorized** Android shared-storage export and removable-media
(SD card / USB image) recovery. Every result is validated and labelled; nothing is promised that the
storage cannot support.

> RecoverX sells trust, not impossible promises.

**Full user guide (install, every screen, workflows, output locations, troubleshooting):
[docs/USER_GUIDE.md](docs/USER_GUIDE.md)** · **Recovery engine, audit and proof of concept:
[docs/RECOVERY_ENGINE.md](docs/RECOVERY_ENGINE.md)**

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
| Android **Deleted photo search**: trash, recycle bins, thumbnails and caches compared with the gallery – only items with evidence of deletion shown by default | ✅ tested (simulated Android 11 phone) |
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
| Raw disk-image registration: read-only, SHA-256, MBR/GPT, FAT/exFAT/NTFS/ext/F2FS identification | ✅ tested |
| Evidence-based feasibility label (no percentages) | ✅ tested |
| JPEG / PNG / PDF signature carving with structure walking | ✅ tested |
| Validation labels: validated, partially valid, corrupted, incomplete, not validated + exact duplicates | ✅ tested |
| Cancellable background scans with partial results, scan history | ✅ tested |
| Export to a separate drive, no overwrite, hash re-verification, CSV manifest | ✅ tested |
| PySide6 UI: Dashboard, How Was Data Lost? (12 situations, honest outlook + right screen), Cases, Android, SD Card, Results, History, Reports, Settings, About | ✅ smoke-tested |
| Case reports: HTML + PDF + CSV (findings, exports, audit), facts vs. assumptions, hashed and audited | ✅ tested (v0.2.0) |

Not yet: NTFS/F2FS metadata, report columns for the new fields, SQLite analysis, backup analysis,
GIF/WebP/BMP/AVI carving, fragment reassembly, installer. See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Setup (Windows PowerShell)

```powershell
cd D:\recover_X
winget install --id Python.Python.3.12 --scope user     # only if Python 3.12 is not installed
& "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe" -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

ADB: install Android SDK Platform-Tools (`winget install --id Google.PlatformTools`). RecoverX looks for `adb.exe` in Settings → `tools\adb.exe`
→ `PATH` → `%LOCALAPPDATA%\Android\Sdk\platform-tools`.

## Run

```powershell
.\.venv\Scripts\python.exe main.py              # start the app
.\.venv\Scripts\python.exe main.py --self-test  # build every screen headlessly and exit
```

## Test

```powershell
.\.venv\Scripts\python.exe -m pytest            # all tests (synthetic data only; 166)
.\.venv\Scripts\python.exe -m pytest tests\test_carver.py -v
```

## Typical workflow

1. **Cases & New Recovery** → record customer, who authorized the work and the scope → create.
2. **SD Card Recovery** → *Add disk image…* (create the image first with a dedicated imaging tool;
   raw `\\.\PhysicalDrive` access is refused) → review hash, layout and feasibility → *Start scan*.
3. **Recovery Results** → review statuses, preview on request → tick → *Export checked…* to another drive.
4. **Reports** → choose HTML / PDF / CSV → *Generate report* (default folder `%LOCALAPPDATA%\RecoverX\reports`).
5. **Android Devices** → *Refresh* → accept the USB-debugging prompt on the phone → *Read device info*
   → **Current files** tab: *Load folders* → tick e.g. DCIM → *Export*;
   **Recently deleted** tab: *Find deleted items* → *Recover checked items*;
   **Photo previews** tab: *Find cache files* → *Extract previews*.

What RecoverX does **not** promise: files deleted *permanently* from a phone's internal storage (trash emptied,
older than ~30 days) cannot be recovered over USB on modern Android by any tool (file-based encryption, TRIM).

Data (SQLite DB, JSON-lines logs, settings) lives in `%LOCALAPPDATA%\RecoverX`
(override with `RECOVERX_DATA_DIR`).
