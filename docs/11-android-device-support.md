# 11 – Android device support

## What works (0.5.0)

Device states, device information, export of chosen shared folders, trash and recycle bins, deleted-photo search and a
read-only analysis of what the phone allows. Code: `recoverx/adb/`. The tests use a simulated phone. Project notes from
2026-12-07 and 2026-12-22 record partial checks on one Infinix phone with Android 11.

## Limits that no USB tool can remove on a normal phone

- Deleted files in internal storage are encrypted per file, and freed blocks are erased. ADB cannot read raw storage.
- Private app data is not accessible. RecoverX also refuses `Android/data` and `Android/obb`.
- USB connection alone gives no access: the owner must allow USB debugging on the unlocked phone.

## Phase 5 work

- Battery state and free space in one capability report.
- Clear handling of disconnection during every operation, with `DEVICE_DISCONNECTED`.
- Copying current files through *File transfer* (MTP), for owners who cannot or do not want to allow USB debugging. It
  needs a real phone for development. Deleted files stay out of reach that way.
- Driver and "unauthorized" troubleshooting inside the app (a first help page exists since 0.6.1).
- Tests on real devices, recorded in [25-supported-device-matrix.md](25-supported-device-matrix.md).
