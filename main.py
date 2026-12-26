"""RecoverX entry point.

    python main.py              start the desktop application
    python main.py --self-test  build every screen headlessly and exit (CI / smoke check)
"""

from __future__ import annotations

import argparse
import logging
import os
import sys


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="RecoverX")
    parser.add_argument("--self-test", action="store_true", help="construct the UI offscreen and exit")
    args = parser.parse_args(argv)
    if args.self_test:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        fonts = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
        if os.path.isdir(fonts):
            os.environ.setdefault("QT_QPA_FONTDIR", fonts)  # offscreen Qt has no fonts of its own

    from PySide6.QtGui import QColor, QPalette
    from PySide6.QtWidgets import QApplication

    from recoverx import __version__
    from recoverx.core.config import AppConfig
    from recoverx.core.logging_setup import configure_logging
    from recoverx.ui.context import AppContext
    from recoverx.ui.main_window import MainWindow
    from recoverx.ui.theme import ACCENT, STYLESHEET

    config = AppConfig.load()
    config.ensure_dirs()
    configure_logging(config.log_dir)
    log = logging.getLogger("recoverx")
    log.info("starting", extra={"fields": {"version": __version__, "data_dir": str(config.data_dir)}})

    app = QApplication(sys.argv[:1])
    app.setApplicationName("RecoverX")
    palette = app.palette()
    palette.setColor(QPalette.ColorRole.Link, QColor(ACCENT))  # the default blue is hard to read on dark
    app.setPalette(palette)
    app.setStyleSheet(STYLESHEET)
    window = MainWindow(AppContext(config))
    if args.self_test:
        for row in range(window.nav.count()):
            window.nav.setCurrentRow(row)
            app.processEvents()
        print(f"RecoverX {__version__} self-test OK: {window.nav.count()} screens constructed")
        return 0
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
