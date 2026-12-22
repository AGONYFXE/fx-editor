"""The brush of Liquify: its tools in the Effects tab, and painting in the preview."""
import numpy as np
from PySide6.QtCore import QObject, QPointF, Qt, QTimer, Signal
from PySide6.QtGui import QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QCheckBox, QGridLayout, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from app.effects.brush import STEADY, TOOLS, dab, grid, stroke
from app.effects.model import Effect
from app.effects.shapes import Mesh, new_mesh
from app.ui.icons import IconButton
from app.ui.number_box import DragLabel, NumberBox
from app.ui.on_layer import Places
from app.ui.theme import theme
from app.ui.value_slider import ValueSlider

_TICK_MS = 30
NUMBERS = (("size", "Brush Size", 2.0, 3000.0, (2.0, 600.0), " px", "In pixels of the project's picture. Or Ctrl + drag in the preview"),
           ("pressure", "Brush Pressure", 1.0, 100.0, (1.0, 100.0), " %", "How strong the brush is"),
           ("jitter", "Turbulent Jitter", 0.0, 100.0, (0.0, 100.0), "", "How fine Turbulence mixes"),
           ("cells", "Mesh Size", 4.0, 100.0, (4.0, 100.0), "", "How many cells of the mesh are shown"))


class LiquifyTool(QObject):
    changed = Signal()
    began = Signal()  # other tools stop

    def __init__(self, owner):
        super().__init__(owner)
        self._owner = owner
        self.area = None
        self.tool = "warp"
        self.size, self.pressure, self.jitter, self.cells = 150.0, 50.0, 70.0, 30.0
        self.show_mesh = False
        self._on = 0, 0  # layer and effect that are painted on
        self._array: np.ndarray | None = None  # while the button is down
        self._stale = False  # it has changed since it was last put into the project
        self._sizing: tuple[QPointF, float] | None = None
        self._source: np.ndarray | None = None  # what Clone copies, in parts of the layer
        self._strokes, self._dabs = 0, 0
        self._timer = QTimer(self, interval=_TICK_MS)
        self._timer.timeout.connect(self._tick)

    # --- on and off ---

    @property
    def effect(self) -> Effect | None:
        layer = self._owner.layer
        if not layer or layer.id != self._on[0]:
            return None
        return next((one for one in layer.effects if one.id == self._on[1]), None)

    @property
    def active(self) -> bool:
        return self.effect is not None

    @property
    def painting(self) -> bool:
        return self._array is not None or self._sizing is not None

    def start(self, effect_id: int, tool: str = "") -> None:
        layer = self._owner.layer
        if layer:
            self.began.emit()
            self._owner.pause()
            self._on, self.tool = (layer.id, effect_id), tool or self.tool
            self._owner.notice.emit("Paint in the preview. Ctrl + drag changes the brush size, Esc leaves the brush")
            self.changed.emit()

    def stop(self) -> bool:
        if self._array is not None:
            self.release()
        was, self._on, self._sizing = self.active, (0, 0), None
        if was:
            self.changed.emit()
        return was

    def choose(self, effect_id: int, tool: str) -> None:
        """A click on a tool. The one that is on is switched off."""
        if self.effect and self._on[1] == effect_id and self.tool == tool:
            self.stop()
        else:
            self.start(effect_id, tool)
        self.changed.emit()

    def set(self, **values) -> None:
        for name, value in values.items():
            setattr(self, name, value)
        self.changed.emit()

    # --- painting ---

    def _places(self) -> Places | None:
        layer = self._owner.layer
        if not self.effect or not self.area.usable(layer):
            return None
        places = Places(self.area, layer)
        return places if places.possible else None

    def _radius(self, places: Places) -> float:
        """In pixels of the layer."""
        scale = np.sqrt(places.wide / places.size[0] * places.high / places.size[1])
        return max(1.0, self.area.on_screen(self.size) / 2 / scale)

    def press(self, place: QPointF, modifiers) -> None:
        places = self._places()
        if modifiers & Qt.ControlModifier:
            self._sizing = place, self.size
            return
        if not places:
            self._owner.notice.emit("Move the playhead onto the clip first")
            return
        here = places.own(place)
        self._turned = bool(modifiers & Qt.AltModifier)
        if self.tool == "clone":
            if self._turned:
                self._source = here
                self._owner.notice.emit("Now paint where the same distortion should be")
                self.changed.emit()
                return
            if self._source is None:
                self._owner.notice.emit("Alt + click first on the distortion that should be copied")
                return
            self._from_source = (self._source - here) * places.size
        mesh = self._owner.now(self.effect, "mesh")
        self._array = new_mesh(*places.size) if mesh.empty else mesh.array.copy()
        self._owner.pause()
        self._strokes += 1
        self._last, self._stale = here * places.size, False
        if self.tool in STEADY:
            self._dab()
        self._timer.start()

    def _more(self) -> dict:
        self._dabs += 1
        return {"turned": self._turned, "number": self._dabs * 1000, "jitter": self.jitter,
                "source": self._from_source if self.tool == "clone" else (0.0, 0.0)}

    def _dab(self) -> None:
        places = self._places()
        if places:
            dab(self._array, places.size, self.tool, self._last, (0.0, 0.0), self._radius(places), self.pressure / 100, **self._more())
            self._stale = True

    def move(self, place: QPointF) -> None:
        if self._sizing:
            begin, size = self._sizing
            across = (place.x() - begin.x()) / self.area.on_screen(1.0)
            self.set(size=float(round(min(max(size + across, 2.0), 3000.0))))
        elif self._array is not None:
            places = self._places()
            if places:
                here = places.own(place) * places.size
                stroke(self._array, places.size, self.tool, self._last, here, self._radius(places), self.pressure / 100, **self._more())
                self._last, self._stale = here, True

    def _tick(self) -> None:
        """Not with every move of the mouse, as the whole window follows a change."""
        if self._array is None:
            return
        if not self.effect:  # deleted meanwhile
            self._array = None
            self._timer.stop()
            return
        if self.tool in STEADY:
            self._dab()
        self._write()

    def _write(self) -> None:
        if self._stale and self.effect:
            self._stale = False
            self._owner.put_shape(self._on[1], "mesh", Mesh.of(np.clip(self._array, -100, 100)), "Liquify", f"liquify{self._strokes}")

    def release(self) -> None:
        self._sizing = None
        if self._array is not None:
            self._timer.stop()
            self._write()
            self._array = None
            self._owner.finish()

    # --- drawing ---

    def paint(self, painter: QPainter, mouse: QPointF | None) -> None:
        places = self._places()
        if not places:
            return
        if self.show_mesh:
            self._paint_mesh(painter, places)
        painter.setBrush(Qt.NoBrush)
        if self.tool == "clone" and self._source is not None:
            spot = places.screen(*self._source)
            for pen in (QPen(Qt.black, 3), QPen(Qt.white, 1.3)):
                painter.setPen(pen)
                painter.drawLine(spot - QPointF(7, 0), spot + QPointF(7, 0))
                painter.drawLine(spot - QPointF(0, 7), spot + QPointF(0, 7))
        middle = self._sizing[0] if self._sizing else mouse
        if middle is not None:
            radius = self.area.on_screen(self.size) / 2
            for pen in (QPen(Qt.black, 2.6), QPen(Qt.white, 1.2)):
                painter.setPen(pen)
                painter.drawEllipse(middle, radius, radius)
                painter.drawLine(middle - QPointF(3, 0), middle + QPointF(3, 0))
                painter.drawLine(middle - QPointF(0, 3), middle + QPointF(0, 3))

    def _paint_mesh(self, painter: QPainter, places: Places) -> None:
        mesh = self._owner.now(self.effect, "mesh")
        array = new_mesh(*places.size) if mesh.empty else mesh.array * np.float32(self._owner.now(self.effect, "percent") / 100)
        color = theme["keyframe"]
        color.setAlpha(170)
        painter.setPen(QPen(color, 1))
        for lines in grid(array, round(self.cells)):
            for line in lines:
                painter.drawPolyline(QPolygonF([QPointF(x, y) for x, y in places.many(line).tolist()]))


