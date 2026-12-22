"""A slider for one number."""
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QSlider, QStyle, QStyleOptionSlider

_FINE = 1000  # steps of a slider


class ValueSlider(QSlider):
    """Jumps to where it is clicked."""
    moved = Signal(float)
    done = Signal()

    def __init__(self, low: float, high: float):
        super().__init__(Qt.Horizontal)
        self._low, self._high = low, high
        self.setRange(0, _FINE)
        self.setFocusPolicy(Qt.NoFocus)
        self.setMinimumWidth(40)

    def show_value(self, value: float):
        if not self.isSliderDown():
            self.setValue(round((value - self._low) / (self._high - self._low) * _FINE))

    def _go(self, event):
        option = QStyleOptionSlider()
        self.initStyleOption(option)
        handle = self.style().subControlRect(QStyle.CC_Slider, option, QStyle.SC_SliderHandle, self).width()
        place = QStyle.sliderValueFromPosition(
            0, _FINE, round(event.position().x() - handle / 2), max(1, self.width() - handle))
        if place != self.value():
            self.setValue(place)
            self.moved.emit(self._low + (self._high - self._low) * place / _FINE)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.setSliderDown(True)
            self._go(event)

    def mouseMoveEvent(self, event):
        if self.isSliderDown():
            self._go(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.isSliderDown():
            self.setSliderDown(False)
            self.done.emit()

    def wheelEvent(self, event):
        event.ignore()  # otherwise scrolling the panel would change numbers
