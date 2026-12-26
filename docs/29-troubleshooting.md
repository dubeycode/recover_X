# 29 – Troubleshooting

General help: [USER_GUIDE.md, section 11](USER_GUIDE.md#11-troubleshooting).

| Symptom | Reason | What to do |
|---|---|---|
| "The path of the destination folder is … characters too long" | Windows limits paths to 259 characters | Choose a short folder, for example `E:\R` |
| "The image size (or content) differs from the registered source" | The file is no longer the one that was registered | Use the unchanged original, or add the image again as a new source |
| History shows a scan as interrupted | RecoverX or the PC ended during the scan | Deep Scan: select the image and click **Continue scan**. Quick Scan: run it again |
| No **Continue scan** button | Nothing to continue, or the version, settings or image changed | Start a new scan |
| Scan notes say "damaged record skipped" | The card's filesystem is partly damaged | Normal; also run a Deep Scan |
| Photo is "Recoverable" but completeness is "unknown" | JPEG has no checksum, so nobody can prove it | Look at the photo |
| `build_native`: "could not be started", or error 4551 | Windows Smart App Control refuses unsigned programs | Nothing to do: RecoverX works without the module. Do not switch the protection off for it |
| *About* says the native module is not in use | Same reason, or it was not built | The Qt check is used instead |
