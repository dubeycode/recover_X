# 18 – Desktop UI design

**State: dark UI, simplified on 2026-12-26 for people who are not technicians. Visual redesign in Phase 9.**

Rules of the simplified UI:

- The menu shows four entries: Home, Phone, Memory card / USB, Found files. Everything else is under **More**.
- One orange button per step: the next thing to do. Buttons that cannot be used yet are hidden or grey.
- Technical facts (hashes, offsets, methods, allocation, limits) stay available behind a "Show …" switch.
- Permission is one question (`ui/permission.py`), never answered in advance, and recorded as the case authorization.
- Limits are said in plain words on the page: small previews, encrypted storage, no proof of originality.

| Navigation of the directive | Today |
|---|---|
| Dashboard | "Home" (choices) and "Overview" (totals) |
| Data Recovery (entry point) | "Home" and "What happened?" |
| Android Recovery | "Phone" |
| Storage Recovery | "Memory card / USB" and "Found files" |
| Backup Center | Page that says "not implemented" |
| Access Recovery, Device Care, Technician Center, License | ❌ |
| Recovery History, Settings, Help | ✅ (About only for Help) |

Screens are added when their function works. No "coming soon" pages in the release.

Work for the redesign:

- Light theme; colours are fixed in `ui/theme.py` and in some page texts, so they move to theme tokens first.
- Results table with a model that loads rows as needed. The freeze itself (D-09) is fixed.
- A clear place for the integrity label (ADR-005). Pause and *Continue scan* exist since 0.6.0.
- Keyboard use, contrast and scaling at 100–200 %, checked on a real display.
- Progress: percentage only when the total is known, otherwise a busy indicator with counts. This is already the rule.
