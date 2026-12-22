"""Shared test setup.

QTest.qWait keeps Python's global lock while it waits, so the
background threads can't do anything until it returns. The app's own event loop releases the lock,
so wait with one of those instead to match how the app really behaves.
"""
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtTest import QTest


def _wait(ms: int) -> None:
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


QTest.qWait = _wait
