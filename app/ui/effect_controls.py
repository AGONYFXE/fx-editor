"""The effects of the selected layer, and all their settings. A click on the
stopwatch of a number gives it keyframes, like in After Effects."""
import dataclasses
import random

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox, QColorDialog, QComboBox, QGridLayout, QHBoxLayout, QInputDialog, QLabel, QMenu, QMessageBox, QPushButton, QSizePolicy,
    QVBoxLayout, QWidget)

from app.effects.library import GROUPS, KINDS, make
from app.effects.model import MAX_EFFECTS, Effect, Key, Param, shaped, toggled
from app.effects.placing import exchanged, placed
from app.effects.presets import PRESET_GROUPS, PRESETS, Preset, matching, presets_of
from app.effects.shapes import MASKS, SHAPES, Mesh, Outline, box, standard
from app.engine.player import Player
from app.project.custom_presets import GROUP, CustomPresets
from app.project.document import Document
from app.project.links import to_project, to_source
from app.project.model import Layer
from app.ui.icons import IconButton
from app.ui.key_line import KeyLine, current_key
from app.ui.liquify import BrushPanel, LiquifyTool
from app.ui.masks import MaskTool
from app.ui.number_box import DragLabel, NumberBox
from app.ui.preset_dialog import PresetDialog
from app.ui.settings_dialog import ColorButton
from app.ui.value_slider import ValueSlider


class NumberRow:
    """Stopwatch, name, slider and box; below them the keyframe buttons."""

    def __init__(self, owner: "EffectControls", effect_id: int, param: Param, grid: QGridLayout, row: int):
        self.param = param
        self.watch = IconButton("stopwatch", "Animate with keyframes", checkable=True)
        low, high = param.slider
        self.box = NumberBox(param.low, param.high, param.suffix, param.decimals, 10 ** -param.decimals if high - low < 20 else 1)
        self.box.setAccessibleName(param.name)
        self.slider = ValueSlider(low, high)
        self.slider.setAccessibleName(param.name)
        self.label = DragLabel(param.name, self.box, speed=(high - low) / 300)
        if param.tip:
            for widget in (self.label, self.slider, self.box):
                widget.setToolTip(param.tip)
        self.box.changed.connect(lambda value: owner.set_number(effect_id, param, value))
        self.slider.moved.connect(lambda value: owner.set_number(effect_id, param, round(value, param.decimals)))
        self.box.done.connect(owner.finish)
        self.slider.done.connect(owner.finish)
        self.watch.clicked.connect(lambda on: owner.animate(effect_id, param, on))
        for column, widget in enumerate((self.watch, self.label, self.slider, self.box)):
            grid.addWidget(widget, row, column)
        if param.key == "seed":  # dragging makes no sense here, throwing the dice does
            self.slider.hide()
            self.dice = QPushButton("New")
            self.dice.setFocusPolicy(Qt.NoFocus)
            self.dice.setToolTip("Another random pattern")
            self.dice.clicked.connect(lambda: owner.new_seed(effect_id, param))
            grid.addWidget(self.dice, row, 2)
        self.keys = KeyLine()
        self.back, self.here, self.next, self.ease = self.keys.back, self.keys.here, self.keys.next, self.keys.ease
        self.keys.go.connect(lambda way: owner.go(effect_id, param, way))
        self.keys.toggled.connect(lambda: owner.toggle_key(effect_id, param))
        self.keys.shaped.connect(lambda shape: owner.set_ease(effect_id, param, shape))
        grid.addWidget(self.keys, row + 1, 2, 1, 2)

    def show_value(self, effect: Effect, time: float, reach: float):
        keys, value = effect.keys(self.param.key), effect.at(self.param.key, time)
        self.box.show_value(value)
        self.slider.show_value(value)
        self.watch.setChecked(bool(keys))
        self.keys.show_keys(keys, time, reach)


