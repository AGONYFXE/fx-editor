"""The bar that shows which part of the timeline is visible. Drag it to scroll,
drag its ends to zoom, double-click to see everything."""
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QPainter

from app.timeline.view import MARGIN
from app.ui.theme import mix, theme
from app.ui.timeline_widget import TimelineWidget

END = 8  # width of the parts that zoom


class Navigator(TimelineWidget):
    def __init__(self, view, parent=None):
        super().__init__(view, parent)
        self._part = ""
        self._grab = 0.0
        self.setFixedHeight(14)
        self.setMouseTracking(True)
        self.setToolTip("The visible part of the timeline. Drag to scroll, drag an end to zoom, double-click to see all.")
        theme.changed.connect(self.update)

    def _usable(self) -> float:
        return max(1, self.width() - self.view.left - MARGIN)

    def edges(self) -> tuple[float, float]:
        last = self.view.last
        if last <= 0:
            return self.view.left, self.view.left + self._usable()
        left, right = (self.view.left + self._usable() * t / last for t in (self.view.start, self.view.end))
        if right - left < 3 * END:  # always something to grab
            middle = min(max((left + right) / 2, self.view.left + 1.5 * END), self.width() - MARGIN - 1.5 * END)
            left, right = middle - 1.5 * END, middle + 1.5 * END
        return left, right

    def _part_at(self, x: float) -> str:
        left, right = self.edges()
        if abs(x - left) <= END and x < left + END:
            return "start"
        if abs(x - right) <= END and x > right - END:
            return "end"
        return "middle" if left < x < right else ""

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self.view.last > 0:
            x = event.position().x()
            self._part = self._part_at(x)
            if not self._part:  # beside it: go there
                middle = (x - self.view.left) / self._usable() * self.view.last
                self.view.pan(middle - (self.view.start + self.view.end) / 2)
                self._part = "middle"
            self._grab = x

    def mouseMoveEvent(self, event):
        x = event.position().x()
        if not self._part:
            part = self._part_at(x)
            self.setCursor(Qt.SizeHorCursor if part in ("start", "end") else Qt.ArrowCursor)
            return
        moved = (x - self._grab) / self._usable() * self.view.last
        self._grab = x
        view = self.view
        if self._part == "middle":
            view.pan(moved)
        elif self._part == "start":
            view.set_range(min(max(view.start + moved, 0.0), view.end - 8 * view.frame), view.end)
        else:
            view.set_range(view.start, min(max(view.end + moved, view.start + 8 * view.frame), view.last))

    def mouseReleaseEvent(self, event):
        self._part = ""

    def mouseDoubleClickEvent(self, event):
        self.view.fit()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(theme["timeline"])
        painter.drawRoundedRect(QRectF(self.view.left, 3, self._usable(), 8), 4, 4)
        if self.view.last <= 0:
            return
        left, right = self.edges()
        painter.setBrush(mix(theme["button"], theme["text"], 0.18))
        painter.drawRoundedRect(QRectF(left, 3, right - left, 8), 4, 4)
        painter.setBrush(theme["accent"])
        painter.drawRoundedRect(QRectF(left, 3, END - 2, 8), 3, 3)
        painter.drawRoundedRect(QRectF(right - END + 2, 3, END - 2, 8), 3, 3)
