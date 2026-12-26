# 12 – RecoverX Access Recovery

**State: design, Phase 7.** Guidance for owners who forgot their screen lock. See ADR-007.

## It never

guesses, extracts, removes or bypasses a PIN, pattern, password, encryption key or factory reset protection; unlocks a
bootloader; starts a reset; or asks for a Google or manufacturer password.

## Workflow

1. Select the device, or choose the brand and model by hand if it does not connect.
2. Record ownership or authorization (same consent record as a case).
3. Show the device state as far as it is visible. A locked phone without USB debugging shows almost nothing.
4. Classify: accessible / official options / account recovery / manufacturer support / reset with data loss /
   unsupported / unknown.
5. Explain what happens to the data **before** the procedure is shown.
6. List backups the owner can check, such as Google, the manufacturer's cloud, an SD card or a computer.
7. Link to the official procedure. The user performs it on the phone or on the official website.
8. Verify access again, offer restoration, write the report.

## Text that must appear

> A forgotten screen lock on a modern phone usually cannot be removed without erasing the phone. Data that was not
> backed up will be lost.

## Data

Procedures live in a versioned file with brand, Android range, official link, data-loss flag and the date last checked.
Entries without a checked official source are not shipped.
