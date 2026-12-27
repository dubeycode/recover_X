# RecoverX – Core Recovery Engine (v0.4.0 engine, in the app since v0.5.0)

Audit of the implementation before v0.4.0, the corrected architecture, and how it is proven.
Written 2026-12-22. Keep the **Status** and **Test results** sections current.

---

## 1. The register-and-cupboard model

A filesystem keeps a **register** (directory entries, allocation table/bitmap, inodes) that says which
**cupboard** (cluster/block) holds which file. Deleting a file changes the register – the entry is marked deleted,
the cupboards are marked free – but the content stays in the cupboards until something new is written there.

- A file explorer reads only the register → after deletion the file is invisible.
- A recovery engine reads the register **and** the cupboards the register now calls free.

RecoverX therefore has two independent ways to find deleted content:

| | Quick Scan | Deep Scan |
|---|---|---|
| Reads | The register's **deleted records** (FAT `0xE5` entries, exFAT entry sets with InUse cleared, ext inodes with `dtime` + directory slack) | The **free cupboards**: every unallocated cluster/block, byte by byte |
| Needs | The record still exists | Nothing from the register except "which cupboards are free" |
| Gives | Original name (when provable), folder, times, size, exact layout when known | Content only; name only if a deleted record points at the same place |
| Fails when | The record was wiped or reused (e.g. some tools compact directories) | Content is overwritten, blank or encrypted, or stored in pieces (photos: see [31](31-photo-rebuild.md)) |

---

## 2. Audit of the implementation before v0.4.0

### 2.1 What the software actually scanned

| Area | Method | Kind |
|---|---|---|
| SD card / USB **disk images** (`services/scan_service.run_carve_scan`) | JPEG/PNG/PDF signature carving over **every byte of the image** | Raw analysis – but with no allocation map |
| Android **Copy files** (`adb/shared_storage_export.py`) | `find` + `adb pull` in `/sdcard` | Logical file discovery |
| Android **Recently deleted** (`adb/deleted_items.py`) | `find` for `.trashed-*` files and recycle-bin folders, `adb pull` | Logical discovery of copies that still exist as files |
| Android **Deleted-photo search** (`adb/deep_scan.py`, in the UI) and `adb/thumbnail_cache.py` | Trash, recycle bins, thumbnails and hidden caches pulled with ADB; container files carved for embedded **photos (JPEG/PNG), videos (MP4/MOV/3GP), audio (M4A/WAV) and PDFs**; every image matched against the gallery | Logical discovery + multi-type carving of shared-storage cache files |
| Android **Contacts & messages** (`adb/personal_data_export.py`) | Read-only `content query` of the contacts, SMS and call-log content providers; rows written as vCard 3.0 (`.vcf`) and `.csv` | Logical read of live provider data (not files, not deleted data) |

No code used `os.walk` / `os.listdir` / `pathlib` traversal, MTP or recycle-bin folders on the PC as a "recovery"
source. All Android work is logical by necessity (see §6).

### 2.2 Did it perform real raw storage analysis?

**Partly.** The image carver read raw bytes and was format-aware, but:

1. **It did not distinguish allocated from unallocated space.** It carved the whole image, so a photo that still
   exists on the card was reported exactly like a deleted one. That is the "file manager disguised as recovery"
   problem: existing files could be presented as recovered.
2. **No filesystem metadata was parsed.** FAT/exFAT/ext were only *identified*; deleted directory entries, names,
   folders, timestamps and cluster allocation were never read.
3. Only JPEG, PNG, PDF were carved.
4. Results had no recovery method, allocation status, confidence, completeness or original name.
5. The performance claim in ARCHITECTURE.md ("header search runs at C speed") did not hold: the types were combined
   into one regex alternation of named groups, which disables the regex engine's literal-prefix scan. Measured on
   zero-filled data: ~47 MiB/s with the original three types, ~25 MiB/s with six. Fixed in v0.4.0 with one pattern
   per type (~2 GiB/s per pattern; whole Deep Scan ≈240 MiB/s, §7.4).

