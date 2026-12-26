# 25 – Supported device matrix

Only combinations with recorded checks appear as tested. "Expected" means the code follows documented behaviour but no
test on such a device is recorded.

## Android

| Device | Android | Checked | Not checked |
|---|---|---|---|
| Infinix X675 (HOT 11 2022) | 11 | Device states, trash search, folder copy layout, thumbnail copy (project notes, 2026-12) | Complete photo search after the pipe fix, device analysis on the phone |
| Other phones, Android 11 or later | – | – | Expected: export, trash, photo search |
| Android 10 and older | – | – | Expected: export; no system trash |
| iPhone | – | Not supported | – |

## Storage

| Source | State |
|---|---|
| Raw image, FAT32 / exFAT / ext4 | Tested with generated images only |
| Real SD card or USB stick image | **Not tested yet** |
| NTFS image | Free and used space cannot be told apart; results may be existing files |
| Physical drive | Refused; create an image first |
| BitLocker, encrypted phone storage | Not recoverable without the owner's key; BitLocker is not named in the analysis yet |
