"""Logging to app.log, including crashes."""
import faulthandler
import logging
import sys
import threading
from logging.handlers import RotatingFileHandler

from app.common.paths import log_file

_crash_stream = None


def setup_logging() -> None:
    global _crash_stream
    path = log_file()
    handlers = []
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handlers.append(RotatingFileHandler(path, maxBytes=2_000_000, backupCount=3, encoding="utf-8"))
        # Separate file: hard crashes can't go through the normal logger.
        _crash_stream = open(path.with_name("crash.log"), "a", encoding="utf-8")
        faulthandler.enable(_crash_stream)
    except OSError:
        pass  # The app should still start if the log can't be written.
    if sys.stderr is not None:
        handlers.append(logging.StreamHandler())
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
        handlers=handlers or [logging.NullHandler()],
    )


def install_exception_hooks(on_error) -> None:
    """Log every unexpected error. on_error() is called and may be on any thread."""
    log = logging.getLogger("crash")

    def handle(exc_type, exc, tb):
        if issubclass(exc_type, KeyboardInterrupt):
            return
        log.error("Unexpected error", exc_info=(exc_type, exc, tb))
        on_error()

    sys.excepthook = handle
    threading.excepthook = lambda a: handle(a.exc_type, a.exc_value, a.exc_traceback)
