# 14 – Device Care: diagnostics

**State: partly present.** `adb/capabilities.py` reports encryption, bootloader, root, SELinux and raw-read access with
read-only commands. Phase 8 adds:

| Check | Source | Note |
|---|---|---|
| Battery level, temperature, health | `dumpsys battery` | Health is the phone's own value |
| Storage used and free | `df` | Exists for shared storage |
| Android version, security patch | `getprop` | Exists |
| Connection, driver, authorization | `adb devices`, Windows device list | Advice for each state |

The report shows measured values and "not reported by this phone". There is no invented health score.
