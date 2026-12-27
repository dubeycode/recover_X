# RecoverX User Guide (v0.5.0)

> **New after v0.6.1.** Simpler screens: a **Home** page with four choices, a menu of four entries (the rest is under
> **More**), one question instead of the case form, and technical details only when you ask for them.
>
> **New in v0.6.0.** Damaged photos are noticed much more often, scans can be paused and continued, and reports show the
> recovery status and original names. *Complete* now appears only when it can be proven.
>
> **New in v0.5.0.** SD Card Recovery reads the card's own filesystem (FAT, exFAT, ext4): **Quick Scan** finds
> deleted files with their original names, **Deep Scan** searches **only the free space**, so files that still exist
> are never reported as "recovered", and **Device analysis** says what the image allows. On the Android page, the
> **Deleted photo search** compares everything with the phone's gallery (photos you still have are hidden), and
> **Device analysis** asks the phone itself how deep recovery can go. How the engine works and how it was proven:
> [RECOVERY_ENGINE.md](RECOVERY_ENGINE.md).

RecoverX is a Windows desktop program for:

- **Recovering deleted photos and PDFs** from an SD card, microSD card or USB drive (using a disk image of it).
- **Copying files from an Android phone** (photos, documents, downloads) that are still on the phone.
- **Recovering recently deleted phone files** that the phone still keeps in its trash ("Recently deleted",
  about 30 days) or in an app's recycle bin, with their original names.
- **Backing up contacts, text messages and the call log** from a phone to a `.vcf` and `.csv` files, read-only.
- **Writing a report** of what was examined, found, checked and exported.

It works only on devices and cards you own or are allowed to examine. Everything runs on your computer. Nothing is uploaded.

---

## Contents

