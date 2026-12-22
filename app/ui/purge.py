"""Edit > Purge."""
import threading

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QMenu, QMessageBox

from app.cache.store import DiskCache, format_size


class PurgeMenu(QMenu):
    """Shows the cache size, and asks before anything is deleted."""
    confirmed = Signal(str)  # the video, or "" for everything

    def __init__(self, cache: DiskCache, parent=None):
        super().__init__("&Purge", parent)
        self._cache = cache
        self.video = ""
        self.busy = False
        self.size_action = self.addAction("")
        self.size_action.setEnabled(False)
        self.addSeparator()
        self.video_action = self.addAction("Purge cache for the &selected clip...", lambda: self._ask(self.video))
        self.all_action = self.addAction("Purge &all disk cache...", lambda: self._ask(""))
        self.aboutToShow.connect(self.refresh)

    def refresh(self):
        self.size_action.setText(self._cache.describe())
        self.video_action.setEnabled(bool(self.video) and not self.busy)
        self.all_action.setEnabled(not self.busy)

    def _ask(self, video: str):
        size = self._cache.usage(video or None)
        what = "the selected clip" if video else "all videos"
        if not size:
            QMessageBox.information(self.parent(), "Purge", f"There is nothing in the cache for {what}.")
            return
        question = QMessageBox(
            QMessageBox.Question, "Purge", f"Delete the cache for {what}?\n\nThis frees {format_size(size)}. "
            "Your videos and exports are not touched. Previews are made again when they are needed.",
            QMessageBox.Cancel, self.parent())
        purge = question.addButton("Purge", QMessageBox.AcceptRole)
        question.setDefaultButton(QMessageBox.Cancel)
        question.exec()
        if question.clickedButton() is purge:
            self.confirmed.emit(video)
        question.deleteLater()


class Purger(QObject):
    """Deletes in the background."""
    done = Signal(object, object)  # bytes freed, bytes still in use

    def start(self, cache: DiskCache, video: str) -> None:
        threading.Thread(target=self._run, args=(cache, video), name="purge", daemon=True).start()

    def _run(self, cache: DiskCache, video: str) -> None:
        result = cache.purge(video or None)
        try:
            self.done.emit(*result)
        except RuntimeError:
            pass  # the app was closed meanwhile