class ShapeRow:
    """The outline of a mask or the mesh of Liquify: it is changed in the preview, but has keyframes like a number."""

    def __init__(self, owner: "EffectControls", effect_id: int, param: Param, grid: QGridLayout, row: int):
        self.param = param
        self.watch = IconButton("stopwatch", "Animate with keyframes", checkable=True)
        self.watch.clicked.connect(lambda on: owner.animate(effect_id, param, on))
        label = QLabel(param.name)
        label.setToolTip(param.tip)
        self.text = QLabel(objectName="dim")
        self.button = QPushButton("Shape" if param.kind == "path" else "Clear")
        self.button.setFocusPolicy(Qt.NoFocus)
        if param.kind == "path":
            menu = QMenu(self.button)
            for key, name in (*MASKS, ("full", "Whole Layer")):
                menu.addAction(name, lambda key=key: owner.use_shape(effect_id, key))
            self.button.setMenu(menu)
            self.button.setToolTip("Begin again with another shape")
        else:
            self.button.setToolTip("Takes back everything that was painted")
            self.button.clicked.connect(lambda: owner.put_shape(effect_id, param.key, Mesh(), "Clear distortion"))
        for column, widget in enumerate((self.watch, label, self.text, self.button)):
            grid.addWidget(widget, row, column)
        self.keys = KeyLine()
        self.keys.go.connect(lambda way: owner.go(effect_id, param, way))
        self.keys.toggled.connect(lambda: owner.toggle_key(effect_id, param))
        self.keys.shaped.connect(lambda shape: owner.set_ease(effect_id, param, shape))
        grid.addWidget(self.keys, row + 1, 2, 1, 2)

    def show_value(self, effect: Effect, time: float, reach: float):
        keys = effect.keys(self.param.key)
        self.text.setText(str(effect.at(self.param.key, time)))
        self.watch.setChecked(bool(keys))
        self.keys.show_keys(keys, time, reach)


class TitleBar(QWidget):
    clicked = Signal()

    def __init__(self):
        super().__init__(objectName="effectTitle")
        self.setAttribute(Qt.WA_StyledBackground)  # or its colors would not be drawn

    def mousePressEvent(self, event):
        self.clicked.emit()


class ChoiceRow:
    def __init__(self, owner, effect_id: int, param: Param, grid: QGridLayout, row: int):
        self.param = param
        if param.kind == "check":
            self.widget = QCheckBox(param.name)
            self.widget.clicked.connect(lambda on: owner.set_value(effect_id, param, on))
        elif param.kind == "color":
            self.widget = ColorButton()
            self.widget.clicked.connect(lambda: owner.pick_color(effect_id, param))
        else:
            self.widget = QComboBox()
            for key, name in param.options:
                self.widget.addItem(name, key)
            self.widget.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            self.widget.activated.connect(lambda index: owner.set_value(effect_id, param, self.widget.itemData(index)))
        self.widget.setFocusPolicy(Qt.NoFocus)
        self.widget.setAccessibleName(param.name)
        if param.kind != "check":
            grid.addWidget(QLabel(param.name), row, 1)
        if param.key == "color" and owner.keys_out(effect_id):
            self.dropper = IconButton("eyedropper", "Eyedropper: click here, then the color in the preview (Esc cancels)", checkable=True)
            self.dropper.setAccessibleName(f"{param.name} eyedropper")
            self.dropper.clicked.connect(lambda on: owner.use_dropper(effect_id if on else 0))
            line = QHBoxLayout()
            line.setSpacing(5)
            line.addWidget(self.widget)
            line.addWidget(self.dropper)
            line.addStretch()
            grid.addLayout(line, row, 2, 1, 2)
        else:
            grid.addWidget(self.widget, row, 2, 1, 2)
        if param.tip:
            self.widget.setToolTip(param.tip)

    def show_value(self, effect: Effect, time: float, reach: float):
        value = effect.raw(self.param.key)
        if self.param.kind == "check":
            self.widget.setChecked(value)
        elif self.param.kind == "color":
            self.widget.show_color(QColor(value))
        else:
            self.widget.setCurrentIndex(self.widget.findData(value))