### 2.3 Missing modules (now built, see §3)

Filesystem Metadata Recovery Engine, allocation map / Unallocated Space Recovery Engine, ZIP/MP4/WAV carvers and
validators, recovery-candidate model with the required fields, separated Quick Scan / Deep Scan / Device Analysis,
and the proof-of-concept test.

### 2.4 Storage sources technically supported

| Source | Status |
|---|---|
| Raw disk images (`.img`, `.dd`, `.raw`, `.bin`): MBR, GPT or no partition table | ✅ read-only |
| FAT12 / FAT16 / FAT32, exFAT, ext2/3/4 inside them | ✅ parsed (metadata + allocation map) |
| NTFS, F2FS, unknown filesystems | ⚠ identified only; Deep Scan carves them as "no allocation map" |
| Unencrypted SD-card images | ✅ (that is the main real-world case) |
| Raw devices (`\\.\PhysicalDriveN`) | ❌ refused on purpose: image the card first with a write-blocking imager |
| E01 / VHDX / VMDK / QCOW2 containers | ❌ detected and refused (container bytes are not the disk) |
| Android phone over ADB | Logical only: current shared-storage files, trash, caches (§6) |
| Android phone over MTP | Not used (file-level protocol, nothing more than ADB offers) |

### 2.5 Why Android internal storage cannot be recovered over USB

See §6. In short: file-based encryption, TRIM + flash garbage collection, no block-device access without root,
root needs an unlocked bootloader, and unlocking wipes the data. ADB and MTP are file-level protocols.

### 2.6 How it is tested

See §7: a controlled synthetic image proves the seven required steps; negative cases prove that overwritten,
corrupted, absent and inaccessible content is never called recovered; an independent FAT implementation
(pyfatfs) cross-checks the engine on images RecoverX did not write.

---

## 3. Architecture

```
RecoverX Desktop UI (PySide6)                 ui/  SD Card page (Device analysis, Quick/Deep Scan), Results page
        │
Services                                       services/recovery_service.py (Quick/Deep/Device Analysis)
        │                                      services/export_service.py   (export, re-hash, manifest)
Storage Source Manager (read-only)             sources/  ByteSource, DiskImageSource, SliceSource, ExtentSource
        │
Filesystem Analyzer                            engines/filesystem/  partition_analyzer, fat, exfat, ext4, volumes
        │                                      engines/allocation.py  allocation map + region classes
        ├── Logical File Discovery Engine      engines/recovery/logical.py         (existing files only)
        ├── Filesystem Metadata Recovery       engines/recovery/metadata_engine.py (Quick Scan)
        └── Unallocated Space Recovery         engines/recovery/deep_engine.py     (Deep Scan)
                │
        File Carving Engine                    engines/carving/  carver + jpeg, png, pdf, zip, mp4, wav walkers
                │
        File Validation Engine                 validation/ + engines/recovery/content.py
                │
        Recovery Export Engine                 services/export_service.py
```

Android (`adb/`) sits beside this as logical discovery; it never feeds the raw engines.

### 3.1 Responsibilities and limits of each engine

