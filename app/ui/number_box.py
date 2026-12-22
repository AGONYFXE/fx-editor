"""Boxes to type times and numbers in."""
from PySide6.QtCore import QEvent, QPoint, Qt, Signal
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QApplication, QDoubleSpinBox, QLabel, QLineEdit

from app.common.timefmt import format_time, parse_time
from app.ui.keys import is_app_key


class TimeBox(QLineEdit):
    entered = Signal(float)
    invalid = Signal()
    nudged = Signal(int, bool)  # direction, True for a whole second

    def __init__(self, parent=None):
        super().__init__(parent)
        self._seconds = 0.0
        self.setFixedWidth(104)
        self.setAlignment(Qt.AlignCenter)
        self.setFocusPolicy(Qt.ClickFocus)
        self.setToolTip("Type a time and press Enter.\nUp/Down: one frame. Shift+Up/Down: one second.")
        self.editingFinished.connect(self._finish)

    def set_time(self, seconds: float):
        self._seconds = seconds
        self.setText(format_time(seconds))  # also clears the "modified" mark

    def _finish(self):
        if not self.isModified():
            return
        seconds = parse_time(self.text())
        self.set_time(self._seconds)  # the owner sets the accepted value
        if seconds is None:
            self.invalid.emit()
        else:
            self.entered.emit(seconds)

    def event(self, event):
        if event.type() == QEvent.ShortcutOverride and is_app_key(event):
            event.ignore()
            return False
        return super().event(event)

    def keyPressEvent(self, event):
        key = event.key()
        if key in (Qt.Key_Up, Qt.Key_Down):
            self._finish()
            self.nudged.emit(1 if key == Qt.Key_Up else -1, bool(event.modifiers() & Qt.ShiftModifier))
        elif key == Qt.Key_Escape:
            self.set_time(self._seconds)
            self.clearFocus()
        else:
            super().keyPressEvent(event)
            if key in (Qt.Key_Return, Qt.Key_Enter):
                self.clearFocus()  # so the arrow keys step frames again


class _Drag:
    """Changes a number by moving the mouse sideways. Shift: ten times faster,
    Ctrl: ten times finer. At the edge of the screen it goes on from the other side."""

    def __init__(self, box: "NumberBox", x: float):
        self.box, self.began, self._x = box, box.value(), x
        self._exact = self.began
        box.done.emit()  # what came before is a step of its own

    def move(self, place, modifiers, speed: float):
        box, x = self.box, place.x()
        factor = 10 if modifiers & Qt.ShiftModifier else 0.1 if modifiers & Qt.ControlModifier else 1
        self._exact = min(max(self._exact + (x - self._x) * speed * factor, box.minimum()), box.maximum())
        self._x = x
        box.setValue(self._exact)
        screen = box.screen().geometry()
        if QCursor.pos() == place.toPoint() and not screen.left() < x < screen.right():
            self._x = screen.right() - 2 if x <= screen.left() else screen.left() + 2
            QCursor.setPos(QPoint(round(self._x), round(place.y())))

    def cancel(self):
        self.box.setValue(self.began)


class NumberBox(QDoubleSpinBox):
    """Drag sideways to change it, or click to type. `changed` comes with every
    new number, `done` when an edit is complete."""
    changed = Signal(float)
    done = Signal()

    def __init__(self, low: float, high: float, suffix: str = "", decimals: int = 1, step: float = 1.0, parent=None):
        super().__init__(parent)
        self.setRange(low, high)
        self.setDecimals(decimals)
        self.setSingleStep(step)
        self.setSuffix(suffix)
        self.setKeyboardTracking(False)  # only when done typing
        self.setFocusPolicy(Qt.NoFocus)  # a click gives it the keyboard, but a drag must not
        self.setMinimumWidth(66)
        self.drag_speed = step  # for each pixel
        self._pressed: float | None = None
        self._drag: _Drag | None = None
        self.lineEdit().setFocusPolicy(Qt.NoFocus)
        self.lineEdit().installEventFilter(self)
        self.lineEdit().setCursor(Qt.SizeHorCursor)
        self.valueChanged.connect(self.changed)
        self.editingFinished.connect(self.done)

    @property
    def dragging(self) -> bool:
        return self._drag is not None

    def eventFilter(self, watched, event):
        kind = event.type()
        if watched is not self.lineEdit() or not self.isEnabled() or self.hasFocus():
            return super().eventFilter(watched, event)
        if kind in (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick) and event.button() == Qt.LeftButton:
            other = QApplication.focusWidget()
            if isinstance(other, (QDoubleSpinBox, QLineEdit)):
                other.clearFocus()  # what was typed there counts
            self._pressed = event.globalPosition().x()
            return True
        if kind == QEvent.MouseMove and self._pressed is not None:
            place = event.globalPosition()
            if self._drag is None and abs(place.x() - self._pressed) >= 3:
                self._drag = _Drag(self, self._pressed)
                self.grabKeyboard()  # for Esc
            if self._drag:
                self._drag.move(place, event.modifiers(), self.drag_speed)
            return True
        if kind == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton and self._pressed is not None:
            self._pressed = None
            if self._drag:
                self._end_drag()
            else:
                self.setFocus(Qt.MouseFocusReason)
                self.selectAll()
            return True
        return super().eventFilter(watched, event)

    def _end_drag(self):
        self._drag = None
        self.releaseKeyboard()
        self.done.emit()

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.lineEdit().setCursor(Qt.IBeamCursor)

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.lineEdit().setCursor(Qt.SizeHorCursor)
        self.lineEdit().deselect()

    def hideEvent(self, event):
        if self._drag:
            self._end_drag()
        self._pressed = None
        super().hideEvent(event)

    def show_value(self, value: float):
        """Without reporting a change."""
        if round(value, self.decimals()) != self.value():
            self.blockSignals(True)
            self.setValue(value)
            self.blockSignals(False)

    def textFromValue(self, value: float) -> str:
        text = super().textFromValue(value)
        point = self.locale().decimalPoint()
        return text.rstrip("0").rstrip(point) if point in text else text

    def event(self, event):
        if event.type() == QEvent.ShortcutOverride and is_app_key(event):
            event.ignore()
            return False
        return super().event(event)

    def wheelEvent(self, event):
        if self.hasFocus():  # otherwise scrolling the panel would change numbers
            super().wheelEvent(event)
        else:
            event.ignore()

    def keyPressEvent(self, event):
        if self._drag:
            if event.key() == Qt.Key_Escape:
                self._drag.cancel()
                self._pressed = None
                self._end_drag()
            return
        super().keyPressEvent(event)
        if event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Escape):
            self.clearFocus()


class DragLabel(QLabel):
    """Dragging this name sideways changes the first number beside it. All of
    them get the same speed."""

    def __init__(self, text: str, *boxes: NumberBox, speed: float = 1.0, parent=None):
        super().__init__(text, parent)
        self._box = boxes[0]
        self._drag: _Drag | None = None
        for box in boxes:
            box.drag_speed = speed
            box.setToolTip("Drag sideways, or click to type.\nShift: faster. Ctrl: finer.")
        self.setCursor(Qt.SizeHorCursor)
        self.setToolTip("Drag sideways to change. Shift: faster. Ctrl: finer.")

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self._box.isEnabled():
            self._drag = _Drag(self._box, event.globalPosition().x())

    def mouseMoveEvent(self, event):
        if self._drag:
            self._drag.move(event.globalPosition(), event.modifiers(), self._box.drag_speed)

    def mouseReleaseEvent(self, event):
        if self._drag:
            self._drag = None
            self._box.done.emit()
