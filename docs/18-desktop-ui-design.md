# 18 – Desktop UI design

**State: functional dark UI with 11 screens. Redesign in Phase 9.**

| Navigation of the directive | Today |
|---|---|
| Dashboard | ✅ |
| Data Recovery (entry point) | "How Was Data Lost?" |
| Android Recovery | "Android Devices" |
| Storage Recovery | "SD Card Recovery" and "Recovery Results" |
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