| Engine | Does | Does not |
|---|---|---|
| **Storage source** | Positional reads only; no write method exists. `ExtentSource` reassembles a file from metadata extents | Open raw devices or containers |
| **Filesystem analyzer** | Parses boot sectors/superblocks, FAT, exFAT bitmap, ext block bitmaps, directories, inodes, extent trees; builds an allocation map (allocated / unallocated / metadata / unknown / unreadable) | Write anything; trust a value without range checks |
| **Logical discovery** | Lists files the filesystem still shows | Produce recovery candidates |
| **Metadata recovery** | Turns each deleted record into a candidate; checks every cluster against the allocation structure; reads, hashes, validates content; FAT repairs (cleared high word, skip clusters of current files) | Guess names (a name is kept only when proven); call reused space recovered |
| **Unallocated recovery** | Carves only free space (+ optionally unmapped space, clearly labelled); measures zero / 0xFF / high-entropy / data; attaches a name only when a deleted record points at the same offset with a matching size | Read allocated clusters; put split files other than JPEG photos together |
| **Split photos** | Searches free clusters near a damaged JPEG for its missing pieces ([31-photo-rebuild.md](31-photo-rebuild.md)) | Guess between two equally good results; call the result proven |
| **File carving** | Finds headers, walks each format's structure to its real end, rejects bare signatures, skips files embedded in validated files | Trust a signature alone |
| **File validation** | JPEG/PNG full decode, strict JPEG check (libjpeg warnings), PNG CRCs, PDF xref, ZIP member CRCs, MP4 index + chunk offsets, WAV format + `wave` module, text decode | Prove a file is the original (only the hash of a known original can) |
| **Export** | New folder, original folders restored when a record names them, never overwrites, refuses the source's folder/drive, re-hashes against the scan-time hash, CSV manifest | Export candidates without content |

### 3.2 How each filesystem deletes – and what that leaves

| Filesystem | Register after deletion | Content address | What RecoverX does |
|---|---|---|---|
| FAT12/16/32 | Entry's first byte → `0xE5`; long-name entries kept (also `0xE5`); **chain set to free**; Windows also clears the FAT32 first-cluster **high word** | First cluster only; chain lost | Long name proven by brute-forcing the lost byte against the LFN checksum; contiguous clusters assumed and each checked against the FAT; if they hit clusters of current files, retry skipping them; cleared high word restored only when exactly one candidate cluster holds the expected header |
| exFAT | InUse bit cleared in every entry of the set; clusters freed in the **bitmap**; FAT often untouched | First cluster + length; **NoFatChain** files have an exact layout | Entry-set checksum recomputed with InUse restored (proves the record is intact); FAT chain used if still consistent, else contiguous assumption, clearly labelled |
| ext4 | Previous dirent's `rec_len` swallows the entry (name stays in slack); inode freed, `dtime` set, **size and extent tree cleared** | Usually **none** | Names from directory slack; inode times; "Metadata found" with the reason; content only through Deep Scan. Intact extent trees (orphans) are used when present |
| F2FS | Node/NAT/SIT updates; on Android always with encryption | – | Not parsed; Device Analysis says so |

### 3.3 Recovery candidate fields (brief §11)

| Field | Column (`findings`) | Notes |
|---|---|---|
| Recovery ID | `recovery_id` | `REC-<scan>-<n>` |
| Original filename, if known | `original_name`, `original_path` | Only when proven (LFN checksum, exFAT name entries with intact set checksum, ext slack name of a freed inode) |
| Generated filename | `filename` | Used for export when no original name |
| File type | `file_type`, `extension` | From the **content**, never only from the name; Office/ODF/MOV refined by structure |
| Estimated size | `file_size` | Metadata size, or carved length |
| Storage source | `storage_source` | Image name · partition (filesystem at offset) |
| Byte offset | `source_offset` (`-1` = none), `extents_json` | Extents for non-contiguous layouts |
| Recovery method | `recovery_method` | `fat_deleted_entry`, `exfat_deleted_entry`, `ext_deleted_inode`, `carved_unallocated`, `carved_unmapped` |
| Allocation status | `allocation_status` | `unallocated`, `partially_reused`, `reused`, `unknown`, `not_applicable` |
| Validation status | `validation_status`, `validation_detail` | Lists the checks that actually ran |
| Recovery confidence | `confidence` | high / medium / low / none (rules below) |
| Complete or partial | `completeness` | complete / partial / unknown / none |
| Preview availability | `preview_available` | Validated or partially valid JPEG/PNG with content |
| Failure reason | `failure_reason` | Why it is not (fully) recoverable |
| (customer status) | `recovery_status` | The six statuses: recoverable, partially recoverable, backup available, metadata found, unrecoverable, not supported |
| (evidence) | `content_hash`, `metadata_json` | SHA-256 of reconstructed content only; filesystem record details |

