"""Starts the app. Run with: python -m app.main [project or media file]
The packaged app starts in scripts/internal/launch.py, which then calls main()."""
import ctypes
import logging
import sys

from PySide6.QtCore import QCoreApplication, QObject, Qt, QTimer, Signal
from PySide6.QtGui import QIcon, QSurfaceFormat
from PySide6.QtWidgets import QApplication, QMessageBox

from app.common.brand import NAME
from app.common.dependencies import missing_dependencies
from app.common.graphics import cards, prefer_fast_card
from app.common.log import install_exception_hooks, setup_logging
from app.common.paths import app_root, log_file
from app.settings.store import Settings
from app.ui.theme import theme

log = logging.getLogger("app")


class ErrorReporter(QObject):
    """Shows one error box at a time, whichever thread the error came from."""
    error = Signal()

    def __init__(self):
        super().__init__()
        self._showing = False
        self.error.connect(self._show, Qt.QueuedConnection)

    def _show(self):
        if self._showing:
            return
        self._showing = True
        QMessageBox.critical(
            QApplication.activeWindow(), NAME,
            "Something went wrong. You can try to carry on.\n\n"
            f"Details were saved to:\n{log_file()}")
        self._showing = False


def main() -> int:
    setup_logging()
    packaged = getattr(sys, "frozen", False)
    if not packaged:  # otherwise the taskbar shows Python's icon
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("FXEditor.Source")
    # Panels that pop out into their own window keep their pictures this way.
    QCoreApplication.setAttribute(Qt.AA_ShareOpenGLContexts)
    from app.ui.video_area import gl_format
    QSurfaceFormat.setDefaultFormat(gl_format())
    app = QApplication(sys.argv)
    app.setWindowIcon(QIcon(str(app_root() / "assets" / "icon.ico")))
    app.setApplicationName(NAME)
    settings = Settings()
    theme.set(settings.get("theme"), settings.get("colors"))
    theme.apply()

    reporter = ErrorReporter()
    install_exception_hooks(reporter.error.emit)
    log.info("Starting %s, Python %s", "the packaged app" if packaged else "from source", sys.version.split()[0])

    cards()  # for the log
    prefer_fast_card()

    problems = missing_dependencies()
    if problems:
        log.error("Missing: %s", problems)
        QMessageBox.warning(
            None, NAME,
            "Some files the app needs are missing:\n\n" + "\n\n".join(problems)
            + ("\n\nInstall the app again." if packaged else "\n\nREADME.md says where to get them."))

    from app.ui.main_window import MainWindow
    try:
        window = MainWindow(settings)
    except Exception:
        log.exception("Could not start")
        QMessageBox.critical(
            None, NAME,
            f"The app could not start.\n\nDetails were saved to:\n{log_file()}")
        return 1
    window.show()
    path = app.arguments()[1] if len(app.arguments()) > 1 else ""
    QTimer.singleShot(0, lambda: window.start(path))
    code = app.exec()
    log.info("Closed")
    return code


if __name__ == "__main__":
    sys.exit(main())