1. [What RecoverX can and cannot do](#1-what-recoverx-can-and-cannot-do)
2. [Install](#2-install)
3. [Start the program](#3-start-the-program)
4. [The screens](#4-the-screens)
5. [Workflow A – recover files from an SD card or USB drive](#5-workflow-a--recover-files-from-an-sd-card-or-usb-drive)
6. [Workflow B – copy files from an Android phone](#6-workflow-b--copy-files-from-an-android-phone)
7. [Workflow C – create a report](#7-workflow-c--create-a-report)
8. [Understanding results](#8-understanding-results)
9. [Where files are stored](#9-where-files-are-stored)
10. [Settings](#10-settings)
11. [Troubleshooting](#11-troubleshooting)
12. [For developers: tests and project layout](#12-for-developers-tests-and-project-layout)

---

## 1. What RecoverX can and cannot do

| RecoverX **can** | RecoverX **cannot** |
|---|---|
| Recover **recently deleted** phone files that are still in Android's trash ("Recently deleted", about 30 days) or an app's recycle bin (WhatsApp, MIUI, Samsung, Huawei galleries…), with original names | Recover files **permanently** deleted from a phone's **internal** storage: trash emptied, older than about 30 days, or deleted without a trash (Android encryption prevents this, for every tool) |
| Find deleted **JPEG, PNG and PDF** files in a disk image of an SD card / USB drive | Recover deleted files from app-private storage (`Android/data`, `/data/data`) |
| Check each found file and label it (validated, corrupted, incomplete…) | Unlock a phone, bypass a PIN/password, or break encryption |
| Copy chosen folders (DCIM, Pictures, Documents, Download…) from a phone with USB debugging allowed | Recover files that were overwritten, TRIMmed or securely erased |
| Hash every source and exported file (SHA-256) | Rebuild split (fragmented) files other than photos, or a photo of which a piece was overwritten |
| Produce HTML, PDF and CSV reports | Read NTFS or F2FS file names (planned) |
| Keep a permanent history of every action | Recover GIF, WebP, BMP files (planned) |
| Engine v0.4.0 (screens next): original **file names and folders** of deleted files on FAT/exFAT/ext4 cards; videos (MP4/MOV), audio (WAV), Word/Excel/PowerPoint/ZIP | |
|  | Read a card directly; you must make an image file first |
|  | Analyze phone backups (planned) |

RecoverX never shows a "recovery percentage". It tells you what it found and how each file was checked.

---

## 2. Install

You need **Windows 10 or 11 (64-bit)**. Administrator rights are not needed.

**Portable version (recommended):** download it from [Releases](https://github.com/dubeycode/recover_X/releases), right-click `RecoverX-<version>-portable.zip`, choose *Extract All*, and double-click
`RecoverX.cmd` in the extracted folder. Python and all libraries are inside, so skip 2.1, 2.2 and section 3. If the
window does not appear, run `Check RecoverX.cmd`. The steps below are for running from source.

### 2.1 Python 3.12

If Python is not installed, open **PowerShell** and run:

```powershell
winget install --id Python.Python.3.12 --scope user
```

### 2.2 RecoverX and its libraries

```powershell
git clone https://github.com/dubeycode/recover_X.git
cd recover_X
& "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe" -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

This installs **PySide6** (the window/interface) and **Pillow** (checks images). It only needs to be done once.

### 2.3 Android Platform-Tools (only for phones)

Needed only for Workflow B. Open **Phone** and click **Set up phone connection**. After you accept Google's
terms, RecoverX downloads `adb` (8 MB, once) from Google and checks it. Without internet on that computer, download the
ZIP elsewhere (RecoverX shows the address) and click **Use a downloaded ZIP…**.

If you already have `adb`, nothing is downloaded. RecoverX looks for it in this order:

1. The path set in **Settings → adb.exe path**
2. `D:\recover_X\tools\adb.exe`
3. Your `PATH`
4. `%LOCALAPPDATA%\Android\Sdk\platform-tools\adb.exe` (Android Studio's default; found on this computer)
5. `%LOCALAPPDATA%\RecoverX\platform-tools\` (set up by RecoverX)

---

## 3. Start the program

```powershell
cd D:\recover_X
.\.venv\Scripts\python.exe main.py
```

Quick check that everything is installed correctly (opens no window):

```powershell
.\.venv\Scripts\python.exe main.py --self-test
```

Expected output: `RecoverX 0.3.0 self-test OK: 10 screens constructed`

---

## 4. The screens

The menu on the left has four entries. **More** at the bottom opens the others.

| Screen | Use it to |
|---|---|
| **Home** | Choose what you want to get back: recently deleted files, deleted photos, files from a phone, or a memory card / USB drive. **See what is possible** helps with a broken screen, water damage, a factory reset and so on. **Continue last session** opens your last work after a restart. |
| **Phone** | One line says whether a phone is connected and what to do next. Tabs: **Copy files**, **Recently deleted**, **Deleted photos**, **Contacts & messages** and **Phone check** (what the phone allows). RecoverX looks for a phone once by itself when you open the page. |
| **Memory card / USB** | Choose the image of the card, then **Quick scan** or **Deep scan**. **Show advanced options** has the hash, partitions, feasibility reasons, file types and **Check image**. |
| **Found files** | Files found by a card scan: tick, look at the picture, save. **Show technical details** adds recovery ID, method, allocation, confidence and SHA-256. |

Under **More**:

| Screen | Use it to |
|---|---|
| **What happened?** | Click what happened. It shows an honest outlook, what RecoverX can do, what no tool can do, what to do right now, and buttons that open the right screen. The outlook is general guidance, not a measurement of your device. |
| **Cases** | For repair shops: record a customer job in full, change the active case, close finished cases. |
| **History** | All scans ever run (double-click one to open its results) and the history log of the active case. |
| **Reports** | Create HTML / PDF / CSV reports for the active case and see earlier reports. |
| **Overview** | Totals, recent activity and system status (Python, ADB found?, data folder). |
| **Settings** | Operator name, adb path, same-drive export; the size limits are behind **Show size limits**. |
| **About** | Version, what is implemented, known limitations. |

**Rule:** every scan, export or phone action needs a recorded permission. The first time, RecoverX asks **Whose phone or
card is this?** Choose *It is mine*, or *It belongs to someone else, and they gave me permission* and enter the owner's
name. RecoverX creates the case from this answer. It asks once per session. Backup analysis is not built yet.

---

## 5. Workflow A – recover files from an SD card or USB drive

### Step 1 – Protect the card and make an image

1. **Stop using the card immediately.** Every new photo or file can overwrite deleted data.
2. Make a **raw disk image** (`.img`, `.dd`, `.raw` or `.bin`) of the whole card with a dedicated imaging tool
   (for example FTK Imager → *Create Disk Image* → *Raw (dd)*, or `dd` on Linux).
3. Save the image on your computer, **not** on the card.
4. Keep the original card safe.

> RecoverX refuses direct device paths like `\\.\PhysicalDrive1` on purpose: working from an image protects the original card.
> E01, VHDX, VMDK, QCOW2, ZIP and 7z files are recognised and flagged. Convert them to a raw image first.

### Step 2 – Permission

For your own card, or a card you have permission for, there is nothing to prepare: RecoverX asks one question when you
choose the image.

Repair shops can record the full job first under **More → Cases**:

| Field | Example |
|---|---|
| Customer reference * | `Ticket 1042 – R. Sharma` |
| Device / media | `SanDisk 32 GB microSD` |
| Authorized by * | name of the owner |
| Authorized scope * | `Recover photos from the SD card only` |
| Operator notes | anything useful |

Tick the confirmation box → **Create case and make active**. A case number like `RX-20261207-0001` is created.
Never enter PINs or passwords. RecoverX does not need them.

### Step 3 – Add the image

**Memory card / USB** → **Choose image file…** → select the image file. (**How do I make an image?** explains step 1.)
RecoverX then (in the background):

- opens it **read-only**,
- calculates its **SHA-256** hash (progress is shown; large images take time),
- finds the partition table (MBR / GPT / none) and file system (FAT32, exFAT, NTFS, ext, F2FS),
- samples the data and shows the **chances**; the full **feasibility** label and its reasons are under
  **Show advanced options**:

| Label | Meaning |
|---|---|
| Favorable conditions | File system found and data looks normal (not blank, not encrypted) |
| Possible with limitations | Recovery may work; read the reasons |
| Low feasibility | Card looks wiped/blank or encrypted |
| Not technically accessible | File is a container (e.g. E01), not a raw image |
| Insufficient evidence | Image is empty |

You can add several images to one case. Choose one in the drop-down list.

### Step 4 – Analyze and scan

1. **Check image** (optional, under **Show advanced options**): lists the partitions and filesystems, how much space is allocated, free,
   metadata or without an allocation map, and which methods work on this image and why.
2. **Quick scan** (start here): reads the card's filesystem for **deleted** files – original name and folder (when the filesystem
   proves it), dates, size – checks whether their space was reused, and validates the content. Existing files are
   counted but never listed. Fast (seconds).
3. **Deep scan**: searches for JPEG, PNG, PDF, ZIP / Office, MP4 / MOV and WAV files (choose types under
   **Show advanced options**). It
   reads only the **free space** byte by byte and finds files even when the filesystem has forgotten them. Tick
   **Also search space without an allocation map** only for cards RecoverX cannot read (e.g. NTFS) – results there
   may be files that still exist and are labelled so.
4. Watch the progress bar and the list **Found so far**.
   **Pause** stops reading until you click **Resume**. **Cancel** stops safely; results found so far are kept.
5. **Continue last scan** appears after a Deep Scan was cancelled, or was interrupted because RecoverX or the computer stopped.
   It goes on where the scan ended and keeps the earlier results. It needs the unchanged image, the same settings and
   the same RecoverX version.

**Photos stored in pieces:** when a deleted JPEG photo looks damaged, both scans search the free space nearby for its
missing pieces and put them together. This can take up to 20 seconds per photo and 15 minutes per scan; you can cancel at
any time. The result is marked *put together from … pieces*. **Look at such a photo before you rely on it.** If a new file
has overwritten a piece, that part is gone and the photo stays damaged.

Use both: Quick Scan gives names, Deep Scan finds what Quick Scan cannot (e.g. on ext4, or when the entry was wiped).

### Step 5 – Review results

Click **Show found files →** (or open **Found files**).

- First box: which scan to show. Second box: filter by recovery status (only when the scan has more than one).
- Click a file to see its name, size, status and problem. **Show technical details** adds everything: recovery ID, original name/path or generated name, storage source, byte offset,
  method, allocation, layout, validation, status, confidence, complete/partial, failure reason, times and SHA-256.
- **Complete: unknown** is normal for photos, videos and PDFs. These formats contain no checksum, so nobody can prove that
  every byte is right. Look at important files yourself. PNG, ZIP and Office files can be proven complete.
- **Show picture** shows a small picture (JPEG/PNG only). Previews appear only when you click, to protect privacy.

### Step 6 – Export

1. Tick files, or use **Tick all good files** (recoverable, has content, not a duplicate), **Tick all** or **Clear**.
   Results without content (metadata only, overwritten) cannot be exported; the export message says why.
   Files are saved under their **original name** when the filesystem proved it, otherwise under the recovery ID.
   **Keep original folders** (on by default) puts each file back into the folder it was in on the card, for example
   `recoverable\DCIM\100CANON`. Files whose folder the card no longer shows are saved in `_Original folder not known`;
   RecoverX does not guess. This is common after a Deep scan. Switch it off to get all files of one status in one folder.
   A `_` in a folder name can stand for a lost character: FAT cards lose the first letter of deleted short names.
2. Click **Save ticked files…** and choose a folder **on a different drive** than the image.
3. RecoverX creates a new folder, writes each file, re-hashes it and compares it with the hash from the scan.
   If the image changed since the scan, that file is refused.
4. A message shows how many files were exported and where.

Export rules:

- The destination must be on another drive (you can allow the same drive in **Settings**).
- Exporting into the image's own folder is always refused.
- Existing files are never overwritten.

---

## 6. Workflow B – copy files from an Android phone

> This copies files that **currently exist** in the phone's shared storage, and recovers **recently deleted** files that the phone still keeps in a trash (step 4). Files deleted **permanently** from internal storage cannot be recovered by any tool. If they matter, check the phone's SD card (Workflow A), the owner's Google Photos trash / cloud backups, or other owner backups.

### Step 1 – Prepare the phone

1. On the phone: *Settings → About phone* → tap **Build number** 7 times to enable Developer options.
2. *Settings → Developer options* → turn on **USB debugging**.
3. Connect the phone with a USB cable. Unlock it.
4. When the phone asks **"Allow USB debugging?"**, tick **Always allow from this computer** and tap **Allow**.

**No USB debugging, or a broken screen?** Click **Need help?** on the Phone page. In short:

- Files still on the phone can be copied in Windows File Explorer with the phone's **File transfer** mode, without
  RecoverX. The deleted-file searches need USB debugging.
- Broken screen: look for a backup at photos.google.com first, and do not restart a phone that still runs. A computer
  that was allowed before still works. If only touch is dead, a USB mouse on an OTG adapter helps. If USB debugging was
  never allowed and the screen is dead, the screen must be replaced; no program can switch debugging on from outside.

### Step 2 – Detect and read the phone

1. Open **Phone**. RecoverX looks for a phone once; click **Find my phone** to look again.
2. The line at the top says what to do:

| State | What to do |
|---|---|
| Authorized | Ready |
| Unauthorized | Accept the USB-debugging prompt on the phone, then **Find my phone** |
| Offline | Reconnect the cable, then **Find my phone** |
| No permissions | USB driver problem; install the phone maker's USB driver |
| Recovery / Sideload / Bootloader | Restart the phone normally |

3. Several phones connected? Choose one in the list that appears.
4. Optional: **Phone check** tab → **Phone details**: maker, model, Android version, security patch, serial and storage use.
   This is recorded in the case.

### Step 3 – Copy current files

1. Open the **Copy files** tab. **Show folders**: the folders in `/sdcard` are listed (DCIM, Pictures, Documents, Download, …).
2. Tick the folders you need. The `Android` folder is greyed out because it contains app-private areas
   (`Android/data`, `Android/obb`). Tick **`/sdcard/Android/media`** instead: it holds WhatsApp, Telegram and other
   app photos, videos and documents.
3. Files are saved on this PC in `Documents\RecoverX` (shown at the bottom). To use another folder, click **Change…** first.
4. **Copy ticked folders**. Progress appears at the bottom; **Show messages** lists every message. **Cancel** stops the copy; files already copied stay.
5. Every copied file is hashed and listed in `manifest.csv`.

### Step 4 – Recover recently deleted files

When a file is deleted on Android 11 or newer through the gallery, Google Photos or Files by Google, the phone keeps
it hidden in the same folder for about 30 days ("Recently deleted"). Some apps keep their own recycle bin
(WhatsApp `.trash`, MIUI Gallery, Samsung Gallery, Huawei Gallery). RecoverX finds these and copies them with their
original names. The phone is only read; nothing on it is changed.

1. Open the **Recently deleted** tab → **Find deleted files**.
2. The list shows each item's original name, size, **the date Android will erase it** (orange = 3 days or less left),
   and the folder it was deleted from. Point at a name to see who kept it (Android trash or an app recycle bin).
3. All items are ticked. Untick what you don't need, or use **Tick all** / **Clear**.
4. **Recover ticked files** (saved in `Documents\RecoverX` unless you chose another folder).
5. The files are copied with their original names, hashed and listed in `manifest.csv`
   (phone path, original name, SHA-256, date Android would erase it).

If nothing is found, the phone holds no deleted files any more: they were deleted permanently, the trash was emptied,
or the 30 days passed. Advise the owner to check the Google Photos trash (photos.google.com → Trash, kept 60 days),
cloud backups or the SD card.

> **Act quickly.** Android erases trashed files automatically when their date passes. Recover them first, before
> copying large folders.

### Step 5 – Deleted photos

Android, gallery apps and chat apps keep files a deleted photo can leave behind: the trash, recycle bins, small
preview copies (thumbnails) and hidden image caches. The search reads them **and compares every image with the
phone's gallery**, so photos the owner still has are not presented as deleted.

1. Open the **Deleted photos** tab → **Search phone**. This only shows what is there: **nothing is saved on this PC yet**.
2. RecoverX reads the gallery list, searches shared storage, copies the candidates read-only and sorts them:
   - **Deleted (with evidence)** – shown by default: trash / recycle-bin copies (full files), and previews whose
     photo is **no longer in the gallery** (Android 10+ names each thumbnail after its photo's id, so this is exact).
   - **Not in gallery (no proof of deletion)** – e.g. WhatsApp statuses never saved; may never have been on the phone.
   - **Still in gallery** – copies of photos that still exist.
   The buttons **Deleted · Not in gallery · In gallery · All** above the pictures switch between these groups and
   show how many each holds; **Deleted** is selected first.
   The list on the left sorts the group by type: **Photos · Videos · Audio · Documents (PDF) · Contacts**, one type at a
   time, with counts. *Contacts* are contact files (`.vcf`) that were found; the contacts saved on the phone are in the
   **Contacts & messages** tab. **All types** shows everything in the group.
3. Click a picture to see its evidence, size, phone path and gallery check under the grid; double-click to open it,
   The newest message is shown at the bottom; **Show messages** lists them all.
4. Choose the group and type you want (or **All types**) and click **Save these … file(s)**. Only the files shown are
   saved, in one folder per type (`Photos`, `Videos`, `Documents`…), in `Documents\RecoverX`
   unless you chose another folder with **Change…**. `manifest.csv` lists every saved file with its evidence, phone path,
   gallery check and SHA-256. **Open saved folder** shows them.

To show the pictures, RecoverX needs temporary copies (`%LOCALAPPDATA%\RecoverX\temp`). It deletes them when you search
again, connect another phone or close RecoverX; after a crash, at the next start. **Files you did not save are then gone
from this PC**; search the phone again to see them.

Be honest with the owner: previews are **small** (usually 100–500 pixels); the full-size photo cannot be rebuilt
from them. App-private storage cannot be read over USB.

### Step 5a – Contacts, messages and the call log

Contacts, text messages (SMS) and the call log are **not files** in shared storage, so *Copy files* cannot reach
them. They live in Android's *content providers* — small databases apps share through a permission-checked interface.
Android ships a read-only shell command, `content query`, that reads a provider and prints its rows; RecoverX uses only
that. **Nothing is written, deleted or changed on the phone,** and a locked screen is never bypassed: the phone must be
unlocked with USB debugging accepted, exactly as for the other tabs.

1. Open the **Contacts & messages** tab. Tick what you want — **Contacts**, **Text messages**, **Call log** (all ticked
   by default) — and click **Back up ticked items**.
2. RecoverX saves them in `Documents\RecoverX` (or the folder you chose with **Change…**):
   - **contacts.vcf** – one vCard 3.0 per person, with every phone number and e-mail. Import it into any phone, or into
     Google Contacts (contacts.google.com → Import).
   - **messages.csv** – date, direction (Received / Sent), the other number, and the message text.
   - **call_log.csv** – date, type (Incoming / Outgoing / Missed…), number, contact name and duration.
   `manifest.csv` lists each file with how many items it holds and its SHA-256. **Open saved folder** shows them.
3. Some phones and vendor versions do **not** let a computer read messages or the call log over USB (they refuse the
   `shell` user). When that happens RecoverX says so for that one item in red and still backs up the rest; contacts are
   almost always readable.

Honest limits: this reads what the phone **currently holds** — it does not recover *deleted* contacts or messages
(those sit in app-private databases that USB cannot read without root). Very long message bodies that contain the exact
text the phone uses to separate columns are the one case the parser may not split cleanly.

### Step 5b – Phone check (how deep can recovery go on this phone?)

**Phone check** tab → **Check phone**. RecoverX asks the phone, read-only: who ADB runs as, SELinux mode,
whether a `su` (root) binary exists, the filesystem of `/data`, the encryption type, the bootloader state, and it
**tries to read one block of the raw data partition** (into `/dev/null`; nothing is written). On a normal phone the
answer is *Permission denied* – the proof that no tool can run a raw Quick/Deep Scan of this phone over USB. With
file-based encryption, even a raw image would hold only ciphertext for deleted files.

### Step 6 – Finish

When you are done, turn **USB debugging** off on the phone (*Developer options*).

---

## 7. Workflow C – create a report

1. Make sure the correct **case is active**.
2. **Reports** → tick **HTML**, **PDF** and/or **CSV**.
3. Optional: **Choose folder…** (default is `%LOCALAPPDATA%\RecoverX\reports`).
4. **Generate report**. Then **Open last report folder**.

The report contains:

1. Case and authorization (who authorized, scope, dates)
2. Summary counts by status
3. **Observed facts** (hashes, scan results, exports) and, separately, **Interpretation & assumptions**
4. Sources examined (path, size, SHA-256, partitions, file systems, feasibility with reasons)
5. Scans (engine version, settings, status, bytes scanned, rejected hits)
6. Findings (first 500 in HTML/PDF; the CSV has all of them)
7. Exports with hashes
8. Technical limitations
9. The full history log of the case

Closed cases can still be reported.

---

## 8. Understanding results

### Validation status

| Status | Meaning | What to do |
|---|---|---|
| **Validated** | All checks passed (image fully decoded; PDF cross-reference found) | Usually usable. Still not proof it is the original. |
| **Partially valid** | Readable but with defects (e.g. damaged extra chunk, PDF needs repair) | Export; open in a viewer/repair tool. |
| **Corrupted** | End found, but structure or decoding failed | Probably damaged or mixed with other data. |
| **Incomplete** | No end found: cut off, fragmented or overwritten | Often only partly usable. If the detail says the length stops at the size limit, the extra bytes are unrelated data. |
| **Not validated** | Check skipped (e.g. too large to decode safely) | Export and check manually. |

**Duplicate of** shows that the file is byte-for-byte identical to an earlier one in the same scan.

### Checks used per type

| Type | How the end is found | How it is checked |
|---|---|---|
| JPEG | Follows the JPEG marker structure to End-of-Image (does not stop at embedded thumbnails) | Full decode, plus a strict check that notices most damage. Data of another photo inside can go unnoticed. |
| PNG | Follows every chunk to IEND, verifying each chunk's CRC-32 | CRC of every chunk + full decode |
| PDF | `%%EOF`, including incremental updates and "Fast Web View" (linearized) files | `startxref` must point at a real cross-reference section. Page contents are **not** checked. |
| ZIP, DOCX/XLSX/PPTX, ODT, EPUB (engine v0.4.0) | Walks every member header and the central directory to the end record | Every member is decompressed and its CRC-32 compared |
| MP4 / MOV / 3GP (engine v0.4.0) | Follows the top-level boxes; needs `moov` (index) and `mdat` (media) | The index is parsed; every chunk offset must point inside the media data. Frames are **not** decoded. |
| WAV (engine v0.4.0) | Length from the RIFF header, chunks must add up | Format must be sane; PCM files are opened with Python's `wave` module |
| Text (engine v0.4.0, only for deleted files with a name like `.txt`) | Size from the filesystem | Must decode as text without NUL bytes – proves readability, not originality |

### What a hash (SHA-256) proves

A matching hash shows the bytes are **identical** to the bytes hashed earlier. It does **not** prove a file is complete, authentic or the original.

### Names of recovered files

Carved files have generated names: `rx_s<scan>_<offset>.<ext>`, e.g. `rx_s3_00000004A000.jpg` = scan 3, found at offset 0x4A000 in the image.

With the v0.4.0 engine, a deleted file keeps its **original name** only when the card's filesystem still proves it
(e.g. the long-name checksum on FAT); otherwise it gets a recovery ID name such as `REC-12-00003.jpg`. A name that is
only partly known (FAT deletes the first letter of short names) is shown in the details but never used as the file
name.

### Recovery status, confidence and allocation (engine v0.4.0)

| Field | Values and meaning |
|---|---|
| Recovery status | **Recoverable** (content rebuilt and checked) · **Partially recoverable** (damaged, cut off or partly overwritten) · **Metadata found** (the filesystem remembers the file, but not where its content is – common on ext4) · **Unrecoverable** (space reused or wiped) · **Not supported** (content rebuilt, but RecoverX cannot check this type) · **Backup available** (phone trash/recycle bin) |
| Confidence | **High** – checked, and the exact layout is known (or every byte is covered by the format's own checksums) · **Medium** – checked, but the file's pieces were assumed to be in order · **Low** – damaged or unchecked · **None** – no content |
| Allocation | **Unallocated** – free space, nothing has overwritten it · **Partly reused** / **Reused** – other files now use that space · **Unknown** – the card's filesystem could not be read, so this might be a file that still exists |

---

## 9. Where files are stored

### RecoverX's own data – `%LOCALAPPDATA%\RecoverX\`

(Usually `C:\Users\<you>\AppData\Local\RecoverX\`. Open it from **Settings → Open data folder**.)

| Item | Path |
|---|---|
| Database (cases, scans, findings, exports, reports, history log) | `recoverx.db` |
| Settings | `config.json` |
| Program logs (JSON lines, rotated at 5 MB, 5 files kept) | `logs\recoverx.log.jsonl` |
| Reports (default) | `reports\` |

Recovered file **contents** are never stored here. Only offsets, sizes, hashes and statuses are stored.
To use a different data folder, set the environment variable `RECOVERX_DATA_DIR` before starting.

### Exported recovered files (Workflow A)

```
<destination>\RecoverX_<case>_<date_time>\
    recoverable\
        DCIM\100CANON\              Family Picnic.jpg ...
        _Original folder not known\  REC-1-00007.jpg ...
    partially_recoverable\
        DCIM\100CANON\              ...
    manifest.csv    one line per file: saved path, original name, original folder, type, size, status, SHA-256 ...
```

With files from two partitions there is one more folder per partition, for example
`recoverable\1 - card.img · partition 1 (FAT32 at 0x100000)\DCIM`. Without **Keep original folders** the files are
directly in the status folders. Results of scans before version 0.4 use the check result (`validated`, `corrupted` …) as
the top folder.

### Exported phone files (Workflow B)

```
<destination>\RecoverX_<case>_adb_<date_time>\
    DCIM\ ...           (same structure as on the phone)
    Documents\ ...
    manifest.csv        device_folder, file, size, sha256
```

### Recovered recently deleted phone files (Workflow B, step 4)

```
<destination>\RecoverX_<case>_deleted_<date_time>\
    android_trash\     Download\Receipt.pdf, DCIM\Camera\IMG_….jpg   (original names, original folders)
    app_recycle_bin\   Android\media\com.whatsapp\WhatsApp\.trash\…
    manifest.csv        source, original_name, phone_path, file, size, sha256, android_erases_after_utc, modified_utc
```

If two deleted files had the same name in the same folder, the second gets `_1` added. Nothing is overwritten.

### Reports (Workflow C)

```
<destination>\RecoverX_Report_<case>_<date_time>\
    <case>_report.html
    <case>_report.pdf
    findings.csv
    exports.csv
    audit_trail.csv
```

Each run creates a **new** folder. Nothing is overwritten.

---

## 10. Settings

| Setting | Default | Meaning |
|---|---|---|
| Operator name | your Windows user name | Recorded in the history log and reports |
| adb.exe path | empty (auto-detect) | Set this if ADB is not found |
| Scan chunk size | 8 MiB | Data read per step; larger is slightly faster and uses more memory |
| Max JPEG / PNG candidate size | 64 MiB | A file without an end stops at this size |
| Max PDF candidate size | 256 MiB | Same for PDFs |
| Max ZIP / Office candidate size | 512 MiB | Same for ZIP and Office files |
| Max MP4 / MOV candidate size | 2048 MiB | Same for videos. A video without an index stops at 64 MiB |
| Max WAV candidate size | 1024 MiB | Same for WAV files |
| PDF incremental-update look-ahead | 4 MiB | How far after `%%EOF` to look for appended updates |
| Max bytes decoded for validation/preview | 64 MiB | Bigger images are checked at reduced size where possible, otherwise marked *Not validated* |
| Allow exporting to the same drive | off | Turn on only if you have one drive. Export into the image's folder stays blocked. |

Click **Save settings**. Changes apply to new operations and are recorded in the history log.

---

## 11. Troubleshooting

| Problem | Solution |
|---|---|
| `python` not recognised | Use the full path: `.\.venv\Scripts\python.exe main.py` |
| `ModuleNotFoundError: PySide6` | Run the install command in section 2.2 |
| "One step is missing" | Phone → **Set up phone connection** |
| Phone not listed | Check the cable (use a data cable), unlock the phone, enable USB debugging, try another USB port, click **Find my phone**. If Windows shows the phone only as a file-transfer device, USB debugging is still off. If it is on and the phone still does not appear, install the phone maker's USB driver (Samsung USB Driver, Google USB Driver for Pixel). |
| No "Allow USB debugging?" prompt | Pull down the phone's notifications → tap the USB notification → choose **File transfer**, then reconnect |
| A photo deleted in the phone's **Gallery** app is not in **Recently deleted** | Many gallery apps (Infinix, Tecno, itel, some Xiaomi and Samsung versions) keep their own recycle bin in private app storage that USB cannot read without root. On the phone: *Gallery → Recently deleted → Restore*, then copy it from the **Copy files** tab. Photos deleted with Google Photos or Files by Google go to Android's trash and are found |
| **Found files** is empty | After a restart, click **Continue last session** on **Home**. The screen lists files found by a **Memory card / USB** scan only. Files copied or recovered from a phone are complete files and go straight to the folder you chose; the screen shows a link to each of those folders |
| **Recently deleted** finds nothing | The phone holds no deleted files any more (deleted permanently, trash emptied, or older than about 30 days). Check the owner's Google Photos trash, cloud backups or SD card |
| Phone shows *Unauthorized* | Accept the prompt on the phone. If none appears: *Developer options → Revoke USB debugging authorizations*, reconnect. |
| RecoverX asks whose phone or card it is | Answer once per session. To go on with earlier work, cancel and click **Continue last session** on **Home** first |
| "Case not authorized" | The case is closed or has no recorded authorization. Create a new case. |
| "Destination is on the same drive" | Choose a folder on another drive, or allow it in **Settings** |
| "Destination is inside the source image's folder" | Choose a different folder |
| "The image size (or content) differs from the registered source" | The image file changed. Add it again as a new source. |
| "Direct device access is not supported" | Make an image of the card first (section 5, step 1) |
| Feasibility says *Not technically accessible* | The file is a container (E01, VHDX…). Convert to raw `.img`. |
| Many *Incomplete* / *Corrupted* results | Normal on heavily used, fragmented or partly overwritten cards |
| Scan is slow | Large images take time. Cancel is safe and keeps results. Use **Pause** or continue later. Speed is not yet measured on real multi-GB images. |
| "The path of the destination folder is … characters too long" | Windows limits path lengths. Choose a short folder such as `E:\R` |
| A scan is shown as interrupted | RecoverX stopped during it. Click **Continue last session** on **Home**, then **Continue last scan** on the card page |
| Something failed unexpectedly | Look in `%LOCALAPPDATA%\RecoverX\logs\recoverx.log.jsonl` |

---

## 12. For developers: tests and project layout

### Run tests

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt   # once: test tools
.\.venv\Scripts\python.exe -m pytest              # all tests
.\.venv\Scripts\python.exe -m tools.poc_deleted_recovery D:\PoC_output   # proof of concept with files you can open
.\.venv\Scripts\python.exe -m pytest -v tests\test_carver.py
```

All tests use generated (synthetic) data. They cover carving, validation, partition detection, feasibility, ADB parsing (simulated phone), case → scan → export, reports, history-log protection and a headless UI check.

### Project layout

```
main.py                 start the app (--self-test for a headless check)
recoverx/
  core/                 settings, errors, logging
  sources/              read-only disk-image access
  engines/allocation.py allocated / free / metadata map of an image
  engines/carving/      JPEG / PNG / PDF / ZIP-Office / MP4-MOV / WAV carving
  engines/filesystem/   partitions; FAT, exFAT, ext4 parsers (live and deleted records)
  engines/recovery/     Quick Scan, Deep Scan, existing-file listing, validation of rebuilt files, Device Analysis
  validation/           validators, statuses, duplicate detection
  analysis/             feasibility labels
  adb/                  Android device detection and folder export
  database/             SQLite schema and access
  services/             case, scan, export, android, report logic (used by the UI)
  security/             authorization checks
  native/               loader for the optional C++ module and program
  reporting/            report model, HTML, PDF, CSV
  ui/                   windows and screens
tests/                  automated tests (incl. test_poc_deleted_recovery.py, the proof of concept)
tools/                  developer tools: synthetic disk images, proof-of-concept runner
native/cpp/             source of the optional C++ module and program
docs/                   ARCHITECTURE.md (design, roadmap, status), RECOVERY_ENGINE.md (recovery engine, audit,
                        proof), USER_GUIDE.md (this file)
```

Design decisions, roadmap and known limitations: [ARCHITECTURE.md](ARCHITECTURE.md). To take part:
[CONTRIBUTING.md](../CONTRIBUTING.md).

### Verified vs. not yet verified

| Verified by tests | Not yet verified on real hardware |
|---|---|
| All workflows on synthetic images and a simulated ADB that behaves like the real phone below | Full click-through of every Android step on several phone brands |
| On a real phone (Infinix HOT 11 2022, Android 11): detection, authorization, the deleted-item search command, folder copy layout | Recycle-bin folder names of other brands (taken from public documentation, not yet seen on a device) |
| PDF report text rendering | Real multi-GB SD-card images (speed, memory) |
| Recovery engine on synthetic FAT/exFAT/ext4 images with driver-faithful deletions; FAT also on images made by pyfatfs | FAT32/exFAT cards formatted and deleted by real Windows / Android |
| Headless construction of every screen | Manual click-through of the UI |