Rows from scans before v0.4.0 get `recovery_method = carved_unmapped`, `allocation_status = unknown` – which is
exactly what those scans did.

### 3.4 Confidence and status rules (`engines/recovery/model.py: assess`)

- **Recoverable** only when content was reconstructed **and validated**.
- **Complete** only when checksums inside the file cover its content and match (PNG, ZIP, Office). JPEG, MP4, PDF, WAV and
  text are "unknown", with the reason (since v0.6.0).
- **High** additionally requires either matching checksums, or a check that found no damage together with a *known layout*
  (exFAT NoFatChain, FAT chain, ext extents, one-cluster file); content in unallocated space.
- **Medium**: validated, but the layout was *assumed* contiguous (most FAT deletions, all carving), the content could not
  be checked, or the region had no allocation map (may be an existing file).
- **Split photos** put together: medium with a recorded size and a finished comparison, else low; completeness unknown.
- **Low**: partially valid, incomplete, corrupted, partly reused, not validatable.
- **None**: no content – metadata only, reused (overwritten) or blank (wiped/TRIMmed).

### 3.5 Recovery modes

| Mode | Implementation | Reads |
|---|---|---|
| QUICK SCAN | `RecoveryService.quick_scan` → `MetadataRecoveryEngine` | Deleted records of FAT/exFAT/ext + validation of their content |
| DEEP SCAN | `RecoveryService.deep_scan` → `DeepScanEngine` → `SignatureCarver(regions=…)` | Unallocated (and optionally unmapped) bytes |
| BACKUP RECOVERY | Android page → *Recently deleted* (`adb/deleted_items.py`) | Copies Android or an app still keeps as files. Owner-provided backup archives: not built |
| PERSONAL DATA | Android page → *Contacts & messages* (`adb/personal_data_export.py`) | Live contacts, SMS and call-log rows via read-only `content query`; written as `.vcf` / `.csv`. Not deleted data |
| DEVICE ANALYSIS | `RecoveryService.device_analysis` → `analyze_image`; `analyze_android` for phones | Layout, filesystems, allocation totals, encryption flags, capabilities with reasons |

Quick Scan and Deep Scan share no traversal code: one reads records, the other reads free bytes.

