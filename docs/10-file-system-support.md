# 10 – Filesystem and file format support

## Filesystems

| Filesystem | Deleted records | Free-space map | Checked against |
|---|---|---|---|
| FAT12/16/32 | ✅ | ✅ | Own builder and `pyfatfs` |
| exFAT | ✅ | ✅ | Own builder only |
| ext2/3/4 | ✅ names and times; content rarely | ✅ | Own builder only |
| NTFS | ❌ planned, Phase 3 | ❌ | Identified only |
| F2FS | ❌ | ❌ | Identified only; on phones it is normally encrypted |

A supported filesystem does not mean a device is recoverable:

- **Encryption** (phone storage, BitLocker): free space holds ciphertext.
- **TRIM:** SSDs and phone storage erase freed blocks. SD cards and USB sticks often do not.
- **Access:** RecoverX reads image files. It refuses raw drives, so the user creates the image first.

Known gaps: 512-byte sectors only; logical partitions inside an extended partition are not listed.

## File formats

| Format | Found by carving | Checked | Preview |
|---|---|---|---|
| JPEG | ✅ | Full decode plus strict check; never called complete, because JPEG has no checksum | ✅ |
| PNG | ✅ | All chunk checksums and full decode | ✅ |
| PDF | ✅ | Structure and cross-reference only | ❌ |
| ZIP, DOCX, XLSX, PPTX | ✅ | All member checksums, read as a stream | ❌ |
| MP4, MOV, 3GP, M4A | ✅ | Index and chunk positions, not frames | ❌ |
| WAV | ✅ | Header, chunks, length | ❌ |
| TXT, CSV, JSON, XML | Through deleted records only | Decodes as text | ❌ |
| GIF, WEBP, BMP, TIFF, HEIC | ❌ | ❌ | ❌ |
| AVI, MKV, WEBM | ❌ | ❌ | ❌ |
| MP3, AAC, FLAC, OGG | ❌ | ❌ | ❌ |
| RAR, 7Z, TAR, GZIP | ❌ | ❌ | ❌ |

New formats enter a registry with: identifier, extensions, signature, walker, validator, preview, limitations. A format
is not listed as supported before it has a walker, a validator, and tests for truncated and damaged files.
