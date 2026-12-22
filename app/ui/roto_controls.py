"""The panel of the Roto Brush."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QComboBox, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from app.project.document import Document
from app.ui.icons import IconButton
from app.ui.number_box import DragLabel, NumberBox
from app.ui.number_panel import NumberPanel, Section
from app.ui.roto import VIEWS, RotoTool

_EDGES = (
    ("mask_feather", "Feather", " px", 0, 200, 1, 0.1, "Makes the edge soft"),
    ("mask_smooth", "Smooth", " px", 0, 50, 1, 0.05, "Takes out small corners and bumps"),
    ("mask_grow", "Grow", " px", -100, 100, 1, 0.1, "Larger, or below 0 smaller. A little smaller hides a rest of the background"),
    ("mask_steady", "Steady", " %", 0, 100, 0, 0.5, "Calms edges that flicker from frame to frame"),
    ("mask_clean", "Clean color", " %", 0, 100, 0, 0.5, "Takes the color of the old background out of the edge"))


def _line(*widgets) -> QWidget:
    result = QWidget()
    layout = QHBoxLayout(result)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(4)
    for widget, stretch in widgets:
        layout.addWidget(widget, stretch)
    return result


def _button(text: str, tip: str, checkable: bool = True) -> QPushButton:
    button = QPushButton(text)
    button.setCheckable(checkable)
    button.setToolTip(tip)
    button.setFocusPolicy(Qt.NoFocus)
    button.setMinimumWidth(30)
    return button


class RotoControls(NumberPanel):
    def __init__(self, document: Document, tool: RotoTool, parent=None):
        super().__init__(document, parent)
        self._tool = tool
        self.brush_button = _button("Roto Brush", "Cut something out: paint over it in the preview and the AI finds its outline")
        self.ai_button = _button("AI Brush", "Paint roughly; the AI finds the outline")
        self.touch_button = _button("Touch-up", "Paints the mask exactly, without the AI")
        self.carry_check = QCheckBox("Carry on to other frames")
        self.carry_check.setToolTip("On: tracking goes on from this frame as you painted it.\nOff: only this frame changes")
        self.size_box = NumberBox(2, 2000, " px", 0, 2)
        self.size_box.setToolTip("In the preview: Ctrl + drag")
        self.view_box = QComboBox()
        for view, name in VIEWS:
            self.view_box.addItem(name, view)
        self.view_box.setToolTip("What the preview shows while the Roto Brush is on")
        self.back_button = IconButton("back", "Track backward from the playhead")
        self.track_button = _button("Track", "Carry the cut-out through the whole clip, both ways from the playhead", False)
        self.forward_button = IconButton("forward", "Track forward from the playhead")
        self.keep_box = QComboBox()
        self.keep_box.addItem("The subject", False)
        self.keep_box.addItem("The background", True)
        self.on_check = QCheckBox("Cut-out on")
        self.freeze_button = _button("Freeze", "Locks the finished work and frees the memory of the graphics card")
        self.delete_button = IconButton("trash", "Delete the whole cut-out")
        self.hint = QLabel(objectName="dim", wordWrap=True)
        self.carry_check.setFocusPolicy(Qt.NoFocus)
        self.on_check.setFocusPolicy(Qt.NoFocus)
        for box in (self.view_box, self.keep_box):
            box.setFocusPolicy(Qt.NoFocus)

        self.select = Section("Select")
        self.select.wide(self.brush_button)
        self.select.wide(_line((self.ai_button, 1), (self.touch_button, 1)))
        self.select.wide(self.carry_check)
        self.select.row(DragLabel("Brush", self.size_box, speed=0.5), self.size_box)
        self.select.row("View", self.view_box)
        self.select.row("Track", _line((self.back_button, 0), (self.track_button, 1), (self.forward_button, 0)))
        self.select.wide(self.hint)
        self.edges = Section("Edge")
        for key, name, unit, low, high, decimals, speed, tip in _EDGES:
            box = self._number(key, name, low, high, unit, decimals)
            box.setToolTip(tip)
            self._animated(self.edges, DragLabel(name, box, speed=speed), key)
        self.result = Section("Result")
        self.result.row("Keep", self.keep_box)
        self.result.wide(_line((self.on_check, 1), (self.freeze_button, 1), (self.delete_button, 0)))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 6, 10, 8)
        layout.setSpacing(4)
        for section in (self.select, self.edges, self.result):
            layout.addWidget(section)
        layout.addStretch()

        self.brush_button.clicked.connect(tool.set_active)
        self.ai_button.clicked.connect(lambda: tool.set(touch_up=False))
        self.touch_button.clicked.connect(lambda: tool.set(touch_up=True))
        self.carry_check.clicked.connect(lambda on: tool.set(carry=on))
        self.size_box.changed.connect(lambda value: tool.set(size=value))
        self.view_box.activated.connect(lambda index: tool.set_view(self.view_box.itemData(index)))
        self.back_button.clicked.connect(lambda: tool.follow(-1))
        self.forward_button.clicked.connect(lambda: tool.follow(1))
        self.track_button.clicked.connect(lambda: tool.stop() if tool.job else tool.follow(1, -1))
        self.keep_box.activated.connect(lambda index: tool.change_roto("Keep", background=self.keep_box.itemData(index)))
        self.on_check.clicked.connect(lambda on: tool.change_roto("Cut-out on" if on else "Cut-out off", on=on))
        self.freeze_button.clicked.connect(tool.freeze)
        self.delete_button.clicked.connect(lambda: tool.delete())
        tool.changed.connect(self.refresh)
        self.refresh()

    def refresh(self):
        tool, layer, roto, job = self._tool, self._tool.layer, self._tool.roto, self._tool.job
        free = layer is not None and not tool.frozen
        has = bool(roto and roto.masks.times)
        self.brush_button.setEnabled(free)
        self.brush_button.setChecked(tool.active)
        for button, on in ((self.ai_button, not tool.touch_up), (self.touch_button, tool.touch_up)):
            button.setChecked(on)
            button.setEnabled(free)
        self.carry_check.setVisible(tool.touch_up)
        self.carry_check.setChecked(tool.carry)
        self.size_box.show_value(tool.size)
        self.view_box.setCurrentIndex(self.view_box.findData(tool.view))
        video = layer is not None and layer.kind == "video"
        for button in (self.back_button, self.forward_button):
            button.setEnabled(video and has and free and not job)
        self.track_button.setEnabled(bool(job) or video and has and free)
        self.track_button.setText(self._progress() if job else "Track")
        for widget in (self.edges, self.result):
            widget.setVisible(has)
        self.freeze_button.setEnabled(has and not job)
        self.delete_button.setEnabled(has and free and not job)
        if roto:
            self.keep_box.setCurrentIndex(self.keep_box.findData(roto.background))
            self.on_check.setChecked(roto.on)
            self.freeze_button.setChecked(roto.frozen)
            self.freeze_button.setText("Unfreeze" if roto.frozen else "Freeze")
        if layer:
            self._show_numbers(layer)
        self.hint.setText(self._hint(has))

    def _progress(self) -> str:
        job = self._tool.job
        if self._tool.loading:
            return "Loading the AI..."
        left = job.left_s
        more = "" if left is None else f", {int(left) // 60}:{int(left) % 60:02d} left"
        return f"Stop   {job.done:.0%}{more}"

    def _hint(self, has: bool) -> str:
        tool, layer = self._tool, self._tool.layer
        if not layer:
            return "Select a video or a picture to cut something out of it."
        if tool.frozen:
            return "Frozen. The cut-out plays from the disk. Unfreeze it to change it."
        if tool.loading:
            return "Loading the AI. This takes a few seconds the first time."
        if tool.thinking:
            return "Finding the outline..."
        if tool.job:
            return "Tracking. You can keep looking around, but not paint."
        if not has:
            return "Turn the brush on and paint roughly over the subject." if not tool.active else \
                "Paint over the subject. Not exactly, but over all of its parts."
        if tool.here < 0:
            return "This frame has no mask yet. Track there, or paint."
        if tool.touch_up:
            return "Paint adds to the mask, Alt + paint takes away."
        if layer.kind == "video" and len(tool.roto.masks.times) == 1:
            return "Now press Track to carry it through the clip."
        return "To correct it: paint what is missing, Alt + paint what is too much, then track on from there."
