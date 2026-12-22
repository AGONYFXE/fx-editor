"""Progress of a running export, shown at the bottom of the main window."""
import os
import subprocess

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QProgressBar, QPushButton, QSizePolicy, QWidget

from app.export.encoders import describe


def format_left(seconds: float) -> str:
    if seconds < 0:
        return "Estimating time..."
    seconds = round(seconds)
    if seconds < 60:
        return f"About {seconds} s left"
    if seconds < 3600:
        return f"About {seconds // 60} min {seconds % 60} s left"
    return f"About {seconds // 3600} h {seconds // 60 % 60} min left"


class ExportStrip(QWidget):
    cancel_clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._output = ""
        self._encoder_text = "starting"
        self._method = ""
        self.text = QLabel()
        self.text.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)  # long names can't widen the window
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setFixedWidth(220)
        self.bar.setAlignment(Qt.AlignCenter)
        self.left = QLabel()
        self.left.setMinimumWidth(130)
        self.cancel_button = QPushButton("Cancel")
        self.folder_button = QPushButton("Show in Folder")
        self.close_button = QPushButton("Close")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(9, 4, 9, 6)
        layout.addWidget(self.text, 1)
        for widget in (self.bar, self.left, self.cancel_button, self.folder_button, self.close_button):
            widget.setFocusPolicy(Qt.NoFocus)
            layout.addWidget(widget)
        self.cancel_button.clicked.connect(self.cancel_clicked)
        self.folder_button.clicked.connect(self._show_in_folder)
        self.close_button.clicked.connect(self.hide)
        self.hide()

    def _set_running(self, running: bool):
        for widget in (self.bar, self.left, self.cancel_button):
            widget.setVisible(running)
        self.close_button.setVisible(not running)
        self.folder_button.setVisible(False)

    def start(self, output: str, method: str = ""):
        """`method` says how the optical flow is made, if it is on."""
        self._output = output
        self._method = method
        self.text.setText(f"Exporting {os.path.basename(output)}")
        self.text.setToolTip(output)
        self.cancel_button.setEnabled(True)
        self._set_running(True)
        self.set_progress(0, -1)
        self.show()

    def set_encoder(self, encoder: str, fell_back: bool):
        note = " - the graphics card encoder failed" if fell_back else ""
        self._encoder_text = describe(encoder) + note
        self._refresh_text()

    def set_method(self, method: str):
        self._method = method
        self._refresh_text()

    def _refresh_text(self):
        method = f" - {self._method}" if self._method else ""
        self.text.setText(f"Exporting {os.path.basename(self._output)}{method} - Encoder: {self._encoder_text}")

    def set_progress(self, done: float, seconds_left: float):
        self.bar.setValue(round(done * 1000))
        self.bar.setFormat(f"{int(done * 100)}%")
        self.left.setText(format_left(seconds_left))

    def set_cancelling(self):
        self.cancel_button.setEnabled(False)
        self.left.setText("Cancelling...")

    def show_result(self, text: str, saved: bool = False):
        self.text.setText(text)
        self._set_running(False)
        self.folder_button.setVisible(saved)

    def _show_in_folder(self):
        # Explorer needs this exact quoting, so the command is one string.
        subprocess.Popen(f'explorer /select,"{os.path.normpath(self._output)}"')
