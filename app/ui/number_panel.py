"""Rows of numbers of a layer, each with a stopwatch for keyframes."""
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QWidget

from app.effects.model import Key, shaped, toggled, value_at
from app.project.document import Document
from app.project.model import Layer
from app.project.motion import shown
from app.ui.icons import IconButton
from app.ui.key_line import KeyLine, current_key
from app.ui.number_box import DragLabel, NumberBox


class Section(QWidget):
    """A heading with rows below it."""

    def __init__(self, title: str):
        super().__init__()
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 6)
        self.grid.setHorizontalSpacing(6)
        self.grid.setVerticalSpacing(5)
        self.grid.setColumnStretch(1, 1)
        self.grid.setColumnStretch(2, 1)
        self.grid.addWidget(QLabel(title, objectName="heading"), 0, 0, 1, 3)
        self._row = 1

    def row(self, label, *widgets):
        self.grid.addWidget(QLabel(label) if isinstance(label, str) else label, self._row, 0)
        if len(widgets) == 1:
            self.grid.addWidget(widgets[0], self._row, 1, 1, 2)
        else:
            for column, widget in enumerate(widgets, 1):
                self.grid.addWidget(widget, self._row, column)
        self._row += 1

    def beside(self, widget):
        """Under the last row, below its numbers."""
        self.grid.addWidget(widget, self._row, 1, 1, 2)
        self._row += 1

    def wide(self, widget):
        self.grid.addWidget(widget, self._row, 0, 1, 3)
        self._row += 1


class Animated:
    """A row with a stopwatch. Its numbers get their keyframes together."""

    def __init__(self, owner: "NumberPanel", label: QWidget, *names: str):
        self.names, self.shown = names, True
        self.watch = IconButton("stopwatch", "Animate with keyframes", checkable=True)
        self.label = QWidget()
        line = QHBoxLayout(self.label)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(3)
        line.addWidget(self.watch)
        line.addWidget(label, 1)
        self.keys = KeyLine()
        self.watch.clicked.connect(lambda on: owner.animate(self, on))
        self.keys.go.connect(lambda way: owner.go(self, way))
        self.keys.toggled.connect(lambda: owner.toggle_key(self))
        self.keys.shaped.connect(lambda shape: owner.set_shape(self, shape))

    def keys_of(self, layer: Layer) -> tuple[Key, ...]:
        """Of all its numbers, in order of time."""
        return tuple(sorted((key for name in self.names for key in layer.move_keys(name)), key=lambda key: key.time))

    def refresh(self, layer: Layer, time: float, reach: float):
        free = not set(self.names) & set(layer.linked_names)
        keys = self.keys_of(layer) if free else ()
        self.label.setEnabled(free)
        self.watch.setChecked(bool(keys))
        self.keys.show_keys(keys if self.shown else (), time, reach)


class NumberPanel(QWidget):
    """Numbers of the selected layers. The panel decides where they go."""
    notice = Signal(str)
    go_requested = Signal(float)  # to a moment of the project

    def __init__(self, document: Document, parent=None):
        super().__init__(parent)
        self._document = document
        self._boxes: dict[str, NumberBox] = {}
        self.animated: dict[str, Animated] = {}  # by its first number

    def _number(self, key: str, label: str, low, high, suffix="", decimals=1, step=1.0) -> NumberBox:
        box = NumberBox(low, high, suffix, decimals, step)
        box.setAccessibleName(label)
        self._boxes[key] = box
        box.changed.connect(lambda value: self._change(label, key, value))
        box.done.connect(self._document.end_merge)
        return box

    def _animated(self, section: Section, label: DragLabel, *names: str):
        row = self.animated[names[0]] = Animated(self, label, *names)
        section.row(row.label, *(self._boxes[name] for name in names))
        section.beside(row.keys)

    def _put(self, layer: Layer, **values) -> Layer:
        """Numbers that come from another layer stay as they are."""
        values = {name: value for name, value in values.items() if name not in layer.linked_names}
        return layer.put(self._document.now(), self._document.project.frame, **values)

    def _values(self, key: str, value: float, now: Layer) -> dict[str, float]:
        """What changes when a number is entered."""
        return {key: value}

    def _change(self, label: str, key: str, value: float):
        def change(old: Layer) -> Layer:
            return self._put(old, **self._values(key, value, shown(self._document.project, old, self._document.now())))
        self._document.change_layers(label, change, f"number {key}")

    # --- keyframes ---

    def _moment(self, layer: Layer) -> tuple[float, float]:
        return layer.moment(self._document.now(), self._document.project.frame)

    def animate(self, row: Animated, on: bool):
        def change(layer: Layer) -> Layer:
            time, _ = self._moment(layer)
            now = layer.at(layer.time_of(time))
            for name in row.names:
                value = getattr(now, name)
                layer = layer.with_move(name, (Key(time, float(value)),) if on else (), value)
            return layer
        self._document.change_layers("Add keyframe" if on else "Remove keyframes", change)
        if on:
            self.notice.emit("First keyframe set. Move the playhead and change the number for the next one")

    def toggle_key(self, row: Animated):
        shown = self._document.layer
        time, reach = self._moment(shown)
        there = any(abs(key.time - time) < reach for key in row.keys_of(shown))

        def change(layer: Layer) -> Layer:
            time, reach = self._moment(layer)
            for name in row.names:
                keys = layer.move_keys(name)
                if keys and any(abs(key.time - time) < reach for key in keys) == there:
                    layer = layer.with_move(name, toggled(keys, time, reach), value_at(keys, time))
            return layer
        self._document.change_layers("Remove keyframe" if there else "Add keyframe", change)

    def go(self, row: Animated, way: int):
        layer = self._document.layer
        time, reach = self._moment(layer)
        times = [key.time for key in row.keys_of(layer) if (key.time - time) * way >= reach]
        if times:
            self.go_requested.emit(layer.time_of(min(times) if way > 0 else max(times)))

    def set_shape(self, row: Animated, shape: str):
        def change(layer: Layer) -> Layer:
            time, reach = self._moment(layer)
            for name in row.names:
                keys = layer.move_keys(name)
                if keys:
                    chosen = current_key(keys, time, reach)
                    layer = layer.with_move(name, tuple(shaped(key, shape) if key is chosen else key for key in keys))
            return layer
        self._document.change_layers("Curve", change)

    def follow(self):
        """The playhead moved."""
        if self._document.layer and (self._document.layer.moves or self._document.layer.link):
            self._show_numbers(self._document.layer)

    def _show_numbers(self, layer: Layer) -> Layer:
        """Returns the layer as it is at the playhead."""
        time, reach = self._moment(layer)
        for row in self.animated.values():
            row.refresh(layer, time, reach)
        now = shown(self._document.project, layer, layer.time_of(time))
        for key, box in self._boxes.items():
            box.show_value(getattr(now, key))
            box.setEnabled(key not in layer.linked_names)
        return now
