"""What the rows of the timeline and the graph have in common: the shared zoom,
the scroll wheel, and dragging with the middle button."""
from dataclasses import dataclass

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QApplication, QWidget

from app.timeline.view import TimeView

ZOOM_KEYS = {"alt": Qt.AltModifier, "ctrl": Qt.ControlModifier, "none": Qt.NoModifier}
ZOOM_SPEEDS = {"slow": 1.12, "normal": 1.25, "fast": 1.5}


@dataclass
class WheelOptions:
    """Filled from Settings > Controls."""
    key: str = "alt"
    speed: str = "normal"
    reverse: bool = False


wheel_options = WheelOptions()


class TimelineWidget(QWidget):
    def __init__(self, view: TimeView, parent=None):
        super().__init__(parent)
        self.view = view
        self._pan_from: float | None = None
        view.changed.connect(self.update)

    def x_at(self, seconds: float) -> float:
        return self.view.x_at(seconds, self.width())

    def zoom_vertical(self, factor: float, y: float) -> bool:
        """For widgets that can also zoom up and down."""
        return False

    def wheelEvent(self, event):
        # Windows turns the wheel sideways while Alt is held.
        steps = (event.angleDelta().y() or event.angleDelta().x()) / 120
        if not steps or self.view.last <= 0:
            return
        key = ZOOM_KEYS.get(wheel_options.key, Qt.AltModifier)
        held = event.modifiers() & (Qt.AltModifier | Qt.ControlModifier)
        shift = bool(event.modifiers() & Qt.ShiftModifier)
        if held == key and not (shift and key == Qt.NoModifier):
            factor = ZOOM_SPEEDS.get(wheel_options.speed, 1.25) ** (-steps if wheel_options.reverse else steps)
            if not (shift and self.zoom_vertical(factor, event.position().y())):
                around = self.view.time_at(event.position().x(), self.width())
                self.view.zoom(factor, min(max(around, self.view.start), self.view.end))
            # Otherwise letting go of Alt would open the menu bar.
            QApplication.sendEvent(QObject(self), QEvent(QEvent.ActivationChange))
        else:
            self.view.pan(-steps * self.view.span * 0.1)
        event.accept()

    def pan_press(self, event) -> bool:
        if event.button() != Qt.MiddleButton:
            return False
        self._pan_from = event.position().x()
        self.setCursor(Qt.ClosedHandCursor)
        return True

    def pan_move(self, event) -> bool:
        if self._pan_from is None:
            return False
        x = event.position().x()
        scale = self.view.scale(self.width())
        if scale:
            self.view.pan((self._pan_from - x) / scale)
        self._pan_from = x
        return True

    def pan_release(self, event) -> bool:
        if event.button() != Qt.MiddleButton:
            return False
        self._pan_from = None
        self.unsetCursor()
        return True
