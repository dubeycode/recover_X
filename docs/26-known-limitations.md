# 26 – Known limitations

## Technical limits that will remain

- Overwritten, erased (TRIM) or encrypted data without its key cannot be recovered by any software.
- Files deleted permanently from a modern phone's internal storage cannot be recovered over USB.
- A forgotten screen lock usually means a reset, and data without a backup is lost.
- A passed check does not prove that a file is the original.

## Limits of the current version

- **"Recoverable" does not mean undamaged.** Only PNG, ZIP and Office files have checksums that prove their content. In
  JPEG files, data of another photo can go unnoticed; video frames, audio data and PDF pages are not checked at all.
  **Open important files and check them by eye.**
- Of files stored in pieces, only baseline JPEG photos are put together, and only when every piece still exists near the
  header and is found within 20 seconds. Without the C++ program, large photos and cards with 4 KB clusters are often
  not finished in that time. The
  pieces are chosen by how well the picture continues; look at the photo before relying on it
  ([31-photo-rebuild.md](31-photo-rebuild.md)).
- Original folders are restored only when a deleted record names them. Lost letters in folder names are shown as `_`, so
  two deleted folders that differ only in the lost letter are saved as one. Empty folders and file dates are not restored.
- Only a Deep Scan can be continued after a cancel or crash, and only with the same version, settings and image.
- The check before a scan compares size, time and samples of an image. A change of a few bytes with the old time restored
  is not noticed.
- Very long names are shortened on export. The full name is in the manifest. Copying a whole phone folder can still fail
  when the phone's own folder names are too long; a short destination such as `E:\R` helps.
- No NTFS or F2FS records. Formats: [10-file-system-support.md](10-file-system-support.md).
- Media are decoded in the main process (ADR-004 open).
- The C++ module is tested on GitHub only and is not part of the portable package (see
  [06-cpp-architecture.md](06-cpp-architecture.md)).
- The portable package has been started on two PCs and on GitHub's Windows computers.
- Phones need USB debugging. Copying through the phone's *File transfer* mode is not built in.
- Not tested on images of real cards. Not a certified forensic tool.
