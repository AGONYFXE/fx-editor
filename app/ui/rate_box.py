"""The frame rate of the project, above the timeline."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QInputDialog

from app.project.document import Document

RATES = (24, 25, 30, 50, 60, 120)
MIN_RATE, MAX_RATE = 10, 240
CUSTOM = -1


def rate_text(rate: float) -> str:
    return f"{rate:.3f}".rstrip("0").rstrip(".") + " fps"


class RateBox(QComboBox):
    def __init__(self, document: Document, parent=None):
        super().__init__(parent)
        self._document = document
        self._rate = 0.0
        self.setToolTip("Frames per second of the whole project and its export")
        self.setAccessibleName("Frame rate of the project")
        self.setFocusPolicy(Qt.NoFocus)
        self.activated.connect(self._on_activated)
        document.changed.connect(self.refresh)
        self.refresh()

    def refresh(self):
        rate = self._document.project.rate
        if rate != self._rate:
            self._rate = rate
            self.clear()
            for value in sorted({*map(float, RATES), rate}):
                self.addItem(rate_text(value), value)
            self.addItem("Custom...", CUSTOM)
            self.setCurrentIndex(self.findData(rate))

    def set_rate(self, rate: float):
        project = self._document.project
        self._document.edit("Frame rate", project.change(rate=float(min(max(rate, MIN_RATE), MAX_RATE))))

    def _on_activated(self, index: int):
        rate = self.itemData(index)
        if rate == CUSTOM:
            rate, accepted = QInputDialog.getDouble(
                self, "Project", "Frames per second:", self._rate, MIN_RATE, MAX_RATE, 3)
            if not accepted:
                self.setCurrentIndex(self.findData(self._rate))
                return
        self.set_rate(rate)
