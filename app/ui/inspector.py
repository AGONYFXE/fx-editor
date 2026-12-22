"""The Inspector: everything about the selected layer's looks."""
import dataclasses

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QKeySequence
from PySide6.QtWidgets import (
    QCheckBox, QColorDialog, QComboBox, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QSizePolicy,
    QVBoxLayout, QWidget)

from app.engine.stills import load_fonts, text_size
from app.project.document import Document
from app.project.links import chain_of
from app.project.model import BLENDS, TEXT_MOVES, TEXT_ORDERS, TEXT_PIECES, Layer, TextStyle
from app.project.motion import shown
from app.ui.link_controls import Links, LinkSection
from app.ui.number_box import DragLabel, NumberBox
from app.ui.number_panel import NumberPanel, Section
from app.ui.settings_dialog import ColorButton
from app.ui.space_controls import SpaceControls

FAR = 30000


def with_style(layer: Layer, **values) -> Layer:
    """A text layer with other text or looks; its size follows."""
    style = dataclasses.replace(layer.text, **values)
    width, height = text_size(style)
    return layer.change(text=style, width=width, height=height)


class TextEdit(QPlainTextEdit):
    def event(self, event):
        # Undo belongs to the project, where every change of the text is a step.
        if event.type() == QEvent.ShortcutOverride and (
                event.matches(QKeySequence.Undo) or event.matches(QKeySequence.Redo)):
            event.ignore()
            return False
        return super().event(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.clearFocus()
        else:
            super().keyPressEvent(event)


class Inspector(NumberPanel):
    def __init__(self, document: Document, parent=None):
        super().__init__(document, parent)
        self._style_boxes: dict[str, NumberBox] = {}
        self.speed: Section | None = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 6, 10, 8)
        layout.setSpacing(4)
        self.name = QLabel(objectName="strong")
        self.facts = QLabel(objectName="dim", wordWrap=True)
        for label in (self.name, self.facts):
            label.setTextFormat(Qt.PlainText)
            label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            layout.addWidget(label)
        self.text = self._text_section()
        self.motion = self._motion_section()
        self.transform = self._transform_section()
        self.links = Links(document, self)
        self.links.notice.connect(self.notice)
        self.linking = LinkSection(document, self.links)
        self.blurring = self._blur_section()
        self.blending = self._blend_section()
        self.crop = self._crop_section()
        self.sound = self._sound_section()
        self.space = SpaceControls(self, document)
        for section in (self.text, self.motion, *self.space.front, self.transform, *self.space.back, self.linking, self.blurring, self.blending, self.crop, self.sound):
            layout.addWidget(section)
        layout.addStretch()
        document.changed.connect(self.refresh)
        document.selection_changed.connect(self.refresh)
        self.refresh()

    def add_speed(self, controls: QWidget):
        """The speed of the clip, below its place."""
        self.speed = Section("Speed")
        self.speed.wide(controls)
        self.layout().insertWidget(self.layout().indexOf(self.transform) + 1, self.speed)
        self.refresh()

    # --- building ---

    def _style_number(self, key: str, label: str, low, high, suffix="", decimals=1, step=1.0) -> NumberBox:
        box = self._style_boxes[key] = NumberBox(low, high, suffix, decimals, step)
        box.setAccessibleName(label)
        box.changed.connect(lambda value: self._style(label, merge=f"inspector {key}", **{key: value}))
        box.done.connect(self._document.end_merge)
        return box

    def _transform_section(self) -> Section:
        section = Section("Transform")
        x = self._number("x", "Position", -FAR, FAR, " px")
        y = self._number("y", "Position", -FAR, FAR, " px")
        x.setPrefix("X ")
        y.setPrefix("Y ")
        self._animated(section, DragLabel("Position", x, y), "x", "y")
        across = self._number("scale_x", "Scale", -5000, 5000, " %")
        down = self._number("scale_y", "Scale", -5000, 5000, " %")
        down.setPrefix("H ")
        self._animated(section, DragLabel("Scale", across, down, speed=0.5), "scale_x", "scale_y")
        self.link = QCheckBox("Keep proportions")
        self.link.setToolTip("One scale with one keyframe at a time. Turning it on takes out any stretching")
        self.link.setFocusPolicy(Qt.NoFocus)
        self.link.clicked.connect(self.keep_proportions)
        section.row("", self.link)
        turn = self._number("rotation", "Rotation", -3600, 3600, "°")
        self._animated(section, DragLabel("Rotation", turn, speed=0.5), "rotation")
        opacity = self._number("opacity", "Opacity", 0, 100, " %")
        self._animated(section, DragLabel("Opacity", opacity, speed=0.5), "opacity")
        buttons = QWidget()
        row = QHBoxLayout(buttons)
        row.setContentsMargins(0, 2, 0, 0)
        row.setSpacing(4)
        self.buttons = {}
        for key, name, tip in (
                ("fit", "Fit", "As large as possible with everything in sight"),
                ("fill", "Fill", "Fill the whole picture, even if edges are cut off"),
                ("center", "Center", "Back to the middle"), ("reset", "Reset", "Undo all transform changes")):
            button = self.buttons[key] = QPushButton(name)
            button.setToolTip(tip)
            button.setFocusPolicy(Qt.NoFocus)
            button.setMinimumWidth(30)
            button.clicked.connect(lambda _=False, key=key: self.place(key))
            row.addWidget(button, 1)
        section.wide(buttons)
        return section

    def _blur_section(self) -> Section:
        section = Section("Motion Blur")
        self.blur_check = QCheckBox("Motion blur")
        self.blur_check.setToolTip("Blurs the clip while keyframes change its position, scale or rotation, also those of a clip "
                                   "it is linked to.\nHow strong and how smooth: Edit > Settings > Motion Blur")
        self.blur_check.setFocusPolicy(Qt.NoFocus)
        self.blur_check.clicked.connect(self.set_motion_blur)
        section.wide(self.blur_check)
        return section

    def set_motion_blur(self, on: bool):
        """For all selected layers."""
        layers = [layer for layer in self._document.selected if layer.drawn and layer.kind != "adjust"]
        if not layers:
            self.notice.emit("Select a video, picture, text or comp first")
            return
        self._document.change_layers("Motion blur", lambda layer: layer.change(motion_blur=on), layers=layers)
        if on:
            moving = any(one.follow or any(one.move_keys(name) for name in ("x", "y", "z", "scale_x", "scale_y", "rotation", "turn_x", "turn_y"))
                         for layer in layers for one in chain_of(self._document.project, layer))
            self.notice.emit("Motion blur is on" if moving else
                             "Motion blur is on. It shows once position, scale or rotation have keyframes")

    def toggle_motion_blur(self):
        layer = self._document.layer
        self.set_motion_blur(not (layer and layer.motion_blur))

    def _blend_section(self) -> Section:
        section = Section("Blending")
        self.blend_box = QComboBox()
        for key, name in BLENDS:
            self.blend_box.addItem(name, key)
        self.blend_box.setMaxVisibleItems(len(BLENDS))
        self.blend_box.setToolTip("How this layer mixes with the layers below it")
        self.blend_box.setFocusPolicy(Qt.NoFocus)
        self.blend_box.activated.connect(
            lambda index: self._document.set_values("Blend mode", blend=self.blend_box.itemData(index)))
        section.row("Mode", self.blend_box)
        return section

    def _crop_section(self) -> Section:
        section = Section("Crop")
        for label, first, second in (("Left, right", "crop_left", "crop_right"), ("Top, bottom", "crop_top", "crop_bottom")):
            boxes = [self._number(key, "Crop", 0, 99, " %") for key in (first, second)]
            self._animated(section, DragLabel(label, *boxes, speed=0.25), first, second)
        return section

    def _sound_section(self) -> Section:
        section = Section("Sound")
        volume = self._number("volume", "Volume", 0, 400, " %", 0, 5)
        self._animated(section, DragLabel("Volume", volume), "volume")
        return section

    def _text_section(self) -> Section:
        section = Section("Text")
        self.text_box = TextEdit()
        self.text_box.setFixedHeight(64)
        self.text_box.setTabChangesFocus(True)
        self.text_box.setPlaceholderText("Type your text")
        self.text_box.textChanged.connect(self._on_text)
        section.wide(self.text_box)
        self.font_box = QComboBox()
        self.font_box.setMaxVisibleItems(16)
        self.font_box.setFocusPolicy(Qt.NoFocus)
        own = load_fonts()
        for name in own:
            self._add_font(name)
        self.font_box.insertSeparator(len(own))
        for name in QFontDatabase.families():
            if name not in own and not name.startswith("@") and QFontDatabase.isSmoothlyScalable(name) \
                    and not QFontDatabase.isPrivateFamily(name):
                self._add_font(name)
        self.font_box.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.font_box.view().setMinimumWidth(300)
        self.font_box.activated.connect(lambda index: self._style("Font", font=self.font_box.itemData(index)))
        self.font_box.setToolTip("The first 40 come with the app, then those installed on this PC")
        section.row("Font", self.font_box)
        size = self._style_number("size", "Text size", 4, 2000, " px", 0, 2)
        section.row(DragLabel("Size", size), size)
        self.color_button, self.outline_button = ColorButton(), ColorButton()
        self.color_button.clicked.connect(lambda: self._pick("color", "Text color"))
        self.outline_button.clicked.connect(lambda: self._pick("outline_color", "Outline color"))
        for button in (self.color_button, self.outline_button):
            button.setFocusPolicy(Qt.NoFocus)
        section.row("Color", self.color_button)
        styles = QWidget()
        row = QHBoxLayout(styles)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        self.style_buttons = {}
        for key, name in (("bold", "Bold"), ("italic", "Italic"), ("shadow", "Shadow")):
            button = self.style_buttons[key] = QPushButton(name)
            button.setCheckable(True)
            button.setFocusPolicy(Qt.NoFocus)
            button.setMinimumWidth(30)
            button.clicked.connect(lambda on, key=key, name=name: self._style(name, **{key: on}))
            row.addWidget(button, 1)
        section.row("Style", styles)
        self.align_box = QComboBox()
        for key, name in (("left", "Left"), ("center", "Centered"), ("right", "Right")):
            self.align_box.addItem(name, key)
        self.align_box.setFocusPolicy(Qt.NoFocus)
        self.align_box.activated.connect(lambda index: self._style("Align text", align=self.align_box.itemData(index)))
        section.row("Align", self.align_box)
        outline = self._style_number("outline", "Outline", 0, 200, " px", 0, 1)
        section.row(DragLabel("Outline", outline, speed=0.25), outline, self.outline_button)
        spacing = self._style_number("spacing", "Letter spacing", -50, 500, " %", 0, 1)
        leading = self._style_number("leading", "Line height", 0.3, 4, "x", 2, 0.05)
        section.row(DragLabel("Spacing", spacing, speed=0.5), spacing, leading)
        spacing.setToolTip("Room between letters")
        leading.setToolTip("Height of a line")
        return section

    def _motion_section(self) -> Section:
        """How text comes and goes."""
        section, self.motion_boxes = Section("Text Animation"), {}
        for key, label, options, tip in (
                ("appear", "Appear", TEXT_MOVES, "How the text comes when its clip begins"),
                ("vanish", "Disappear", TEXT_MOVES, "How the text goes when its clip ends"),
                ("piece", "Moves by", TEXT_PIECES, "What moves by itself"),
                ("order", "Order", TEXT_ORDERS, "Which one is first")):
            box = self.motion_boxes[key] = QComboBox()
            for value, name in options:
                box.addItem(name, value)
            box.setMaxVisibleItems(len(options))
            box.setToolTip(tip)
            box.setAccessibleName(label)
            box.setFocusPolicy(Qt.NoFocus)
            box.activated.connect(lambda index, key=key, label=label, box=box: self._style(
                label, **{key: box.itemData(index)}))
            section.row(label, box)
        come = self._style_number("appear_s", "Seconds to appear", 0.01, 600, " s", 2, 0.1)
        go = self._style_number("vanish_s", "Seconds to disappear", 0.01, 600, " s", 2, 0.1)
        section.row(DragLabel("In, out", come, go, speed=0.01), come, go)
        come.setToolTip("How long it takes until all of the text is there")
        go.setToolTip("How long it takes until all of the text is gone")
        overlap = self._style_number("overlap", "Overlap", 0, 100, " %", 0, 5)
        travel = self._style_number("travel", "Way", 0, 1000, " %", 0, 5)
        section.row(DragLabel("Overlap, way", overlap, travel), overlap, travel)
        overlap.setToolTip("0 % moves one piece after the other, 100 % all together")
        travel.setToolTip("How far the pieces slide, in percent of the text size")
        return section

    def _add_font(self, name: str):
        self.font_box.addItem(name, name)
        font = QFont(name)
        font.setPointSize(12)
        self.font_box.setItemData(self.font_box.count() - 1, font, Qt.FontRole)

    # --- changing ---

    def _values(self, key: str, value: float, now: Layer) -> dict[str, float]:
        values = {key: value}
        if key in ("scale_x", "scale_y") and self._document.layer.even and not now.even:  # selected together with one that is
            other = "scale_y" if key == "scale_x" else "scale_x"
            before = getattr(now, key)
            values[other] = getattr(now, other) * value / before if abs(before) > 1e-6 else value
        for one, two in (("crop_left", "crop_right"), ("crop_top", "crop_bottom")):
            if key in (one, two):  # always leave something
                values[key] = min(value, 99 - getattr(now, two if key == one else one))
        return values

    def keep_proportions(self, on: bool):
        now = self._document.now()
        self._document.change_layers("Keep proportions" if on else "Scale width and height separately", lambda layer: (
            layer.evened(now) if on else layer.change(even=False)) if layer.has_picture else layer)

    def _style(self, label: str, merge: str = "", **values):
        layers = [layer for layer in self._document.selected if layer.text]
        self._document.change_layers(label, lambda layer: with_style(layer, **values), merge, layers)

    def _on_text(self):
        layer = self._document.layer
        if layer and layer.text and self.text_box.toPlainText() != layer.text.text:
            text = self.text_box.toPlainText()
            self._document.change_layers("Type text", lambda old: with_style(old, text=text), "typing", [layer])

    def _pick(self, key: str, title: str):
        layer = self._document.layer
        color = QColorDialog.getColor(QColor(getattr(layer.text, key)), self, title)
        if color.isValid():
            self._style(title, **{key: color.name()})

    def place(self, how: str):
        project = self._document.project

        def change(old: Layer) -> Layer:
            layer = shown(project, old, self._document.now())
            if how in ("center", "reset") and old.kind in ("camera", "light"):
                return self._put(old, x=0.0, y=0.0, **({"rotation": 0.0, "turn_x": 0.0, "turn_y": 0.0} if how == "reset" else {}))
            if how == "center":
                return self._put(old, x=0.0, y=0.0)
            if how == "reset":
                return self._put(old, x=0.0, y=0.0, scale_x=100.0, scale_y=100.0, rotation=0.0, opacity=100.0, **(
                    dict.fromkeys(("z", "turn_x", "turn_y", "anchor_x", "anchor_y", "anchor_z"), 0.0) if old.in_space else {}))
            turned = round(layer.rotation / 90) % 2
            width, height = (layer.height, layer.width) if turned else (layer.width, layer.height)
            ratios = project.width / max(width, 1), project.height / max(height, 1)
            scale = round((min if how == "fit" else max)(ratios) * 100, 2)
            return self._put(old, x=0.0, y=0.0, scale_x=scale, scale_y=scale)
        self._document.change_layers(how.capitalize(), change)

    def start_typing(self):
        self.text_box.setFocus()
        self.text_box.selectAll()

    # --- showing ---

    def refresh(self):
        layer = self._document.layer
        for section in (self.text, self.motion):
            section.setVisible(bool(layer and layer.text))
        for section in (self.transform, self.linking):
            section.setVisible(bool(layer and layer.has_picture))
        self.blending.setVisible(bool(layer and layer.drawn))
        self.crop.setVisible(bool(layer and layer.drawn and not layer.text and layer.kind != "model"))
        self.space.refresh(layer)
        self.sound.setVisible(bool(layer and layer.has_sound))
        if self.speed:
            self.speed.setVisible(bool(layer and not layer.endless))
        if not layer:
            self.blurring.hide()
            self.name.setText("Nothing selected")
            self.facts.setText("Click a layer on the timeline or in the preview.")
            return
        count = len(self._document.selection)
        name = " ".join(layer.text.text.split()) or "Empty text" if layer.text else layer.name
        self.name.setText(self.name.fontMetrics().elidedText(name, Qt.ElideRight, max(120, self.width() - 24)))
        self.name.setToolTip(name)
        self._more = f"Changes go to all {count} selected layers" if count > 1 else ""
        self._show_numbers(layer)
        self.linking.refresh(layer)
        self.blurring.setVisible(layer.drawn and layer.kind != "adjust")
        self.blur_check.setChecked(layer.motion_blur)
        self.blend_box.setCurrentIndex(self.blend_box.findData(layer.blend))
        if layer.text:
            self._show_text(layer.text)

    def _show_numbers(self, layer: Layer):
        looks = layer.kind in ("camera", "light")  # they have no size
        for name in ("scale_x", "opacity"):
            self.space._show_row(name, not looks)
        now = super()._show_numbers(layer)
        self.link.setVisible(not looks)
        for key in ("fit", "fill"):
            self.buttons[key].setVisible(not looks)
        self.link.setChecked(layer.even)
        self.link.setEnabled("scale_x" not in layer.linked_names)
        self._boxes["scale_y"].setVisible(not layer.even and not looks)
        self._boxes["scale_x"].setPrefix("" if layer.even else "W ")
        if layer.link:
            time, _ = self._moment(layer)
            now = shown(self._document.project, layer, layer.time_of(time), real=True)
        facts = [self._more] if self._more else []
        if layer.has_picture:
            facts.insert(0, "Its effects change everything below it. Layers linked to it move along" if layer.kind == "adjust" else
                         "It sees all layers with 3D ticked. Drag in the preview to fly around, with Shift to slide, turn the wheel to get closer"
                         if layer.kind == "camera" else
                         "It shines on models and on all layers with 3D ticked" if layer.kind == "light" else
                         "Several layers as one. Double-click it on the timeline to open it" if layer.kind == "comp" else
                         f"{abs(now.width * now.scale_x / 100):.0f} x "
                            f"{abs(now.height * now.scale_y / 100):.0f} px in the picture")
        self.facts.setText(". ".join(facts))
        self.facts.setVisible(bool(facts))

    def _show_text(self, style: TextStyle):
        if self.text_box.toPlainText() != style.text:
            self.text_box.blockSignals(True)
            self.text_box.setPlainText(style.text)
            self.text_box.blockSignals(False)
        for key, box in self._style_boxes.items():
            box.show_value(getattr(style, key))
        index = self.font_box.findData(style.font)
        self.font_box.setCurrentIndex(index)
        if index < 0:
            self.font_box.setPlaceholderText(f"{style.font} (not on this PC)")
        self.color_button.show_color(QColor(style.color))
        self.outline_button.show_color(QColor(style.outline_color))
        for key, button in self.style_buttons.items():
            button.setChecked(getattr(style, key))
        self.align_box.setCurrentIndex(self.align_box.findData(style.align))
        for key, box in self.motion_boxes.items():
            box.setCurrentIndex(box.findData(getattr(style, key)))
        moves = {style.appear, style.vanish} - {""}
        for key, used in (("piece", moves), ("order", moves), ("appear_s", style.appear), ("vanish_s", style.vanish),
                          ("overlap", moves - {"type"}), ("travel", moves & {"up", "down", "left", "right"})):
            (self.motion_boxes.get(key) or self._style_boxes[key]).setEnabled(bool(used))
