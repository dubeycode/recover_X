"""About RecoverX, plus pages for modules that are planned but not implemented."""

from __future__ import annotations

from PySide6.QtWidgets import QLabel

from recoverx import ENGINE_VERSION, __version__
from recoverx.engines.recovery.photo_rebuild import program_status
from recoverx.native import media_status
from recoverx.ui.widgets import Banner, Card, Page

ABOUT_HTML = f"""
<h3 style='color:#e07b39'>RecoverX {__version__}</h3>
<p>Engine: {ENGINE_VERSION}. Local-first: customer data is never uploaded.</p>
<p>Licence: PolyForm Noncommercial 1.0.0. Free for noncommercial use; commercial use, for example in a repair shop,
needs a separate licence: github.com/dubeycode/recover_X.</p>
<p><b>Principle:</b> RecoverX sells trust, not impossible promises. It shows what source was examined, which method was
used, what was found, what could be validated, and what could not be recovered.</p>
<p><b>Implemented in this version</b></p>
<ul>
<li>Cases with recorded owner authorization and an append-only audit trail.</li>
<li>ADB device detection (authorized / unauthorized / offline) and export of selected shared-storage folders.</li>
<li>Recovery of recently deleted phone files still kept in Android's trash ("Recently deleted", about 30 days) or in
an app's recycle bin, with original names, read-only.</li>
<li>Raw disk-image registration: SHA-256, partition scheme, file-system identification, feasibility assessment.</li>
<li>Quick Scan: deleted files from the records of FAT12/16/32, exFAT and ext2/3/4, with names, folders and dates.</li>
<li>Deep Scan: JPEG, PNG, PDF, ZIP/Office, MP4/MOV and WAV files in free space, with validation and duplicate
detection. It can be paused, and continued after RecoverX was closed.</li>
<li>Export to a separate destination with hash verification and a CSV manifest.</li>
<li>Case reports in HTML, PDF and CSV, separating observed facts from interpretation.</li>
<li>Photos that were stored in several pieces are put together when all pieces are still there.</li>
</ul>
<p>Full instructions: <b>docs\\USER_GUIDE.md</b> in the RecoverX folder.</p>
<p><b>Known limitations</b></p>
<ul>
<li>Permanently deleted files in Android internal storage (trash emptied or expired) cannot be recovered through
standard ADB (file-based encryption, no raw access).</li>
<li>Only photos (JPEG) that were stored in pieces are put together, and only when every piece still exists and is
found in time. Look at such a photo before you rely on it. Other split files stay damaged.</li>
<li>TRIM, garbage collection, overwriting and encryption make data unrecoverable.</li>
<li>"Validated" means structure/decoding checks passed; it does not prove a file is the original or complete.</li>
<li>NTFS, F2FS, APFS and HFS+ records are not read; HEIC photos are not carved.</li>
<li>Videos, PDFs, WAV and text files have no complete check: their completeness is shown as "unknown".</li>
<li>Not independently validated; not a certified forensic tool.</li>
</ul>
<p>Native media check: {media_status()}. Photos are checked with libjpeg-turbo in either case. Search for split photos:
{program_status()}.</p>
"""


class AboutPage(Page):
    def __init__(self) -> None:
        super().__init__("About RecoverX")
        card = Card()
        lbl = QLabel(ABOUT_HTML)
        lbl.setWordWrap(True)
        card.layout_.addWidget(lbl)
        self.body.addWidget(card)
        self.body.addStretch(1)


class PlannedPage(Page):
    """Placeholder that states plainly that a module is not implemented."""

    def __init__(self, title: str, text: str) -> None:
        super().__init__(title)
        self.body.addWidget(Banner(f"<b>Not implemented yet.</b> {text}", info=True))
        self.body.addStretch(1)
