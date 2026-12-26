# Third-party software

RecoverX itself is licensed under the PolyForm Noncommercial License 1.0.0 ([LICENSE](LICENSE)). That licence does not
cover the software below, which keeps its own licence:

| Software | Licence | Used for | Part of an installation |
|---|---|---|---|
| Python | PSF License | Runtime | Yes |
| Qt and PySide6 | LGPL-3.0 (also GPL or commercial) | Window, PDF reports, strict JPEG check | Yes |
| libjpeg-turbo | IJG and BSD-style licences | Inside Qt and Pillow | Yes |
| Pillow | MIT-CMU | Image decoding | Yes |
| Android platform tools (`adb`) | Apache-2.0 | Phone access; downloaded from Google when the user agrees | No |
| pytest, ruff, CMake, Ninja, pyfatfs | MIT, MIT, BSD-3-Clause, Apache-2.0, MIT | Development and tests | No |

A binary distribution must include the licence texts of the software it contains and must let users replace the Qt
libraries (LGPL). Some Qt add-ons, for example Qt Charts and Qt Data Visualization, are not available under the LGPL.
RecoverX does not use them, and a package must leave them out.
