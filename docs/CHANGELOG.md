# Changelog

Versions before 0.6.0 are described in [ARCHITECTURE.md](ARCHITECTURE.md) section 6.

## Unreleased

### Added
- **Split photos are put together.** When a deleted JPEG photo was stored in several pieces, Quick Scan and Deep Scan search
  the free space nearby for them. Such photos are marked, never "complete" and never of high confidence; a photo with an
  overwritten piece stays damaged. The search is a C++ program (`rx_rebuild`) with a slower Python version for PCs where
  Windows refuses the program. Scans of cards with many damaged photos take longer (at most 15 minutes more).
  ([31-photo-rebuild.md](31-photo-rebuild.md))
- **Files go back into their original folders** when they are saved (*Found files* → *Keep original folders*, on by
  default). Only folders named by the card's own records are used; other files go to `_Original folder not known`.
  The recovery status stays the top folder, and equal folders of two partitions are kept apart. `manifest.csv` has a new
  last column, `original_folder`.
- **Back up contacts, text messages and the call log** (Phone → *Contacts & messages*). These are not files, so they are
  read over USB with Android's own read-only `content query` interface — nothing on the phone is changed and a screen
  lock is never bypassed. Contacts are saved as a `.vcf` (vCard 3.0) that any phone or Google Contacts can import;
  messages and calls as `.csv`. A phone that refuses messages or the call log to a USB client is reported for that item
  and the rest is still saved. Live data only: deleted contacts/messages are not recovered. Schema v5 adds the
  `adb_content` export kind. (`adb/personal_data_export.py`)
- **Deep Scan now recovers more than photos from caches.** Container files in shared storage (app caches, thumbnail
  databases, temp blobs) are carved for embedded **videos (MP4/MOV/3GP), audio (M4A/WAV) and PDF documents** as well as
  images. Non-image finds are kept as-is and labelled by type; only images are matched against the gallery. App-private
  storage (`Android/data`, `Android/obb`) is still never read.

### Fixed
- A found file with the same name as a folder at the destination was not saved on Windows ("Permission denied"). It now
  gets a number, like any other file whose name is taken.

### Changed
- **Deleted photos: results are sorted by type.** A list on the left shows Photos, Videos, Audio, Documents (PDF) and
  Contacts (`.vcf` files) with their counts, one type at a time; *All types* shows everything. Documents, audio and
  contact files are a list with name, type, size and source instead of tiles. Saved files go into one folder per type.
- **Deleted photos: nothing is saved until you click Save.** The search used to write every find to `Documents\RecoverX`
  at once. It now shows them from temporary copies, which RecoverX deletes, and saves only the group you choose.
  Folders saved by earlier versions are not touched. Cache files that held embedded pictures are no longer saved along.
- **Simpler screens.** A Home page with four choices; a menu with four entries, the rest under *More*; one question about
  permission instead of the case form; one line on the Phone page that says what to do next. Technical details, scan
  options and size limits are behind "Show …" switches. *Continue last session* opens the last work after a restart.
- RecoverX looks for a phone once by itself when the Phone page is opened.

## 0.6.1 – 2026-12-26 (test version)

### Added
- **C++ signature search** for Deep Scan (`native/cpp/src/signature_scan.cpp`, interface version 2): the same result as
  the Python search, used when the native module is built. Not measured yet; see `tools/benchmark_signature_search.py`.
- **Set up phone connection:** on a computer without `adb`, RecoverX downloads Google's official package after the user
  agreed, checks it and uses it. A ZIP downloaded by hand works too.
- Help on the Android page: how to allow USB debugging, what is possible without it, and what to do with a broken or
  black screen.

### Fixed
- Messages and dialogs were unreadable when Windows uses its light theme.
- "Black Screen" advised a restart first. After a restart the data stays encrypted until the PIN is entered, so the
  advice is now not to restart a phone that still runs.
- "SD Card Formatted" said that original names cannot be shown; Quick Scan has shown them since 0.5.0.

## 0.6.0 – 2026-12-26 (test version)

### Fixed
- Damaged photos, videos and PDFs were called complete (D-01).
- A damaged exFAT or ext4 record could stop a scan or use memory far beyond the volume (D-02).
- A changed image was scanned without a warning (D-03).
- After a crash, scans stayed "running" and lost their statistics (D-04, D-05).
- Long names lost their extension, and long paths broke exports and phone searches (D-06, D-07).
- Large intact photos and ZIP files were called partial (D-08).
- 10,000 results blocked the window for about 3 seconds (D-09).
- Many video headers without an end slowed Deep Scan down (D-10).
- Photos with an empty area in very detailed picture data could pass the strict JPEG check.
- Reports printed the position `0x-1` for results without one.

### Added
- Pause and resume; **Continue scan** for a Deep Scan after a cancel, crash or restart.
- Strict JPEG check, and the reason whenever completeness cannot be known.
- Reports: recovery status, confidence, completeness, method, original name and path, reason; ten more columns in
  `findings.csv`; the table header repeats on every PDF page.
- Settings: size limits for ZIP, MP4 and WAV.
- Error codes with advice; check for free space before an export.
- Optional C++ module for JPEG (tested in GitHub Actions, see [06-cpp-architecture.md](06-cpp-architecture.md)).
- Portable package that runs without Python or an installation (`tools/build_portable.py`).
- Repository files: licence (PolyForm Noncommercial 1.0.0), contribution, conduct and security documents, issue forms, CI workflow.
- `tools/benchmark_baseline.py`, `tools/measure_damage_detection.py`, `tools/build_native.py`.

### Changed
- Database schema 4. It is updated automatically; **0.5.0 cannot open the database afterwards.**
- Engine `recovery-0.5.0`: "complete" and "high confidence" need stronger evidence, so results can be rated lower than
  before.
- `requirements.txt` no longer installs test tools and needs Pillow 13.
