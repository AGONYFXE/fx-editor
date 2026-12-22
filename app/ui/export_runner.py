"""Runs one export at a time and shows how it goes."""
import os

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QMessageBox, QWidget

from app.common.paths import log_file
from app.export.encoders import Encoders
from app.export.job import ExportJob
from app.export.render import RenderJob, RenderRequest
from app.ui.export_strip import ExportStrip


class ExportRunner(QObject):
    running_changed = Signal(bool)

    def __init__(self, window: QWidget):
        super().__init__(window)
        self._window = window
        self.strip = ExportStrip()
        self.encoders = Encoders(self)
        self.encoders.start_check()
        self.job: ExportJob | None = None
        self.strip.cancel_clicked.connect(self.cancel)

    def start(self, request) -> None:
        layered = isinstance(request, RenderRequest)
        encoders = ["copy"] if request.fast else self.encoders.choices(request.format.codec)
        job = self.job = (RenderJob if layered else ExportJob)(request, encoders, self)
        job.encoder_changed.connect(self.strip.set_encoder)
        job.progress.connect(self._on_progress)
        job.finished.connect(lambda path: self._ended(f"Saved {path}", saved=True))
        job.cancelled.connect(lambda: self._ended("Export cancelled. The unfinished file was deleted."))
        job.failed.connect(self._on_failed)
        job.flow_fell_back.connect(self._on_fell_back)
        method = ""
        if request.flow:
            simple = "blended frames" if request.remap or layered else "FFmpeg (slow)"
            method = "Optical Flow: AI" if request.uses_rife else f"Optical Flow: {simple}"
        self.strip.start(request.output, method)
        self.running_changed.emit(True)
        job.start()

    def _on_fell_back(self):
        blended = isinstance(self.job, RenderJob) or self.job.request.remap
        self.strip.set_method("The AI engine failed, blending frames instead" if blended
                              else "The AI engine failed, using FFmpeg's slower Optical Flow")

    def _on_progress(self, done: float, seconds_left: float):
        if self.strip.cancel_button.isEnabled():
            self.strip.set_progress(done, seconds_left)

    def cancel(self):
        if self.job:
            self.strip.set_cancelling()
            self.job.cancel()

    def _ended(self, text: str, saved: bool = False):
        self.job.deleteLater()
        self.job = None
        self.strip.show_result(text, saved)
        self.running_changed.emit(False)

    def _on_failed(self, message: str):
        self._ended(f"Export failed. {message}")
        QMessageBox.warning(self._window, "Export", f"{message}\n\nDetails were saved to:\n{log_file()}")

    def may_close(self) -> bool:
        """Asks before stopping an export."""
        if not self.job:
            return True
        answer = QMessageBox.question(
            self._window, "Export", f"{os.path.basename(self.job.request.output)} is still being exported. Stop and "
            "close?\n\nThe unfinished file will be deleted.")
        if answer != QMessageBox.Yes:
            return False
        if self.job:  # it may have finished while the question was open
            self.job.cancel()
            self.job.wait(8)
        return True
