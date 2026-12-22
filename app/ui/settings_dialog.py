"""Edit > Settings: one page per subject, chosen on the left."""
import os

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QColor, QKeySequence
from PySide6.QtWidgets import (
    QCheckBox, QColorDialog, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QGridLayout, QHBoxLayout,
    QHeaderView, QKeySequenceEdit, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPushButton,
    QSpinBox, QStackedWidget,
    QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from app.cache.store import DiskCache, folder_inside, usable
from app.common.paths import cache_dir
from app.engine.motion_blur import MOST, Shutter
from app.interpolation.gpus import Gpus
from app.settings.store import Settings
from app.timeline.speed import PRESETS
from app.ui.icons import IconButton
from app.ui.keys import COMMANDS, keys_from
from app.ui.theme import AREAS, PRESETS as THEMES, STANDARD, theme

LOADS = ((1, "Light: keeps the PC most responsive"), (2, "Balanced (recommended)"), (3, "Fastest: other apps may stutter"))
PAGES = ("Preferences", "Controls", "Playback", "Motion Blur", "Optical Flow", "Cache")
BLURS = ((MOST, "Smoothest (recommended)"), (64, "High"), (32, "Medium"), (16, "Draft: fastest, single steps can show"))
RESERVED = "Esc"  # always leaves fullscreen


def choice_box(choices, current) -> QComboBox:
    """choices: (value, text) pairs."""
    box = QComboBox()
    for value, text in choices:
        box.addItem(text, value)
    box.setCurrentIndex(max(0, box.findData(current)))
    return box


class ColorButton(QPushButton):
    def __init__(self):
        super().__init__()
        self.setFixedSize(72, 22)

    def show_color(self, color: QColor):
        edge = "#000000" if color.lightness() > 128 else "#888888"
        self.setStyleSheet(f"background: {color.name()}; border: 1px solid {edge}; border-radius: 3px;")
        self.setToolTip(color.name())


class SettingsDialog(QDialog):
    def __init__(self, settings: Settings, gpus: Gpus, cache: DiskCache, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.resize(760, 560)
        self._settings = settings
        self._gpus = gpus
        self.list = QListWidget(objectName="sections")
        self.list.setFixedWidth(150)
        self.pages = QStackedWidget()
        for name, page in zip(PAGES, (self._preferences(), self._controls(), self._playback(), self._motion_blur(), self._flow(),
                                      self._cache(cache)), strict=True):
            item = QListWidgetItem(name)
            item.setSizeHint(QSize(0, 30))
            self.list.addItem(item)
            self.pages.addWidget(page)
        self.list.currentRowChanged.connect(self.pages.setCurrentIndex)
        self.list.setCurrentRow(0)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        top = QHBoxLayout()
        top.addWidget(self.list)
        top.addWidget(self.pages, 1)
        layout = QVBoxLayout(self)
        layout.addLayout(top, 1)
        layout.addWidget(buttons)
        gpus.ready.connect(self._fill_gpus)
        self._fill_gpus()

    @staticmethod
    def _page() -> tuple[QWidget, QVBoxLayout]:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(14, 4, 8, 4)
        return page, layout

    @staticmethod
    def _heading(text: str) -> QLabel:
        return QLabel(text, objectName="heading")

    # --- Preferences: colors ---

    def _preferences(self) -> QWidget:
        page, layout = self._page()
        self._old_look = (self._settings.get("theme"), dict(self._settings.get("colors")))
        self.own_colors = dict(self._old_look[1])
        self.theme_box = choice_box([(name, name) for name in THEMES], self._old_look[0])
        self.theme_box.activated.connect(self._on_theme)
        self.reset_colors_button = QPushButton("Undo My Colors")
        self.reset_colors_button.setToolTip("Back to the colors of the chosen theme")
        self.reset_colors_button.clicked.connect(self._on_theme)
        row = QHBoxLayout()
        row.addWidget(QLabel("Theme"))
        row.addWidget(self.theme_box, 1)
        row.addWidget(self.reset_colors_button)
        layout.addWidget(self._heading("Appearance"))
        layout.addLayout(row)
        layout.addSpacing(8)
        layout.addWidget(self._heading("Colors"))
        hint = QLabel("Click a color to change that part of the app. You see the change right away.", objectName="dim")
        layout.addWidget(hint)
        grid = QGridLayout()
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(3, 1)
        grid.setColumnMinimumWidth(2, 24)
        self.color_buttons = {}
        half = (len(AREAS) + 1) // 2
        for number, (key, name) in enumerate(AREAS):
            button = self.color_buttons[key] = ColorButton()
            button.clicked.connect(lambda _=False, key=key, name=name: self._pick_color(key, name))
            column = 0 if number < half else 3
            grid.addWidget(QLabel(name), number % half, column)
            grid.addWidget(button, number % half, column + 1)
        layout.addLayout(grid)
        layout.addStretch()
        layout.addWidget(QLabel("Panels: drag a panel by its title to move it, or use the Window menu.", objectName="dim"))
        self._refresh_colors()
        return page

    def _show_look(self):
        theme.set(self.theme_box.currentData() or STANDARD, self.own_colors)
        theme.apply()
        self._refresh_colors()

    def _refresh_colors(self):
        for key, button in self.color_buttons.items():
            button.show_color(theme[key])
        self.reset_colors_button.setEnabled(bool(self.own_colors))

    def _on_theme(self):
        self.own_colors = {}
        self._show_look()

    def _pick_color(self, key: str, name: str):
        picker = QColorDialog(theme[key], self)
        picker.setWindowTitle(name)
        before = dict(self.own_colors)
        picker.currentColorChanged.connect(lambda color: self.set_color(key, color))
        if not picker.exec():
            self.own_colors = before
            self._show_look()
        picker.deleteLater()

    def set_color(self, key: str, color: QColor):
        self.own_colors[key] = color.name()
        self._show_look()

    # --- Controls: mouse and keys ---

    def _controls(self) -> QWidget:
        page, layout = self._page()
        get = self._settings.get
        self.zoom_key_box = choice_box((("alt", "Alt + scroll wheel"), ("ctrl", "Ctrl + scroll wheel"),
                                        ("none", "Scroll wheel alone")), get("zoom_key"))
        self.zoom_speed_box = choice_box((("slow", "Slow"), ("normal", "Normal"), ("fast", "Fast")), get("zoom_speed"))
        self.zoom_reverse_box = QCheckBox("Scroll down to zoom in")
        self.zoom_reverse_box.setChecked(get("zoom_reverse"))
        form = QFormLayout()
        form.addRow("Zoom the timeline with", self.zoom_key_box)
        form.addRow("Zoom speed", self.zoom_speed_box)
        form.addRow("", self.zoom_reverse_box)
        layout.addWidget(self._heading("Mouse"))
        layout.addLayout(form)
        layout.addWidget(QLabel("Add Shift over the graph to zoom up and down. The middle button drags the view.",
                                objectName="dim"))
        layout.addSpacing(8)
        layout.addWidget(self._heading("Keys"))
        self.key_table = QTreeWidget()
        self.key_table.setHeaderLabels(("Command", "Key", ""))
        self.key_table.header().setStretchLastSection(False)
        self.key_table.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.key_table.setColumnWidth(1, 170)
        self.key_table.setColumnWidth(2, 34)
        self.key_table.setSelectionMode(QTreeWidget.NoSelection)
        self.key_table.setFocusPolicy(Qt.NoFocus)
        self.key_edits: dict[str, QKeySequenceEdit] = {}
        keys, groups = keys_from(get("keys")), {}
        for command in COMMANDS:
            if command.group not in groups:
                group = groups[command.group] = QTreeWidgetItem([command.group])
                self.key_table.addTopLevelItem(group)
                group.setExpanded(True)
            item = QTreeWidgetItem([command.name])
            groups[command.group].addChild(item)
            edit = self.key_edits[command.id] = QKeySequenceEdit(QKeySequence(keys[command.id]))
            edit.setMaximumSequenceLength(1)
            edit.keySequenceChanged.connect(lambda key, id=command.id: self._on_key(id, key))
            self.key_table.setItemWidget(item, 1, edit)
            clear = IconButton("close", "No key")
            clear.clicked.connect(edit.clear)
            self.key_table.setItemWidget(item, 2, clear)
        layout.addWidget(self.key_table, 1)
        self.key_note = QLabel("Click a key, then press the new one.", objectName="dim")
        reset = QPushButton("Standard Keys")
        reset.setAutoDefault(False)
        reset.clicked.connect(self.reset_keys)
        foot = QHBoxLayout()
        foot.addWidget(self.key_note, 1)
        foot.addWidget(reset)
        layout.addLayout(foot)
        return page

    def _on_key(self, command: str, key: QKeySequence):
        """One key does one thing: another command that had it loses it."""
        text = key.toString()
        if not text:
            return
        if text == RESERVED:
            self.key_edits[command].clear()
            self.key_note.setText("Esc is always used to leave fullscreen.")
            return
        for other in COMMANDS:
            edit = self.key_edits[other.id]
            if other.id != command and edit.keySequence() == key:
                edit.clear()
                self.key_note.setText(f"{text} was used for \"{other.name}\", which now has no key.")
                return
        self.key_note.setText("Click a key, then press the new one.")

    def reset_keys(self):
        for command in COMMANDS:
            self.key_edits[command.id].clear()
        for command in COMMANDS:
            self.key_edits[command.id].setKeySequence(QKeySequence(command.key))

    def chosen_keys(self) -> dict[str, str]:
        """Only what differs from the standard."""
        keys = {id: edit.keySequence().toString() for id, edit in self.key_edits.items()}
        return {c.id: keys[c.id] for c in COMMANDS if keys[c.id] != QKeySequence(c.key).toString()}

    # --- Playback ---

    def _playback(self) -> QWidget:
        page, layout = self._page()
        self.mute_box = choice_box(
            [(0.0, "Never"), *((float(s), f"Slower than {s:g}x") for s in PRESETS if s <= 1)],
            self._settings.get("mute_below"))
        self.follow_box = QCheckBox("Scroll along with the playhead when zoomed in")
        self.follow_box.setChecked(self._settings.get("follow_playhead"))
        form = QFormLayout()
        form.addRow("Turn sound off", self.mute_box)
        form.addRow("Timeline", self.follow_box)
        self.memory_box = choice_box([(0, "Automatic"), *((n, f"{n} GB") for n in (1, 2, 4, 8, 16, 32))],
                                     self._settings.get("preview_gb"))
        self.memory_box.setToolTip("How much memory the finished pictures of the preview may use. "
                                   "More memory keeps more of the timeline ready")
        form.addRow("Preview memory", self.memory_box)
        layout.addWidget(self._heading("Playback"))
        layout.addLayout(form)
        layout.addStretch()
        return page

    # --- motion blur ---

    def _motion_blur(self) -> QWidget:
        page, layout = self._page()
        self.blur_check = QCheckBox("Use motion blur")
        self.blur_check.setToolTip("Off: no clip has motion blur, whatever its own check box says")
        self.angle_box, self.phase_box = QSpinBox(), QSpinBox()
        self.angle_box.setRange(0, 720)
        self.phase_box.setRange(-360, 360)
        for box in (self.angle_box, self.phase_box):
            box.setSuffix("\u00b0")
            box.setSingleStep(15)
        self.angle_box.setToolTip("How long the blur is. 180 is like most cameras, 360 the smoothest, 720 even longer")
        self.phase_box.setToolTip("When the blur begins, counted from the frame. Minus half the angle keeps it in the middle")
        self.samples_box = choice_box(BLURS, MOST)
        self.samples_box.setToolTip("How many steps the blur is made of. Short movements use fewer by themselves")
        form = QFormLayout()
        form.addRow("", self.blur_check)
        form.addRow("Shutter angle", self.angle_box)
        form.addRow("Shutter phase", self.phase_box)
        form.addRow("Quality", self.samples_box)
        self.blur_reset = QPushButton("Back to the Smoothest Settings")
        self.blur_reset.clicked.connect(lambda: self._show_blur(Shutter()))
        form.addRow("", self.blur_reset)
        self._show_blur(Shutter.of(self._settings))
        layout.addWidget(self._heading("Motion Blur"))
        hint = QLabel("For preview and export. Turn it on for each clip with the Motion Blur check box in the Inspector. "
                      "It shows where keyframes change the position, scale or rotation.", objectName="dim", wordWrap=True)
        layout.addWidget(hint)
        layout.addLayout(form)
        layout.addStretch()
        return page

    def _show_blur(self, shutter: Shutter):
        self.blur_check.setChecked(shutter.on)
        self.angle_box.setValue(shutter.angle)
        self.phase_box.setValue(shutter.phase)
        self.samples_box.setCurrentIndex(max(0, self.samples_box.findData(shutter.samples)))

    # --- Optical Flow ---

    def _flow(self) -> QWidget:
        page, layout = self._page()
        self.gpu_box = QComboBox()
        self.load_box = choice_box(LOADS, self._settings.get("flow_helpers"))
        self.preview_box = choice_box(((True, "Sharp: up to 1080p"), (False, "Faster: half size, looks softer")),
                                      self._settings.get("flow_sharp"))
        form = QFormLayout()
        form.addRow("Graphics card", self.gpu_box)
        form.addRow("Graphics card use", self.load_box)
        form.addRow("Preview picture", self.preview_box)
        layout.addWidget(self._heading("Optical Flow"))
        layout.addLayout(form)
        layout.addStretch()
        return page

    def _fill_gpus(self):
        gpus = self._gpus
        self.gpu_box.clear()
        if not gpus.available:
            self.gpu_box.addItem("None found" if gpus.checked else "Checking...", None)
        else:
            self.gpu_box.addItem(f"Automatic ({gpus.names[gpus.automatic()]})", "")
            for name in dict.fromkeys(gpus.names.values()):
                self.gpu_box.addItem(name, name)
            self.gpu_box.setCurrentIndex(max(0, self.gpu_box.findData(self._settings.get("flow_gpu"))))
        self.gpu_box.setEnabled(gpus.available)

    # --- Cache ---

    def _cache(self, cache: DiskCache) -> QWidget:
        page, layout = self._page()
        self.size_label = QLabel(cache.describe())
        self.limit_box = QSpinBox()
        self.limit_box.setRange(1, 2000)
        self.limit_box.setSuffix(" GB")
        self.limit_box.setValue(self._settings.get("cache_gb"))
        self.folder_label = QLineEdit(readOnly=True)
        self.change_button = QPushButton("Change...")
        self.standard_button = QPushButton("Use Standard")
        self.change_button.clicked.connect(self._change_folder)
        self.standard_button.clicked.connect(lambda: self.set_cache_folder(""))
        buttons = QHBoxLayout()
        buttons.addWidget(self.change_button)
        buttons.addWidget(self.standard_button)
        buttons.addStretch()
        form = QFormLayout()
        form.addRow("In use", self.size_label)
        form.addRow("Maximum size", self.limit_box)
        form.addRow("Folder", self.folder_label)
        form.addRow("", buttons)
        layout.addWidget(self._heading("Cache"))
        layout.addLayout(form)
        layout.addWidget(QLabel("To empty the cache, use Edit > Purge.", objectName="dim"))
        layout.addStretch()
        self.set_cache_folder(self._settings.get("cache_folder"))  # "" = the standard place
        return page

    def set_cache_folder(self, folder: str):
        self.cache_folder = folder
        self.folder_label.setText(folder or str(cache_dir()))
        self.folder_label.setCursorPosition(0)
        self.folder_label.setToolTip(self.folder_label.text())
        self.standard_button.setEnabled(bool(folder))

    def _change_folder(self):
        start = os.path.dirname(self.cache_folder) if self.cache_folder else ""
        chosen = QFileDialog.getExistingDirectory(self, "Choose a place for the cache", start)
        if chosen:
            self.choose_folder(chosen)

    def choose_folder(self, chosen: str):
        folder = folder_inside(chosen)
        if usable(folder):
            self.set_cache_folder(folder)
        else:
            QMessageBox.warning(self, "Settings", f"Windows doesn't allow files to be made here:\n\n{chosen}")

    # --- closing ---

    def accept(self):
        values = {
            "theme": self.theme_box.currentData(), "colors": self.own_colors,
            "keys": self.chosen_keys(), "zoom_key": self.zoom_key_box.currentData(),
            "zoom_speed": self.zoom_speed_box.currentData(), "zoom_reverse": self.zoom_reverse_box.isChecked(),
            "mute_below": self.mute_box.currentData(), "follow_playhead": self.follow_box.isChecked(),
            "flow_helpers": self.load_box.currentData(), "flow_sharp": self.preview_box.currentData(),
            "cache_folder": self.cache_folder, "cache_gb": self.limit_box.value(), "preview_gb": self.memory_box.currentData(),
            "blur_on": self.blur_check.isChecked(), "blur_angle": self.angle_box.value(),
            "blur_phase": self.phase_box.value(), "blur_samples": self.samples_box.currentData()}
        if self.gpu_box.currentData() is not None:
            values["flow_gpu"] = self.gpu_box.currentData()
        for key, value in values.items():
            self._settings.set(key, value)
        self._settings.save()
        super().accept()

    def reject(self):
        theme.set(*self._old_look)
        theme.apply()
        super().reject()
