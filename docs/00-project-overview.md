# 00 – Project overview

**RecoverX 2.0 – Recover. Repair. Restore.** A Windows 10/11 desktop application for recovering files from storage and
Android devices that the user owns or is authorized to examine.

| | Today (0.6.0) | Target (2.0) |
|---|---|---|
| Sources | Raw images of SD cards and USB drives; Android shared storage through ADB | Plus backups and more filesystems |
| Recovery | Quick Scan, Deep Scan (can be paused and continued), Android trash and photo search | Plus stricter video and PDF checks, more formats |
| Devices | Export and analysis | Plus diagnostics and official access-recovery guidance |
| Business | Cases, consent, reports | Plus licensing, technician workflow, portals |

The source code is public for noncommercial use (PolyForm Noncommercial 1.0.0). Principles:

1. A result is shown only if bytes or records were read for it. No invented results or percentages.
2. Sources are read-only. Output goes to a separate location.
3. No bypass of locks, encryption or factory reset protection.
4. Customer data stays on the computer.

Start reading: [audit](01-existing-system-audit.md) → [progress](PROGRESS.md) → [decisions](DECISIONS.md) →
[architecture](03-system-architecture.md). For using the program: [USER_GUIDE.md](USER_GUIDE.md).
