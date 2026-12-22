"""The time ruler with the playhead."""
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QPainter, QPen, QPolygonF

from app.common.timefmt import format_time
from app.timeline.view import MARGIN, TimeView
from app.ui.theme import mix, theme
from app.ui.timeline_widget import TimelineWidget

LABEL_ROOM = 76  # pixels between two times
STEPS = (1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200)


def ruler_step(view: TimeView, width: float) -> float:
    """Seconds between two labels."""
    least = LABEL_ROOM / max(view.scale(width), 1e-9)
    frames = [n * view.frame for n in (1, 2, 5, 10, 15) if n * view.frame < 0.75]
    return next((step for step in (*frames, *STEPS) if step >= least), least)


def ruler_label(seconds: float, frame: float) -> str:
    """Like 1:05, or 1:05:12f between whole seconds."""
    whole = int(seconds + frame / 2)
    frames = round((seconds - whole) / frame)
    hours, rest = divmod(whole, 3600)
    text = f"{hours}:{rest // 60:02}:{rest % 60:02}" if hours else f"{rest // 60}:{rest % 60:02}"
    return f"{text}:{frames:02}f" if frames > 0 else text


class PlayheadSlider(TimelineWidget):
    scrub_started = Signal()
    scrub_moved = Signal(float)
    scrub_finished = Signal(float)

    def __init__(self, view: TimeView | None = None, parent=None):
        super().__init__(view or TimeView(), parent)
        self._own_view = view is None
        self._maximum = 0.0
        self._value = 0.0
        self.dragging = False
        self.setFixedHeight(30)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.ClickFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setEnabled(False)
        theme.changed.connect(self.update)

    @property
    def value(self) -> float:
        return self._value

    @property
    def maximum(self) -> float:
        return self._maximum

    def set_maximum(self, seconds: float, frame: float | None = None):
        self._maximum = max(0.0, seconds)
        self._value = min(self._value, self._maximum)
        if self._own_view:
            self.view.set_video(self._maximum, frame)
        self.update()

    def set_value(self, seconds: float):
        """Playback progress. Ignored while the user holds the handle."""
        if not self.dragging:
            self._value = min(max(seconds, 0.0), self._maximum)
            self.update()

    def cancel_drag(self):
        self.dragging = False

    def time_at(self, x: float) -> float:
        # Pulling it past an end scrolls on, a little at a time.
        x = min(max(x, self.view.left - 12), self.width() - MARGIN + 12)
        return min(max(self.view.time_at(x, self.width()), 0.0), self._maximum)

    def _drag_to(self, x: float) -> float:
        self._value = self.time_at(x)
        view = self.view
        if self._value < view.start:
            view.pan(self._value - view.start)
        elif self._value > view.end:
            view.pan(self._value - view.end)
        self.update()
        return self._value

    def mousePressEvent(self, event):
        if self.pan_press(event):
            return
        if event.button() == Qt.LeftButton and self._maximum > 0:
            self.dragging = True
            self.scrub_started.emit()
            self.scrub_moved.emit(self._drag_to(event.position().x()))

    def mouseMoveEvent(self, event):
        if self.pan_move(event):
            return
        x = event.position().x()
        if self.dragging:
            self.scrub_moved.emit(self._drag_to(x))

    def mouseReleaseEvent(self, event):
        if self.pan_release(event):
            self.setCursor(Qt.PointingHandCursor)
        elif event.button() == Qt.LeftButton and self.dragging:
            self.dragging = False
            self.scrub_finished.emit(self._drag_to(event.position().x()))

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        bottom = self.height()
        painter.fillRect(self.rect(), theme["timeline"])
        view = self.view
        if not self.isEnabled() or view.span <= 0:
            return
        font = painter.font()
        font.setPointSizeF(7.5)
        painter.setFont(font)
        if view.left > 100:  # beside the names of the layers
            painter.setPen(theme["accent"])
            large = painter.font()
            large.setPointSizeF(11)
            large.setBold(True)
            painter.setFont(large)
            painter.drawText(QRectF(10, 0, view.left - 20, bottom), Qt.AlignVCenter | Qt.AlignLeft,
                             format_time(self._value))
            painter.setFont(font)
        step = ruler_step(view, self.width())
        small = step / 5 if step / 5 >= view.frame * 0.99 else step
        tick, text = mix(theme["timeline"], theme["text"], 0.3), theme.dim
        for number in range(int(view.start / small), int(view.end / small) + 2):
            seconds = number * small
            x = self.x_at(seconds)
            if not view.left - 1 <= x <= self.width() - MARGIN + 1:
                continue
            main = abs(seconds / step - round(seconds / step)) < 0.01
            painter.setPen(QPen(tick, 1))
            painter.drawLine(QPointF(x, bottom - (9 if main else 4)), QPointF(x, bottom))
            if main and x < self.width() - 40:
                painter.setPen(text)
                painter.drawText(QPointF(x + 3, 12), ruler_label(seconds, view.frame))
        x = self.x_at(self._value)
        if view.left - 1 <= x <= self.width() - MARGIN + 1:
            painter.setPen(QPen(theme["accent"], 1.5))
            painter.drawLine(QPointF(x, 12), QPointF(x, bottom))
            painter.setPen(Qt.NoPen)
            painter.setBrush(theme["accent"])
            painter.drawPolygon(QPolygonF([QPointF(x - 6, 7), QPointF(x + 6, 7), QPointF(x + 6, 16),
                                           QPointF(x, 23), QPointF(x - 6, 16)]))
