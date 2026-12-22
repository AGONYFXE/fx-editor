"""The thin line above the playhead: where the preview is ready."""
from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QPainter

from app.timeline.view import MARGIN
from app.ui.playhead import PlayheadSlider
from app.ui.theme import theme
from app.ui.timeline_widget import TimelineWidget

PARTLY = QColor(70, 130, 200)


class CacheBar(TimelineWidget):
    def __init__(self, slider: PlayheadSlider, parent=None):
        super().__init__(slider.view, parent)
        self._slider = slider  # the line matches its positions
        self.ranges: list[tuple[float, float]] = []  # Optical Flow and edges of the Roto Brush
        self.finished: list[tuple[float, float]] = []  # whole pictures
        self.setFixedHeight(5)
        self.setToolTip("Green: cached and ready to play smoothly. It fills up while you are not playing.\n"
                        "Blue: Optical Flow or the edges of the Roto Brush are ready here")

    def set_ranges(self, ranges: list[tuple[float, float]]):
        if ranges != self.ranges:
            self.ranges = ranges
            self.update()

    def set_finished(self, ranges: list[tuple[float, float]]):
        if ranges != self.finished:
            self.finished = ranges
            self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        left = self.view.left
        painter.setClipRect(QRectF(left, 0, self.width() - left - MARGIN, self.height()))
        for ranges, color in ((self.ranges, PARTLY), (self.finished, theme["cached"])):
            for start, end in ranges:
                left, right = self._slider.x_at(start), self._slider.x_at(end)
                painter.fillRect(QRectF(left, 1, max(1.0, right - left), self.height() - 2), color)
