"""The parts of the Inspector for solids, 3D space, cameras, lights and models."""
import dataclasses

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QCheckBox, QColorDialog, QComboBox, QHBoxLayout, QPushButton, QWidget

from app.project import space
from app.project.model import FALLOFFS, LIGHTS, MOVES, PAINTS, SHAPES, Layer
from app.ui.number_box import DragLabel, NumberBox
from app.ui.number_panel import NumberPanel, Section
from app.ui.settings_dialog import ColorButton

_PREFIXES = {"anchor_x": "X ", "anchor_y": "Y ", "aim_x": "X ", "aim_y": "Y "}
_STEPS = {"z": 5.0, "cam_zoom": 10.0, "focus": 10.0, "range": 10.0, "rays_size": 10.0, "flare_size": 5.0, "power": 5.0}


class SpaceControls:
    """Builds its sections into the Inspector, which keeps the numbers."""

    def __init__(self, panel: NumberPanel, document):
        self._panel, self._document = panel, document
        self._sizes: dict[str, NumberBox] = {}
        self._checks: dict[tuple[str, str], QCheckBox] = {}
        self._choices: dict[tuple[str, str], QComboBox] = {}
        self._colors: dict[tuple[str, str], ColorButton] = {}
        self.solid, self.camera, self.light, self.aim = self._solid(), self._camera(), self._light(), self._aim()
        self.space, self.material = self._space(), self._material()
        self.front = (self.solid, self.camera, self.light, self.aim)  # above Transform
        self.back = (self.space, self.material)  # below it
        self.sections = (*self.front, *self.back)

    # --- parts of a section ---

    def _numbers(self, section: Section, label: str, *names: str, tip: str = "") -> None:
        for name in names:
            title, low, high, unit, decimals = MOVES[name]
            box = self._panel._number(name, title, low, high, unit, decimals, _STEPS.get(name, 1.0))
            if name in _PREFIXES and len(names) > 1:
                box.setPrefix(_PREFIXES[name])
            if tip:
                box.setToolTip(tip)
        label = DragLabel(label, *(self._panel._boxes[name] for name in names))
        if tip:
            label.setToolTip(tip)
        self._panel._animated(section, label, *names)

    def _set(self, part: str, title: str, **values) -> None:
        """Changes a part of all selected layers that have it."""
        layers = [layer for layer in self._document.selected if getattr(layer, part)]
        self._document.change_layers(title, lambda layer: layer.change(**{part: dataclasses.replace(getattr(layer, part), **values)}),
                                     layers=layers)

    def _check(self, section: Section, part: str, key: str, name: str, tip: str = "") -> QCheckBox:
        check = self._checks[part, key] = QCheckBox(name)
        check.setToolTip(tip)
        check.setFocusPolicy(Qt.NoFocus)
        check.clicked.connect(lambda on: self._set(part, name, **{key: on}))
        section.wide(check)
        return check

    def _choice(self, section: Section, part: str, key: str, name: str, options, tip: str = "") -> QComboBox:
        box = self._choices[part, key] = QComboBox()
        for value, text in options:
            box.addItem(text, value)
        box.setToolTip(tip)
        box.setAccessibleName(name)
        box.setFocusPolicy(Qt.NoFocus)
        box.activated.connect(lambda index: self._set(part, name, **{key: box.itemData(index)}))
        section.row(name, box)
        return box

    def _color(self, part: str, key: str, name: str) -> ColorButton:
        button = self._colors[part, key] = ColorButton()
        button.setFocusPolicy(Qt.NoFocus)
        button.setAccessibleName(name)
        button.clicked.connect(lambda: self._pick(part, key, name))
        return button

    def _pick(self, part: str, key: str, name: str) -> None:
        color = QColorDialog.getColor(QColor(getattr(getattr(self._document.layer, part), key) or "#c9c4c0"), self._panel, name)
        if color.isValid():
            self._set(part, name, **{key: color.name()})

    def _size(self, name: str, title: str) -> NumberBox:
        box = self._sizes[name] = NumberBox(1, 20000, " px", 0, 1.0)
        box.setPrefix(title[0] + " ")
        box.setAccessibleName(title)
        box.changed.connect(lambda value: self._document.change_layers("Size", lambda layer: layer.change(
            **{name: round(value)}) if layer.solid else layer, f"solid {name}"))
        box.done.connect(self._document.end_merge)
        return box

    @staticmethod
    def _buttons(*entries) -> QWidget:
        result = QWidget()
        row = QHBoxLayout(result)
        row.setContentsMargins(0, 2, 0, 0)
        row.setSpacing(4)
        for name, tip, handler in entries:
            button = QPushButton(name)
            button.setToolTip(tip)
            button.setFocusPolicy(Qt.NoFocus)
            button.setMinimumWidth(30)
            button.clicked.connect(lambda _=False, handler=handler: handler())
            row.addWidget(button, 1)
        return result

    # --- sections ---

    def _solid(self) -> Section:
        section = Section("Solid")
        self._choice(section, "solid", "shape", "Shape", SHAPES)
        self._check(section, "solid", "invert", "Invert", "Turns it around: a circle becomes a round hole in a full frame")
        width, height = self._size("width", "Width"), self._size("height", "Height")
        section.row(DragLabel("Size", width, height), width, height)
        self._choice(section, "solid", "paint", "Fill", PAINTS)
        colors = QWidget()
        row = QHBoxLayout(colors)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self._color("solid", "color", "Color"))
        row.addWidget(self._color("solid", "second", "Second color"))
        row.addStretch()
        section.row("Color", colors)
        self._numbers(section, "Angle", "paint_turn", tip="Direction of the gradient")
        self._numbers(section, "Feather", "edge_soft", tip="Softens the edge, as much inside as outside")
        self._numbers(section, "Roundness", "round", tip="Rounds the corners")
        self._numbers(section, "Inner size", "inner", tip="The hole of a ring, or how deep the notches of a star go")
        self.points = NumberBox(3, 60, "", 0, 1.0)
        self.points.setAccessibleName("Points")
        self.points.changed.connect(lambda value: self._document.change_layers("Points", lambda layer: layer.change(
            solid=dataclasses.replace(layer.solid, points=round(value))) if layer.solid else layer, "solid points"))
        self.points.done.connect(self._document.end_merge)
        self._points_label = DragLabel("Points", self.points, speed=0.1)
        section.row(self._points_label, self.points)
        return section

    def _space(self) -> Section:
        section = Section("3D")
        self.deep = QCheckBox("3D layer")
        self.deep.setToolTip("Puts the layer into 3D space, where cameras see it and lights shine on it.\nThe cube next to its name does the same")
        self.deep.setFocusPolicy(Qt.NoFocus)
        self.deep.clicked.connect(lambda on: self.set_deep(on))
        section.wide(self.deep)
        self._numbers(section, "Position Z", "z", tip="Depth: higher is further away")
        self._numbers(section, "X Rotation", "turn_x", tip="Tips it forward and backward")
        self._numbers(section, "Y Rotation", "turn_y", tip="Turns it like a door")
        self._numbers(section, "Anchor", "anchor_x", "anchor_y", tip="The point it turns around, counted from its middle")
        self._numbers(section, "Anchor Z", "anchor_z", tip="The depth of the point it turns around")
        return section

    def _material(self) -> Section:
        section = Section("Material")
        colors = QWidget()
        row = QHBoxLayout(colors)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self._color("matter", "color", "Model color"))
        self.own_colors = QPushButton("Colors of the File")
        self.own_colors.setFocusPolicy(Qt.NoFocus)
        self.own_colors.clicked.connect(lambda: self._set("matter", "Colors of the file", color=""))
        row.addWidget(self.own_colors, 1)
        section.row("Color", colors)
        self._color_row = [section.grid.itemAtPosition(section._row - 1, 0).widget(), colors]
        self._numbers(section, "Shine", "shine", tip="From dull to polished. 50 % is how a model was made")
        self._numbers(section, "Metal", "metal", tip="Metal mirrors its surroundings in its own color")
        self._numbers(section, "Own light", "lit_up", tip="Shines by itself, also in the dark")
        self._numbers(section, "See-through", "clear", tip="Like glass. Only for models")
        self._check(section, "matter", "lit", "Lights shine on it", "Off: it always keeps its full brightness")
        self._check(section, "matter", "casts", "Throws shadows")
        self._check(section, "matter", "takes", "Shadows fall on it")
        return section

    def _camera(self) -> Section:
        section = Section("Camera")
        self._check(section, "camera", "aims", "Looks at a point",
                    "On: it always looks at its aim, however it moves.\nOff: the rotation decides where it looks")
        self._numbers(section, "Zoom", "cam_zoom", tip="Small: wide angle with a lot of depth. Large: like a telephoto lens")
        self._check(section, "camera", "blurs", "Depth of field", "What isn't at the focus distance gets blurry")
        self._numbers(section, "Focus", "focus", tip="Distance from the camera where everything is sharp")
        self._numbers(section, "Blur", "aperture", tip="How blurry the rest gets")
        section.wide(self._buttons(("Focus on the Aim", "Sets the focus distance to the point it looks at", self.focus_on_aim),
                                   ("Reset View", "Straight from the front, as without a camera", self.reset_view)))
        return section

    def _aim(self) -> Section:
        """For cameras and lights."""
        section = Section("Aim")
        self._numbers(section, "Aim", "aim_x", "aim_y", tip="The point it looks at, counted from the middle of the picture")
        self._numbers(section, "Aim Z", "aim_z", tip="The depth of that point")
        return section

    def _light(self) -> Section:
        section = Section("Light")
        self._choice(section, "light", "kind", "Type", LIGHTS, "Point: in all directions, like a bulb. Spot: a cone. "
                     "Sun: from one direction, everywhere. Ambient: everything gets brighter")
        section.row("Color", self._color("light", "color", "Light color"))
        self._numbers(section, "Intensity", "power", tip="Below 0 the light makes things darker")
        self._numbers(section, "Flicker", "flicker", tip="How much the brightness jumps around")
        self._numbers(section, "Speed", "flicker_rate", tip="How fast it flickers")
        self._choice(section, "light", "falloff", "Falloff", FALLOFFS, "Does it get weaker further away?")
        self._numbers(section, "Range", "range", tip="Smooth: it ends there. Realistic: from there on it gets weaker")
        self._numbers(section, "Cone", "cone", tip="How wide the light of a spot is")
        self._numbers(section, "Cone feather", "cone_soft", tip="How soft the edge of the cone is")
        self._check(section, "light", "aims", "Shines at a point", "On: it follows its aim. Off: its rotation decides where it shines")
        self._check(section, "light", "shadows", "Shadows", "Layers and models in 3D throw shadows")
        self._numbers(section, "Strength", "shade", tip="How dark the shadows are")
        self._numbers(section, "Softness", "shade_soft", tip="Size of the lamp: the larger, the softer the shadows")
        self._numbers(section, "Glow", "flare", tip="The light itself can be seen")
        self._numbers(section, "Glow size", "flare_size")
        self._numbers(section, "Light rays", "rays", tip="The air shines where the light gets through. Text or shapes in front of it give beams")
        self._numbers(section, "Ray length", "rays_size")
        return section

    # --- what the buttons do ---

    def set_deep(self, on: bool, layers: list[Layer] | None = None) -> None:
        layers = [layer for layer in (layers or self._document.selected) if layer.has_picture and layer.kind not in ("model", "camera", "light")]
        if not layers:
            self._panel.notice.emit("Select a layer with a picture first")
            return
        self._document.change_layers("3D layer" if on else "2D layer", lambda layer: layer.change(deep=on), layers=layers)
        self._panel.notice.emit("It is in 3D now. Drag the blue arrow to move it in depth, or turn it in the Inspector" if on else
                                "It is flat again. Its 3D settings are kept")

    def focus_on_aim(self) -> None:
        project, now = self._document.project, self._document.now()

        def change(layer: Layer) -> Layer:
            if not layer.camera:
                return layer
            matrix = space.place_in_space(project, layer, now)
            aim = space.along(project, layer, now) @ (*space.aim_of(project, layer.at(now)), 1.0)
            far = float(sum((a - b) ** 2 for a, b in zip(matrix[:3, 3], aim[:3])) ** 0.5)
            return self._panel._put(layer, focus=round(max(far, 1.0), 1)).change(camera=dataclasses.replace(layer.camera, blurs=True))
        self._document.change_layers("Focus on the aim", change)

    def reset_view(self) -> None:
        zoom = round(space.standard_zoom(self._document.project), 1)
        self._document.change_layers("Reset view", lambda layer: self._panel._put(
            layer, x=0.0, y=0.0, z=-zoom, aim_x=0.0, aim_y=0.0, aim_z=0.0, cam_zoom=zoom, turn_x=0.0, turn_y=0.0, rotation=0.0)
            if layer.camera else layer)

    # --- showing ---

    def _show_row(self, name: str, on: bool) -> None:
        row = self._panel.animated[name]
        row.shown = on
        for widget in (row.label, *(self._panel._boxes[one] for one in row.names)):
            widget.setVisible(on)

    def refresh(self, layer: Layer | None) -> None:
        kind = layer.kind if layer else ""
        self.solid.setVisible(kind == "solid")
        self.camera.setVisible(kind == "camera")
        self.light.setVisible(kind == "light")
        self.aim.setVisible(bool(layer and space.aims(layer)))
        self.space.setVisible(bool(layer and layer.has_picture))
        self.material.setVisible(bool(layer and layer.in_space and kind not in ("camera", "light", "adjust")))
        if not layer:
            return
        for (part, key), widgets in (*self._checks.items(), *self._choices.items(), *self._colors.items()):
            thing = getattr(layer, part)
            if not thing:
                continue
            value = getattr(thing, key)
            if isinstance(widgets, QCheckBox):
                widgets.setChecked(value)
            elif isinstance(widgets, QComboBox):
                widgets.setCurrentIndex(widgets.findData(value))
            else:
                widgets.show_color(QColor(value or "#c9c4c0"))
        self.deep.setVisible(kind not in ("model", "camera", "light"))
        self.deep.setChecked(layer.deep)
        looks = kind in ("camera", "light")
        for name in ("z", "turn_x", "turn_y"):
            self._show_row(name, layer.in_space)
        for name in ("anchor_x", "anchor_z"):
            self._show_row(name, layer.in_space and not looks)
        if layer.solid:
            solid = layer.solid
            for name, box in self._sizes.items():
                box.show_value(getattr(layer, name))
            self.points.show_value(solid.points)
            for widget in (self.points, self._points_label):
                widget.setVisible(solid.shape in ("polygon", "star"))
            self._colors["solid", "second"].setVisible(solid.paint != "color")
            self._show_row("paint_turn", solid.paint == "linear")
            self._show_row("round", solid.shape in ("box", "line", "polygon", "star"))
            self._show_row("inner", solid.shape in ("ring", "star"))
        if layer.light:
            lamp = layer.light
            for name, on in (("range", lamp.falloff != "none" and lamp.kind in ("point", "spot")), ("cone", lamp.kind == "spot"),
                             ("cone_soft", lamp.kind == "spot"), ("shade", lamp.shadows and lamp.kind != "ambient"),
                             ("shade_soft", lamp.shadows and lamp.kind != "ambient"), ("flare", lamp.kind in ("point", "spot")),
                             ("flare_size", lamp.kind in ("point", "spot")), ("rays", lamp.kind != "ambient"),
                             ("rays_size", lamp.kind != "ambient"), ("flicker_rate", layer.flicker > 0 or bool(layer.move_keys("flicker")))):
                self._show_row(name, on)
            self._choices["light", "falloff"].setEnabled(lamp.kind in ("point", "spot"))
            self._checks["light", "shadows"].setVisible(lamp.kind != "ambient")
            self._checks["light", "aims"].setVisible(lamp.kind in ("spot", "sun"))
        if layer.camera:
            for name in ("focus", "aperture"):
                self._show_row(name, layer.camera.blurs)
        for widget in self._color_row:
            widget.setVisible(kind == "model")
        self.own_colors.setVisible(bool(layer.path))
        self.own_colors.setEnabled(bool(layer.matter.color))
        self._show_row("clear", kind == "model")