Both can be paused. A Deep Scan saves its position every 2 seconds and can be continued after a cancel or crash
([09-recovery-engine.md](09-recovery-engine.md#session-states)). Before every scan the image is compared with its
fingerprint from registration.

---

## 4. Non-negotiable rules – how the code enforces them

| Rule | Enforcement |
|---|---|
| Never write to the source | `ByteSource` has no write method; images opened `rb`; tests hash the image before and after |
| Never recover to the scanned source | Export refuses the image's folder and, by default, its drive; new folder, exclusive file creation |
| No fake results | Candidates come only from records/bytes actually read; bare signatures rejected; reused/blank content not exported |
| No existing file labelled deleted | Quick Scan emits only deleted records; Deep Scan skips allocated clusters; unmapped regions labelled "may be an existing file" |
| No 100 % promise | Qualitative confidence with stated reasons, no percentages |
| No Android security bypass | No root, no bootloader actions, `Android/data` blocked, encryption reported not broken |
| Logical ≠ raw | Separate engines, separate methods in every result |
| Authorized sources only | Every service call checks the case authorization |

---

## 5. Data flow of one Quick Scan candidate (FAT32, Windows deletion)

1. `open_layout` finds MBR partition 1 → `FatVolume` (boot sector, active FAT).
2. Directory walk meets `E5 4F 4C 49 44 …` (deleted SFN) preceded by LFN entries "Holiday 2026.jpg".
3. The lost first byte is the unique value that makes the SFN checksum equal the LFN checksum → name proven.
4. First cluster = low word (high word was cleared); size 113,351 → 222 clusters assumed contiguous; FAT says all
   are free → `allocation_status = unallocated`.
5. `ExtentSource` reads 113,351 bytes; SHA-256; header says JPEG; marker walk ends at EOI; Pillow decodes it →
   `validated` → **Recoverable / medium** (layout assumed).
6. Export writes `Holiday 2026.jpg` to a new folder, re-hashes, writes the manifest. With *Keep original folders* the
   path is `<status>/<folder of the deleted record>/Holiday 2026.jpg`.

**Where the original folder comes from** (`original_folder` in `services/export_service.py`): the `folder` of the deleted
record (Quick Scan) or of the deleted record that starts at the same place as the carved content (Deep Scan). It is used
even if the file name itself is not proven; the file then keeps its generated name. No record, or an ext inode without a
directory entry, means "not known", never "top level".

---

## 6. Android internal storage – the honest limits

| Barrier | Effect |
|---|---|
| File-based encryption (Android 10+, per-file keys, hardware-backed) | Deleted blocks are ciphertext; keys of deleted files are discarded |
| TRIM / discard + flash garbage collection | Freed blocks are erased by the controller in the background |
| Restricted block-device access, SELinux | ADB's `shell` user cannot read `/dev/block/*` |
| Locked bootloader | Root needs an unlocked bootloader; **unlocking wipes user data** – never a recovery step |
| Scoped storage | App-private data is not readable over ADB |
| ADB / MTP | File-level protocols: only files that exist now |

What remains possible on a phone: current files, Android's 30-day trash, app recycle bins, caches (all logical), a
**removable SD card** (image it → Quick/Deep Scan), owner-made backups.

**Device analysis on the phone itself (v0.5.0, `adb/capabilities.py`).** Instead of only stating these limits,
RecoverX asks the phone with one fixed, read-only command: `id`, `getenforce`, a lookup (not execution) of `su`, the
`/data` line of `/proc/mounts`, and a one-block `dd` **read** of `/dev/block/by-name/userdata` into `/dev/null`,
plus `getprop` for encryption and bootloader state. On a normal phone the answer is
`dd: /dev/block/by-name/userdata: Permission denied`: that is the root of the matter – the raw bytes Quick/Deep
Scan need are not reachable, and with FBE they would be ciphertext for deleted files anyway. The report quotes the
phone's own answer.

**Deleted photo search (v0.5.0, `adb/deep_scan.py`).** The logical search compares every image with the gallery.
Evidence of deletion: a trash/recycle-bin copy, or a thumbnail named after a media id that no longer exists in
MediaStore (Android 10+) / a thumbnail-database record for such an id (Android 9-). "Not in the gallery" alone is
not treated as deleted. The scanner writes to a temporary folder (`utils/workspace.py`); only
`AndroidService.save_photo_search` copies chosen finds to the user's folder, checks their SHA-256 and records them.

---

## 7. Proof of concept and test results

### 7.1 Mandatory proof of concept (`tests/test_poc_deleted_recovery.py`)

Through the real services (case → registration with SHA-256 → Quick Scan → Deep Scan → export):

| Step | Check | Result |
|---|---|---|
| 1 | Test photo listed by the parsed filesystem, bytes equal the original | ✅ |
| 2 | Deleted the way Windows does (0xE5, high word cleared, chain freed) | ✅ |
| 3 | Normal enumeration lists only the other file | ✅ |
| 4 | Original bytes still present in the image | ✅ |
| 5 | Quick Scan: 1 candidate, original name, `fat_deleted_entry`, `unallocated`, `recoverable`; Deep Scan: exactly that photo (the existing file is **not** reported) | ✅ |
| 6 | Both exported to a separate folder, original name used | ✅ |
| 7 | SHA-256 of every exported file = original; image unchanged | ✅ |

Negative cases – none is reported as recovered:

| Case | Quick Scan | Deep Scan |
|---|---|---|
| Overwritten (clusters reused by a new file) | Unrecoverable, `reused`, export refused | nothing |
| Corrupted (3 clusters of random bytes mid-file) | Partially recoverable / corrupted / low | same |
| Absent (content zeroed: wiped/TRIMmed) | Unrecoverable, "zero-filled" | nothing |
| Record and content both gone | nothing | nothing |
| Inaccessible: image truncated inside the file | Partially recoverable; Device Analysis reports unreadable space | not recoverable |
| Encrypted-looking (random bytes) | not recoverable | nothing; high-entropy bytes reported |

**Independent cross-check:** pyfatfs 1.1.0 (third-party FAT implementation) formats a FAT32 image, writes two
files and deletes one. pyfatfs removes the directory entry completely, so Quick Scan correctly finds nothing and
Deep Scan recovers the photo bit-exact from the free clusters computed from pyfatfs' FAT; the existing file is not
reported.

### 7.2 Run it yourself

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt   # once (pyfatfs for the cross-check)
.\.venv\Scripts\python.exe -m pytest tests\test_poc_deleted_recovery.py -v
.\.venv\Scripts\python.exe -m tools.poc_deleted_recovery D:\PoC_output   # step-by-step demo with real files
```

The demo writes the images, the original photo and the recovered photos into a new folder, so every step can be
checked by hand (open the images in a hex editor, the photos in a viewer).

### 7.3 Other coverage (161 tests in total)

`tests/test_filesystems.py` (Windows/Linux FAT deletion, unproven short names, FAT32 high-word repair,
overwritten/partial/fragmented files, deleted folders, FAT16, exFAT contiguous/fragmented/cleared-FAT/damaged
entry set, ext4 cleared vs. surviving extents, slack names, encryption feature, allocation maps, truncated images,
Deep Scan scope and statistics), `tests/test_media_carvers.py` (ZIP/DOCX/MP4/MOV/WAV boundaries and validators,
damaged CRCs, missing moov, bad chunk offsets, bare signatures, HEIC exclusion, embedded files, region limits).

### 7.4 Measured performance

512 MiB FAT32 image (4 KiB clusters, 200 photos, 100 deleted, 64 MiB of random data in free space), Python 3.12 on
the development PC: Quick Scan 0.12 s → 100 of 100 recoverable; Deep Scan 2.1 s over 505 MiB of free space
(≈240 MiB/s) → 100 of 100 recoverable, nothing allocated reported. These are v0.4.0 figures; current ones:
[22-performance-benchmarks.md](22-performance-benchmarks.md).

### 7.5 Not yet verified

- Images made by **real** Windows/Linux/Android formatters and deletions (FAT32/exFAT on a real SD card, ext4 from
  Linux). exFAT and ext4 are verified only against RecoverX's own spec-based builder; FAT also against pyfatfs.
- Multi-GB / 64 GB+ images (memory use of large FATs and bitmaps is O(clusters)).
- GPT disks with 4 KiB logical sectors (512-byte sectors assumed).

---

## 8. Status and next steps

**v0.4.0 (2026-12-22): engine complete and proven on controlled images. v0.5.0: in the desktop app** (SD Card and
Results pages; Android Deleted photo search and Device analysis).

Next, in order:

1. ~~Reports: the new result columns~~ (done in v0.6.0).
2. Verify on a real SD card imaged by the owner (FAT32 and exFAT deletions made by Windows and by a phone), and run
   Device analysis / Deleted photo search on the owner's phone.
3. NTFS and F2FS metadata (F2FS only meaningful for unencrypted volumes), owner-provided backup parsing.
4. ~~Fragment reassembly for JPEG~~ (baseline photos done, unreleased); faster search and progressive photos are open.