class EffectCard(QWidget):
    """One effect: a title with buttons, and its settings."""

    def __init__(self, owner: "EffectControls", effect: Effect, is_open: bool, title_text: str):
        super().__init__()
        self.id, kind = effect.id, KINDS[effect.kind]
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 4)
        layout.setSpacing(3)
        self.title = title = TitleBar()
        self.is_mask = effect.kind == "mask"
        title.setAttribute(Qt.WA_StyledBackground)
        line = QHBoxLayout(title)
        line.setContentsMargins(2, 1, 2, 1)
        line.setSpacing(1)
        self.fold = IconButton("open" if is_open else "closed", "Show or hide the settings")
        self.on = QCheckBox()
        self.on.setFocusPolicy(Qt.NoFocus)
        self.on.setToolTip("Effect on or off")
        self.on.setAccessibleName(f"{title_text} on")
        name = QLabel(title_text, objectName="strong")
        name.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        name.setToolTip(kind.tip)
        self.up = IconButton("up", "Apply earlier")
        self.down = IconButton("down", "Apply later")
        self.reset = IconButton("reset", "Back to the standard settings")
        self.copy = IconButton("copy", "Copy only this effect. Then select another clip and paste")
        self.remove = IconButton("trash", "Remove this effect")
        for widget in (self.fold, self.on, name, self.up, self.down, self.reset, self.copy, self.remove):
            line.addWidget(widget, 1 if widget is name else 0)
        if self.is_mask:
            name.setToolTip("Click to select it in the preview. Then drag its points, its frame or the whole mask")
            title.clicked.connect(lambda: owner.masks.choose(self.id))
            mark = QLabel()
            mark.setFixedSize(9, 9)
            mark.setStyleSheet(f"background: {owner.masks.color(effect.id).name()}; border: 1px solid black;")
            line.insertSpacing(2, 4)
            line.insertWidget(3, mark)
            line.insertSpacing(4, 4)
        layout.addWidget(title)
        self.brush = BrushPanel(owner.liquify, effect.id) if effect.kind == "liquify" else None
        self.body = QWidget()
        grid = QGridLayout(self.body)
        grid.setContentsMargins(2, 0, 0, 4)
        grid.setHorizontalSpacing(5)
        grid.setVerticalSpacing(2)
        grid.setColumnStretch(2, 1)
        self.rows, row, group = {}, 0, ""
        if self.brush:
            grid.addWidget(self.brush, 0, 0, 1, 4)
            row = 1
        if kind.hint:
            hint = QLabel(kind.hint, objectName="dim", wordWrap=True)
            grid.addWidget(hint, 0, 0, 1, 4)
            row = 1
        self.preset = None
        if presets_of(effect.kind):
            self.preset = QComboBox()
            self.preset.setPlaceholderText("Your own settings")
            for preset in presets_of(effect.kind):
                self.preset.addItem(preset.name, preset)
                self.preset.setItemData(self.preset.count() - 1, preset.tip, Qt.ToolTipRole)
            self.preset.setMaxVisibleItems(20)
            self.preset.setFocusPolicy(Qt.NoFocus)
            self.preset.setAccessibleName(f"{kind.name} preset")
            self.preset.setToolTip("Ready-made settings. Change whatever you like afterward")
            self.preset.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            self.preset.activated.connect(lambda index: owner.use_preset(effect.id, self.preset.itemData(index)))
            grid.addWidget(QLabel("Preset", objectName="strong"), row, 1)
            grid.addWidget(self.preset, row, 2, 1, 2)
            row += 1
        for param in kind.params:
            if param.group != group:
                group = param.group
                if group:
                    grid.addWidget(QLabel(group, objectName="heading"), row, 0, 1, 4)
                    row += 1
            self.rows[param.key] = (NumberRow if param.kind == "number" else ShapeRow if param.kind in SHAPES else ChoiceRow)(owner, effect.id, param, grid, row)
            row += 2  # one for the keyframe buttons
        self.body.setVisible(is_open)
        layout.addWidget(self.body)
        self.fold.clicked.connect(lambda: owner.fold(self))
        self.on.clicked.connect(lambda on: owner.switch(self.id, on))
        self.up.clicked.connect(lambda: owner.reorder(self.id, -1))
        self.down.clicked.connect(lambda: owner.reorder(self.id, 1))
        self.reset.clicked.connect(lambda: owner.reset(self.id))
        self.copy.clicked.connect(lambda: owner.copy(self.id))
        self.remove.clicked.connect(lambda: owner.remove(self.id))


