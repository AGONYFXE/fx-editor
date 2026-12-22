"""The buttons of something with keyframes: to the one before, add or remove,
to the next one, and how it goes on from here."""
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QWidget

from app.effects.model import SHAPES, Key, shape_of
from app.ui.icons import IconButton


def current_key(keys: tuple[Key, ...], time: float, reach: float) -> Key:
    """The keyframe that decides how it goes on from here."""
    return next((key for key in reversed(keys) if key.time < time + reach), keys[0])


class KeyLine(QWidget):
    go = Signal(int)  # -1 to the one before, 1 to the next
    toggled = Signal()
    shaped = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        line = QHBoxLayout(self)
        line.setContentsMargins(0, 0, 0, 4)
        line.setSpacing(2)
        self.back = IconButton("key_back", "To the keyframe before")
        self.here = IconButton("key", "Add or remove a keyframe at the playhead", checkable=True)
        self.next = IconButton("key_next", "To the next keyframe")
        self.ease = QComboBox()
        for key, name in SHAPES:
            self.ease.addItem(name, key)
        self.ease.setPlaceholderText("Own curve")
        self.ease.setFocusPolicy(Qt.NoFocus)
        self.ease.setToolTip("How it goes from the keyframe here to the next one")
        self.back.clicked.connect(lambda: self.go.emit(-1))
        self.next.clicked.connect(lambda: self.go.emit(1))
        self.here.clicked.connect(lambda: self.toggled.emit())
        self.ease.activated.connect(lambda index: self.shaped.emit(self.ease.itemData(index)))
        for widget in (self.back, self.here, self.next):
            line.addWidget(widget)
        line.addWidget(self.ease, 1)
        self.hide()

    def show_keys(self, keys: tuple[Key, ...], time: float, reach: float) -> None:
        self.setVisible(bool(keys))
        if keys:
            self.here.setChecked(any(abs(key.time - time) < reach for key in keys))
            self.back.setEnabled(min(key.time for key in keys) <= time - reach)
            self.next.setEnabled(max(key.time for key in keys) >= time + reach)
            self.ease.setCurrentIndex(self.ease.findData(shape_of(current_key(keys, time, reach))))
