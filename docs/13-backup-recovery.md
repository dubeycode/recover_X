# 13 – Backup Center

**State: not implemented.** The app shows a page that says so. Phase 6.

| Candidate | Opinion after the audit |
|---|---|
| Folders and ZIP files (Google Takeout, copied DCIM) | First: open formats, validators exist |
| `adb backup` files (`.ab`) | Documented, but recent Android versions exclude most app data. Encrypted files need the user's password |
| WhatsApp chat export (ZIP or TXT) | Possible: a documented export |
| WhatsApp `crypt` databases | Only the official restore path is explained; no decryption |
| Vendor backups (Samsung, Xiaomi, …) | Needs research and samples; no promise |

Common steps: identify → check integrity → list contents → choose files → restore to a new folder → report. Archive
extraction uses limits on file count, total size and compression ratio, and rejects paths outside the target folder.
Passwords are used in memory only and never stored.