class EffectControls(QWidget):
    notice = Signal(str)
    wanted = Signal()  # an effect was added: this should be in sight
    points_changed = Signal()  # the centers that the preview shows
    dropper_changed = Signal()

    def __init__(self, document: Document, player: Player, parent=None):
        super().__init__(parent)
        self._document, self._player = document, player
        self.custom = CustomPresets()
        self.masks, self.liquify = MaskTool(self), LiquifyTool(self)  # what the preview does with the mouse
        self.masks.began.connect(self.liquify.stop)
        self.liquify.began.connect(lambda: self.masks.pen and self.masks.set_pen(False))
        self.masks.changed.connect(self._show_chosen)
        self._shape = None
        self._closed: set[tuple[int, int]] = set()  # layer, effect
        self._copied: tuple[Effect, ...] = ()
        self._copied_from: Layer | None = None
        self.dropper: tuple[int, int] | None = None  # layer and effect that wait for a color from the preview
        self.cards: list[EffectCard] = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        self.add_button = QPushButton("Add Effect")
        self.add_button.setFocusPolicy(Qt.NoFocus)
        menu = QMenu(self)
        self.fill_menu(menu)
        self.add_button.setMenu(menu)
        self.preset_button = QPushButton("Presets")
        self.preset_button.setFocusPolicy(Qt.NoFocus)
        self.preset_button.setToolTip("Ready-made looks from one or more effects")
        self.preset_button.setMenu(self.fill_presets(QMenu(self)))
        buttons = QHBoxLayout()
        buttons.setSpacing(6)
        buttons.addWidget(self.add_button, 1)
        buttons.addWidget(self.preset_button, 1)
        layout.addLayout(buttons)
        self.copy_button = QPushButton("Copy All")
        self.copy_button.setToolTip("Copy all effects of this clip, with their settings and keyframes")
        self.paste_button = QPushButton("Paste")
        self.replace_button = QPushButton("Replace")
        buttons = QHBoxLayout()
        buttons.setSpacing(6)
        for button, handler in ((self.copy_button, lambda: self.copy()), (self.paste_button, lambda: self.paste()),
                                (self.replace_button, lambda: self.paste(True))):
            button.setFocusPolicy(Qt.NoFocus)
            button.setMinimumWidth(30)
            button.clicked.connect(handler)
            buttons.addWidget(button, 1)
        layout.addLayout(buttons)
        line = QHBoxLayout()
        line.setSpacing(3)
        line.addWidget(QLabel("Add Mask"))
        self.mask_buttons = {}
        for key, name in MASKS:
            button = self.mask_buttons[key] = IconButton(f"mask_{key}", f"{name} mask: crops the clip. Drag it in the preview")
            button.clicked.connect(lambda _=False, key=key: self.add_mask(key))
        pen = self.mask_buttons["pen"] = IconButton("pen", "Pen Tool: click around something to cut it out", checkable=True)
        pen.clicked.connect(self.use_pen)
        for button in self.mask_buttons.values():
            line.addWidget(button)
        line.addStretch()
        layout.addLayout(line)
        self.save_button = QPushButton("Save as Custom Preset...")
        self.save_button.setToolTip("Choose effects of this clip and keep them under Custom Presets, for all projects")
        self.save_button.setFocusPolicy(Qt.NoFocus)
        self.save_button.clicked.connect(self.save_preset)
        layout.addWidget(self.save_button)
        self.hint = QLabel(objectName="dim", wordWrap=True)
        layout.addWidget(self.hint)
        self._stack = QVBoxLayout()
        self._stack.setSpacing(6)
        layout.addLayout(self._stack)
        document.changed.connect(self.refresh)
        document.selection_changed.connect(self.refresh)
        player.position_changed.connect(self._on_position)
        self.refresh()

    def fill_menu(self, menu: QMenu):
        """The whole library, by group."""
        self._add_custom(menu)
        for group in GROUPS:
            part = menu.addMenu(group)
            part.setToolTipsVisible(True)
            if group == "Mask":
                self.fill_masks(part)
                continue
            for kind in KINDS.values():
                if kind.group == group:
                    action = part.addAction(kind.name)
                    action.setToolTip(kind.tip)
                    action.triggered.connect(lambda _=False, key=kind.key: self.add(key))

    def fill_masks(self, menu: QMenu) -> dict:
        """Gives the actions by name, for their keys."""
        actions = {f"mask_{key}": menu.addAction(f"{name} Mask", lambda key=key: self.add_mask(key)) for key, name in MASKS}
        actions["pen"] = menu.addAction("Pen Tool", lambda: self.use_pen(not self.masks.pen))
        return actions

    def _add_custom(self, menu: QMenu):
        part = menu.addMenu(GROUP)
        part.setToolTipsVisible(True)
        part.aboutToShow.connect(lambda: self.fill_custom(part))
        menu.addSeparator()

    def fill_custom(self, menu: QMenu):
        """The user's own."""
        menu.clear()
        presets = self.custom.all()
        for preset in presets:
            action = menu.addAction(preset.name.replace("&", "&&"), lambda preset=preset: self.add_preset(preset))
            action.setToolTip(preset.tip)
        if not presets:
            menu.addAction("Nothing saved yet").setEnabled(False)
        menu.addSeparator()
        menu.addAction("Save Effects of This Clip...", self.save_preset).setEnabled(bool(self.layer and self.layer.effects))
        if presets:
            for title, handler in (("Rename", self.rename_preset), ("Delete", self.delete_preset)):
                part = menu.addMenu(title)
                for preset in presets:
                    part.addAction(preset.name.replace("&", "&&") + "...", lambda name=preset.name, handler=handler: handler(name))

    def save_preset(self):
        layer = self.layer
        if not layer or not layer.effects:
            self.notice.emit("Select a clip with effects first")
            return
        dialog = PresetDialog(layer.effects, self.custom.named, self.window())
        if dialog.exec() and dialog.chosen and dialog.name:
            self._tell(self.custom.save(dialog.name, layer, dialog.chosen, self._document.project.frame),
                       f"Saved {dialog.name}. It is under Add Effect > {GROUP}")

    def rename_preset(self, name: str):
        new, accepted = QInputDialog.getText(self.window(), "Rename Preset", "New name:", text=name)
        new = new.strip()[:60]
        if not accepted or not new or new == name:
            return
        if self.custom.named(new) not in ("", name):
            self.notice.emit(f"There is already a preset called {new}")
            return
        self._tell(self.custom.rename(name, new), f"{name} is now called {new}")

    def delete_preset(self, name: str):
        answer = QMessageBox.question(self.window(), "Delete Preset", f"Delete the preset {name}? This can't be undone.\n"
                                      "Clips that use it keep their effects.", QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if answer == QMessageBox.Yes:
            self._tell(self.custom.delete(name), f"Deleted {name}")

    def _tell(self, worked: bool, text: str):
        self.notice.emit(text if worked else "The preset could not be saved. The log says why")

    def fill_presets(self, menu: QMenu) -> QMenu:
        self._add_custom(menu)
        for group in PRESET_GROUPS:
            part = menu.addMenu(group)
            part.setToolTipsVisible(True)
            for preset in PRESETS:
                if preset.group == group:
                    action = part.addAction(preset.name)
                    action.setToolTip(preset.tip)
                    action.triggered.connect(lambda _=False, preset=preset: self.add_preset(preset))
        return menu

    # --- the layer and the moment ---

    @property
    def layer(self) -> Layer | None:
        layer = self._document.layer
        return layer if layer and layer.has_picture else None

    def _moment(self, layer: Layer) -> tuple[float, float]:
        """The playhead in the original file, inside the clip, and how close is the same."""
        return layer.moment(self._player.position, self._document.project.frame)

    def _edit(self, label: str, effect_id: int, change, merge: str = ""):
        layer = self.layer
        if layer:
            effects = tuple(change(effect) if effect.id == effect_id else effect for effect in layer.effects)
            self._document.change_layers(label, lambda old: old.change(effects=effects), merge, [layer])

    def _effect(self, effect_id: int) -> Effect | None:
        return next((effect for effect in self.layer.effects if effect.id == effect_id), None) if self.layer else None

    def finish(self):
        self._document.end_merge()

    # --- masks and Liquify: what their tools in the preview need ---

    def now(self, effect: Effect, key: str):
        """A setting at the playhead."""
        return effect.at(key, self._moment(self.layer)[0])

    def pause(self):
        self._player.pause()

    def select(self, layer_id: int):
        if self._document.selection != (layer_id,):
            self._document.select([layer_id])

    def put_shape(self, effect_id: int, key: str, value: Outline | Mesh, label: str, merge: str = ""):
        """In its keyframe at the playhead, if it has keyframes."""
        time, reach = self._moment(self.layer)
        self._edit(label, effect_id, lambda effect: effect.put(key, time, value, reach), merge)

    def set_by_name(self, effect_id: int, key: str, value):
        self.set_value(effect_id, KINDS[self._effect(effect_id).kind].param(key), value)

    def use_shape(self, effect_id: int, shape: str):
        layer = self.layer
        self.put_shape(effect_id, "path", box(1.0, 1.0) if shape == "full" else standard(shape, *self._size(layer)), "Mask shape")
        self.masks.choose(effect_id)

    def _size(self, layer: Layer) -> tuple[float, float]:
        project = self._document.project
        return (project.width, project.height) if layer.kind == "model" else (layer.width, layer.height)

    def use_pen(self, on: bool = True):
        self.masks.set_pen(on)

    def add_mask(self, shape: str):
        """A square, circle or rectangle in the middle of the selected clips."""
        self.masks.pen and self.masks.set_pen(False)
        layers = [layer for layer in self._document.selected if layer.drawn]
        if not layers:
            self.notice.emit("Select a video, picture or text on the timeline first")
        elif self._with_mask(layers, lambda layer: standard(shape, *self._size(layer))):
            self.notice.emit("Drag the mask in the preview: its corners to reshape it, the frame around it to resize it")

    def add_outline(self, outline: Outline):
        """What the pen has drawn, for the selected clip."""
        if self.layer and self._with_mask([self.layer], lambda _: outline):
            self.notice.emit("The mask is in the Effects tab now: feather, invert and more")

    def _with_mask(self, layers: list[Layer], outline_for) -> bool:
        if any(len(layer.effects) >= MAX_EFFECTS for layer in layers):
            self.notice.emit(f"A layer can have up to {MAX_EFFECTS} effects")
            return False

        def change(layer: Layer) -> Layer:
            """Masks come first, like in After Effects, so that the other effects see what is left."""
            effects = layer.effects
            free = max((effect.id for effect in effects), default=0) + 1
            place = max((i for i, effect in enumerate(effects, 1) if effect.kind == "mask"), default=0)
            return layer.change(effects=(*effects[:place], make("mask", free).with_value("path", outline_for(layer)), *effects[place:]))
        self.liquify.stop()
        self._document.change_layers("Add mask", change, layers=layers)
        self.masks.choose(max(effect.id for effect in self.layer.effects) if self.layer else 0)
        self.wanted.emit()
        return True

    def _show_chosen(self):
        self.mask_buttons["pen"].setChecked(self.masks.pen)
        for card in self.cards:
            chosen = card.is_mask and card.id == self.masks.chosen
            if card.title.property("chosen") != chosen:
                card.title.setProperty("chosen", chosen)
                card.title.style().unpolish(card.title)
                card.title.style().polish(card.title)

    # --- the stack ---

    def _give(self, label: str, new, replace: bool = False) -> bool:
        """new(first free number, layer) gives effects for each selected layer."""
        layers = [layer for layer in self._document.selected if layer.has_picture]
        if not layers:
            self.notice.emit("Select a video, picture or text on the timeline first")
            return False

        def change(layer: Layer) -> Layer:
            free = max((effect.id for effect in layer.effects), default=0) + 1
            return layer.change(effects=(*(() if replace else layer.effects), *new(free, layer)))
        if any(len(change(layer).effects) > MAX_EFFECTS for layer in layers):
            self.notice.emit(f"A layer can have up to {MAX_EFFECTS} effects")
            return False
        self._document.change_layers(label, change, layers=layers)
        self.wanted.emit()
        return True

    def add(self, kind: str):
        if self._give(f"Add {KINDS[kind].name}", lambda free, _: (make(kind, free),)):
            self.notice.emit(f"Added {KINDS[kind].name}")
            if kind == "liquify" and self.layer:
                self.liquify.start(self.layer.effects[-1].id, "warp")

    def add_preset(self, preset: Preset):
        if self._give(f"Add {preset.name}", lambda free, layer: placed(preset, layer, free, self._player.position)):
            self.notice.emit(f"Added {preset.name}. Change its settings below")

    def use_preset(self, effect_id: int, preset: Preset):
        """Other settings for an effect that is there already."""
        layer = self.layer
        if not layer:
            return
        effects = exchanged(layer, effect_id, preset, self._player.position)
        if len(effects) > MAX_EFFECTS:
            self.notice.emit(f"A layer can have up to {MAX_EFFECTS} effects")
            self.refresh()
            return
        self._document.change_layers(preset.name, lambda old: old.change(effects=effects), layers=[layer])

    def whip_at_cut(self):
        """The cut next to the playhead gets a whip: the one clip leaves, the other arrives."""
        project, now = self._document.project, self._player.position
        clips = [layer for layer in project.layers if layer.has_picture and layer.visible and layer.kind != "adjust"]
        chosen = {layer.id for layer in self._document.selected}
        cuts = [(one, two) for one in clips for two in clips
                if one is not two and abs(one.end - two.start) < project.frame / 2
                and (not chosen or chosen & {one.id, two.id})]
        if not cuts:
            self.notice.emit("There is no cut here. Put two clips right after each other first")
            return
        one, two = min(cuts, key=lambda pair: abs(pair[1].start - now))

        def change(layer: Layer) -> Layer:
            side, other = ("at_end", "at_start") if layer.id == one.id else ("at_start", "at_end")
            if any(effect.kind == "whip" for effect in layer.effects):
                return layer.change(effects=tuple(
                    effect.with_value(side, True).change(on=True) if effect.kind == "whip" else effect
                    for effect in layer.effects))
            free = max((effect.id for effect in layer.effects), default=0) + 1
            return layer.change(effects=(*layer.effects, make("whip", free).with_value(other, False)))
        if any(len(change(layer).effects) > MAX_EFFECTS for layer in (one, two)):
            self.notice.emit(f"A layer can have up to {MAX_EFFECTS} effects")
            return
        self._document.change_layers("Whip transition", change, layers=[one, two])
        self.notice.emit("Added a whip transition at the cut")

    def copy(self, effect_id: int | None = None):
        """All effects of the layer, or one."""
        effects = tuple(one for one in self.layer.effects if effect_id in (None, one.id)) if self.layer else ()
        if not effects:
            self.notice.emit("The selected layer has no effects" if self.layer else "Select a clip with effects first")
            return
        self._copied, self._copied_from = effects, self.layer
        self._show_copied()
        self.notice.emit(f"Copied {self._copied_names()}. Select one or more other clips and paste")

    def _copied_names(self) -> str:
        return KINDS[self._copied[0].kind].name if len(self._copied) == 1 else f"{len(self._copied)} effects"

    def paste(self, replace: bool = False):
        """After the effects that are there, or instead of them."""
        if not self._copied:
            self.notice.emit("Copy the effects of a layer first")
            return
        source = self._copied_from

        def new(free: int, layer: Layer) -> tuple[Effect, ...]:
            # Keyframes keep their distance from the start of the clip on the timeline, also with another speed.
            def moment(time: float) -> float:
                return to_source(layer, layer.start + to_project(source, time) - source.start)
            return tuple(effect.change(id=free + i, values=tuple(
                (name, tuple(dataclasses.replace(key, time=moment(key.time)) for key in value) if isinstance(value, tuple) else value)
                for name, value in effect.values)) for i, effect in enumerate(self._copied))
        if self._give("Replace effects" if replace else "Paste effects", new, replace):
            count = sum(layer.has_picture for layer in self._document.selected)
            self.notice.emit(f"Pasted {self._copied_names()}" + (f" to {count} clips" if count > 1 else ""))

    def _show_copied(self):
        for button in (self.copy_button, self.save_button):
            button.setEnabled(bool(self.layer and self.layer.effects))
        ready = bool(self._copied and self.layer)
        self.paste_button.setEnabled(ready)
        self.replace_button.setEnabled(ready)
        what = self._copied_names() if self._copied else ""
        self.paste_button.setToolTip(f"Add to the selected clips: {what}" if what else "Copy effects first")
        self.replace_button.setToolTip(f"Remove the effects of the selected clips and give them: {what}" if what else "Copy effects first")

    def remove(self, effect_id: int):
        layer = self.layer
        if layer:
            self._document.change_layers("Remove effect", lambda old: old.change(
                effects=tuple(effect for effect in old.effects if effect.id != effect_id)), layers=[layer])

    def reorder(self, effect_id: int, way: int):
        layer = self.layer
        effects = list(layer.effects) if layer else []
        index = next((i for i, effect in enumerate(effects) if effect.id == effect_id), -1)
        if index >= 0 and 0 <= index + way < len(effects):
            effects.insert(index + way, effects.pop(index))
            self._document.change_layers("Reorder effects", lambda old: old.change(effects=tuple(effects)), layers=[layer])

    def switch(self, effect_id: int, on: bool):
        self._edit("Effect on or off", effect_id, lambda effect: effect.change(on=on))

    def reset(self, effect_id: int):
        def fresh(effect: Effect) -> Effect:
            new = make(effect.kind, effect.id).change(on=effect.on)
            return new.with_value("path", effect.raw("path")) if effect.kind == "mask" else new  # its shape was a lot of work
        self._edit("Reset effect", effect_id, fresh)

    def fold(self, card: EffectCard):
        key = self.layer.id, card.id
        self._closed ^= {key}
        card.body.setVisible(key not in self._closed)
        card.fold.set_icon("closed" if key in self._closed else "open")
        self.points_changed.emit()

    # --- settings ---

    def set_number(self, effect_id: int, param: Param, value: float):
        layer = self.layer
        if layer:
            time, reach = self._moment(layer)
            value = float(min(max(value, param.low), param.high))
            self._edit(param.name, effect_id, lambda effect: effect.put(param.key, time, value, reach),
                       f"effect {layer.id} {effect_id} {param.key}")

    def new_seed(self, effect_id: int, param: Param):
        now = self._effect(effect_id).at(param.key, self._moment(self.layer)[0])
        self.set_number(effect_id, param, float(random.choice([n for n in range(1, 1000) if n != now])))
        self.finish()

    def set_value(self, effect_id: int, param: Param, value):
        self._edit(param.name, effect_id, lambda effect: effect.with_value(param.key, value))

    def pick_color(self, effect_id: int, param: Param):
        effect = self._effect(effect_id)
        color = QColorDialog.getColor(QColor(effect.raw(param.key)), self, param.name)
        if color.isValid():
            self.set_value(effect_id, param, color.name())

    def keys_out(self, effect_id: int) -> bool:
        effect = self._effect(effect_id)
        return bool(effect and effect.kind == "key")

    def use_dropper(self, effect_id: int):
        """The next click in the preview gives this effect its color. 0: no, after all."""
        dropper = (self.layer.id, effect_id) if effect_id and self.layer else None
        if dropper and not self.layer.active(self._player.position):
            self.notice.emit("Move the playhead onto the clip first")
            dropper = None
        if dropper != self.dropper:
            self.dropper = dropper
            if dropper:
                self._player.pause()
                self.notice.emit("Click the color that should go away. The clip is shown without its key meanwhile")
            self.dropper_changed.emit()
        self._show_dropper()

    def take_color(self, color: str):
        """From the preview."""
        if self.dropper:
            effect_id = self.dropper[1]
            self.use_dropper(0)
            self._edit("Key color", effect_id, lambda effect: effect.with_value("color", color).with_value("what", "color"))
            self.notice.emit("This color is see-through now. Tolerance takes away more or less of it")

    def _show_dropper(self):
        for card in self.cards:
            if self.keys_out(card.id):
                card.rows["color"].dropper.setChecked(self.dropper == (self.layer.id, card.id))

    def animate(self, effect_id: int, param: Param, on: bool):
        layer, effect = self.layer, self._effect(effect_id)
        if effect:
            time, _ = self._moment(layer)
            value = effect.at(param.key, time)
            self.set_value(effect_id, param, (Key(time, value),) if on else value)
            if on:
                self.notice.emit("First keyframe set. Move the playhead and change the number for the next one")

    def toggle_key(self, effect_id: int, param: Param):
        layer, effect = self.layer, self._effect(effect_id)
        time, reach = self._moment(layer)
        keys = effect.keys(param.key)
        left = toggled(keys, time, reach)
        self._edit("Add keyframe" if len(left) > len(keys) else "Remove keyframe", effect_id,
                   lambda old: old.with_value(param.key, left or effect.at(param.key, time)))

    def go(self, effect_id: int, param: Param, way: int):
        layer, effect = self.layer, self._effect(effect_id)
        time, reach = self._moment(layer)
        times = [key.time for key in effect.keys(param.key) if (key.time - time) * way >= reach]
        if times:
            self._player.show_frame(layer.time_of(min(times) if way > 0 else max(times)))

    def set_ease(self, effect_id: int, param: Param, ease: str):
        time, reach = self._moment(self.layer)
        keys = self._effect(effect_id).keys(param.key)
        if keys:
            chosen = current_key(keys, time, reach)
            self.set_value(effect_id, param, tuple(
                shaped(key, ease) if key is chosen else key for key in keys))

    # --- centers, to drag in the preview ---

    def points(self) -> list[tuple[int, float, float]]:
        """Number of the effect and its place in percent of the layer."""
        layer = self.layer
        if not layer or not self.in_sight:
            return []
        time, _ = self._moment(layer)
        return [(effect.id, *(effect.at(key, time) for key in KINDS[effect.kind].point)) for effect in layer.effects
                if effect.on and KINDS[effect.kind].point and (layer.id, effect.id) not in self._closed]

    def move_point(self, effect_id: int, x: float, y: float):
        layer, effect = self.layer, self._effect(effect_id)
        if effect:
            time, reach = self._moment(layer)
            kind = KINDS[effect.kind]
            for key, value in zip(kind.point, (x, y)):
                param = kind.param(key)
                effect = effect.put(key, time, min(max(round(value, 1), param.low), param.high), reach)
            self._edit("Move center", effect_id, lambda _: effect, f"effect {layer.id} {effect_id} center")

    # --- showing ---

    def refresh(self):
        self._show_copied()
        layer = self.layer
        effects = layer.effects if layer else ()
        if self.dropper and not (layer and layer.id == self.dropper[0] and any(one.id == self.dropper[1] for one in effects)):
            self.use_dropper(0)
        shape = (layer.id if layer else 0, tuple((effect.id, effect.kind) for effect in effects))
        if shape != self._shape:
            self._shape = shape
            for card in self.cards:
                card.hide()
                self._stack.removeWidget(card)
                card.deleteLater()
            self.cards, masks = [], 0
            for effect in effects:
                masks += effect.kind == "mask"
                name = f"Mask {masks}" if effect.kind == "mask" else KINDS[effect.kind].name
                self.cards.append(EffectCard(self, effect, (layer.id, effect.id) not in self._closed, name))
            for card in self.cards:
                self._stack.addWidget(card)
        self.masks.refresh()
        self._show_chosen()
        for button in (self.add_button, self.preset_button, *(self.mask_buttons[key] for key, _ in MASKS)):
            button.setEnabled(layer is not None)
        self.hint.setVisible(not effects)
        self.hint.setText("No effects yet. They are applied from top to bottom." if layer else
                          "Select a video, picture or text to give it effects.")
        for index, (card, effect) in enumerate(zip(self.cards, effects)):
            card.on.setChecked(effect.on)
            if card.preset:
                found = matching(effect)
                card.preset.setCurrentIndex(card.preset.findText(found.name) if found else -1)
            card.up.setEnabled(index > 0)
            card.down.setEnabled(index < len(effects) - 1)
        self._show_values(True)

    def _on_position(self):
        if self.in_sight:
            self._show_values(False)

    @property
    def in_sight(self) -> bool:
        """Qt only moves a tab away when another one comes to the front."""
        return not self.visibleRegion().isEmpty()

    def on_shown(self, shown: bool):
        """Its tab came to the front or went behind another one."""
        if not shown:
            self.liquify.stop()
        self._show_values(False)
        self.points_changed.emit()

    def _show_values(self, everything: bool):
        layer = self.layer
        if not layer or not layer.effects:
            return
        time, reach = self._moment(layer)
        for card, effect in zip(self.cards, layer.effects):
            for key, row in card.rows.items():
                if everything or effect.keys(key):
                    row.show_value(effect, time, reach)

