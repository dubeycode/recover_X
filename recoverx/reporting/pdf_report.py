"""PDF rendering with Qt (QTextDocument → QPdfWriter).

Uses PySide6, which is already a dependency, so no PDF library is added.
Requires a running Q(Gui)Application; painting into a QPdfWriter from a
worker thread is supported by Qt.
"""

from __future__ import annotations

from pathlib import Path

from recoverx.core.errors import RecoverXError


def render_pdf(html: str, path: Path, title: str) -> None:
    try:
        from PySide6.QtCore import QMarginsF
        from PySide6.QtGui import QGuiApplication, QPageLayout, QPageSize, QPdfWriter, QTextDocument
    except ImportError as exc:  # pragma: no cover - PySide6 is a hard dependency
        raise RecoverXError(f"PDF rendering unavailable: {exc}") from exc
    if QGuiApplication.instance() is None:
        raise RecoverXError("PDF rendering requires the RecoverX application to be running.")
    if path.exists():
        raise FileExistsError(path)  # never overwrite
    writer = QPdfWriter(str(path))
    writer.setTitle(title)
    writer.setCreator("RecoverX")
    writer.setResolution(300)
    writer.setPageLayout(QPageLayout(QPageSize(QPageSize.PageSizeId.A4), QPageLayout.Orientation.Landscape,
                                     QMarginsF(12, 12, 12, 12), QPageLayout.Unit.Millimeter))
    doc = QTextDocument()
    doc.setHtml(html)
    doc.print_(writer)
    if not path.exists() or path.stat().st_size == 0:
        raise RecoverXError("PDF writer produced no output.")