class BrushPanel(QWidget):
    """The tools and the brush, at the top of the effect's settings."""

    def __init__(self, tool: LiquifyTool, effect_id: int):
        super().__init__()
        self._tool, self._effect_id = tool, effect_id
        layout = QVBoxLayout(self)
        layout.setContentsMargins(2, 2, 0, 0)
        layout.setSpacing(3)
        self.tools = {}
        for begin in (0, 5):
            line = QHBoxLayout()
            line.setSpacing(3)
            for key, name, tip in TOOLS[begin:begin + 5]:
                button = self.tools[key] = IconButton(f"liquify_{key}", f"{name}: {tip}", checkable=True)
                button.setAccessibleName(name)
                button.clicked.connect(lambda _=False, key=key: tool.choose(effect_id, key))
                line.addWidget(button)
            line.addStretch()
            layout.addLayout(line)
        self.name = QLabel(objectName="dim", wordWrap=True)
        layout.addWidget(self.name)
        lines = QGridLayout()
        lines.setHorizontalSpacing(5)
        lines.setVerticalSpacing(2)
        lines.setColumnStretch(1, 1)
        self.rows = {}
        for row, (key, name, low, high, (first, last), unit, tip) in enumerate(NUMBERS):
            box, slider = NumberBox(low, high, unit, 0, 1), ValueSlider(first, last)
            label = DragLabel(name, box, speed=(last - first) / 300)
            for column, widget in enumerate((label, slider, box)):
                widget.setToolTip(tip)
                lines.addWidget(widget, row + (key == "cells"), column)
            for widget in (box, slider):
                widget.setAccessibleName(name)
            box.changed.connect(lambda value, key=key: tool.set(**{key: float(value)}))
            slider.moved.connect(lambda value, key=key: tool.set(**{key: float(round(value))}))
            self.rows[key] = label, slider, box
        self.mesh = QCheckBox("View Mesh")
        self.mesh.setFocusPolicy(Qt.NoFocus)
        self.mesh.setToolTip("Shows the distortion as a net while the brush is on. It is never in the export")
        self.mesh.clicked.connect(lambda on: tool.set(show_mesh=on))
        lines.addWidget(self.mesh, 3, 1, 1, 2)
        layout.addLayout(lines)
        tool.changed.connect(self.refresh)
        self.refresh()

    def refresh(self) -> None:
        tool = self._tool
        on = bool(tool.effect and tool.effect.id == self._effect_id)
        for key, button in self.tools.items():
            button.setChecked(on and key == tool.tool)
        self.name.setText(next(f"{name}: {tip}" for key, name, tip in TOOLS if key == tool.tool) if on else "Choose a tool, then paint in the preview.")
        for key, (label, slider, box) in self.rows.items():
            value = getattr(tool, key)
            box.show_value(value)
            slider.show_value(value)
            shown = {"jitter": on and tool.tool == "turbulence", "cells": tool.show_mesh}.get(key, True)
            for widget in (label, slider, box):
                widget.setVisible(shown)
        self.mesh.setChecked(tool.show_mesh)
