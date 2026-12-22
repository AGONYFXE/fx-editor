"""The Tracking panel."""
import dataclasses

from PySide6.QtCore import QByteArray, QMimeData, QPointF, QSize, Qt
from PySide6.QtGui import QDrag, QPainter, QPixmap
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFormLayout, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget)

from app.engine.player import Player
from app.project.document import Document
from app.project.model import Follow, Layer
from app.project.motion import cover_zoom, may_follow, motion
from app.project.ties import attach
from app.ui.icons import IconButton, draw_icon, make_icon
from app.ui.number_box import NumberBox
from app.ui.theme import theme
from app.ui.tracking import TARGET_MIME, Tracking

_HINTS = {
    "none": "Select a video to track something in it.",
    "start": "Drag a target onto something in the preview that has clear corners.",
    "track": "Now press Track Clip.",
    "zoom": "The camera moves a lot here, so holding still needs a strong zoom. Smoothing needs less.",
    "turn": "With two or more targets, rotation and size can be stabilized too."}


class TargetButton(QPushButton):
    """Click it and then the preview, or drag a target from it."""

    def __init__(self):
        super().__init__("Add Target")
        self.setCheckable(True)
        self.setFocusPolicy(Qt.NoFocus)
        self.setIconSize(QSize(16, 16))
        self._from: QPointF | None = None
        theme.changed.connect(self._refresh)
        self._refresh()

    def _refresh(self):
        self.setIcon(make_icon("target"))

    def mousePressEvent(self, event):
        self._from = event.position() if event.button() == Qt.LeftButton else None
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._from is None or (event.position() - self._from).manhattanLength() < QApplication.startDragDistance():
            super().mouseMoveEvent(event)
            return
        self._from = None
        self.setDown(False)
        data = QMimeData()
        data.setData(TARGET_MIME, QByteArray(b"1"))
        picture = QPixmap(32, 32)
        picture.fill(Qt.transparent)
        painter = QPainter(picture)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.scale(2, 2)
        draw_icon(painter, "target", QPointF(0, 0), theme["keyframe"])
        painter.end()
        drag = QDrag(self)
        drag.setMimeData(data)
        drag.setPixmap(picture)
        drag.setHotSpot(picture.rect().center())
        drag.exec(Qt.CopyAction)


def _row(*widgets) -> QWidget:
    result = QWidget()
    layout = QHBoxLayout(result)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(4)
    for widget, stretch in widgets:
        layout.addWidget(widget, stretch)
    return result


class TrackingControls(QWidget):
    def __init__(self, document: Document, player: Player, tracking: Tracking, parent=None):
        super().__init__(parent)
        self._document, self._player, self._tracking = document, player, tracking
        self.add_button = TargetButton()
        self.add_button.setToolTip("Drag this onto the preview, or click it and then the preview")
        self.target_box = QComboBox()
        self.target_box.setToolTip("What the track and delete buttons work on")
        self.delete_button = IconButton("trash", "Delete the chosen target, or all")
        self.back_button = IconButton("back", "Track backward from the playhead")
        self.track_button = QPushButton("Track Clip")
        self.track_button.setToolTip("Follow the targets through the whole clip, both ways from the playhead")
        self.forward_button = IconButton("forward", "Track forward from the playhead")
        self.steady_box = QComboBox()
        for key, name in (("", "Off"), ("lock", "Hold the target still"), ("smooth", "Smooth out the shaking")):
            self.steady_box.addItem(name, key)
        self.smooth_box = NumberBox(0.1, 20, " s", 1, 0.5)
        self.smooth_box.drag_speed = 0.02
        self.smooth_box.setToolTip("Higher is calmer")
        self.rotation_check = QCheckBox("Rotation")
        self.scale_check = QCheckBox("Size")
        self.fill_check = QCheckBox("Zoom in to hide the edges")
        self.follow_box = QComboBox()
        self.follow_box.setToolTip("Attach this layer to a target of a clip. It moves along with it")
        self.turn_check = QCheckBox("Also turn and resize")
        self.hint = QLabel(objectName="dim", wordWrap=True)
        for widget in (self.target_box, self.track_button, self.steady_box, self.rotation_check, self.scale_check,
                       self.fill_check, self.follow_box, self.turn_check):
            widget.setFocusPolicy(Qt.NoFocus)
        for box in (self.target_box, self.steady_box, self.follow_box):
            box.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            box.setMinimumContentsLength(8)

        self._form = QFormLayout()
        self._form.setContentsMargins(0, 0, 0, 0)
        self._form.addRow("Target", _row((self.target_box, 1), (self.delete_button, 0)))
        self._form.addRow("Track", _row((self.back_button, 0), (self.track_button, 1), (self.forward_button, 0)))
        self._form.addRow("Stabilize", _row((self.steady_box, 1), (self.smooth_box, 0)))
        self._options = _row((self.rotation_check, 0), (self.scale_check, 1))
        self._form.addRow("", self._options)
        self._form.addRow("", self.fill_check)
        self._form.addRow("Follow", self.follow_box)
        self._form.addRow("", self.turn_check)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.add_button)
        layout.addLayout(self._form)
        layout.addWidget(self.hint)

        self.add_button.clicked.connect(tracking.set_placing)
        self.target_box.activated.connect(lambda index: tracking.select(self.target_box.itemData(index)))
        self.delete_button.clicked.connect(tracking.delete)
        self.back_button.clicked.connect(lambda: tracking.start(-1))
        self.forward_button.clicked.connect(lambda: tracking.start(1))
        self.track_button.clicked.connect(self.track)
        self.steady_box.activated.connect(lambda index: self._steady("Stabilize", mode=self.steady_box.itemData(index)))
        self.smooth_box.changed.connect(lambda value: self._steady("Smoothness", "smoothness", smooth=value))
        self.smooth_box.done.connect(document.end_merge)
        self.rotation_check.clicked.connect(lambda on: self._steady("Stabilize rotation", rotation=on))
        self.scale_check.clicked.connect(lambda on: self._steady("Stabilize size", scale=on))
        self.fill_check.clicked.connect(lambda on: self._steady("Hide the edges", fill=on))
        self.follow_box.activated.connect(lambda index: self._follow(self.follow_box.itemData(index)))
        self.turn_check.clicked.connect(self._follow_turn)
        tracking.changed.connect(self.refresh)
        self.refresh()

    def track(self):
        if self._tracking.job:
            self._tracking.stop()
        else:
            self._tracking.start(1, -1)

    def _steady(self, label: str, merge: str = "", **values):
        layer = self._tracking.layer
        if layer:
            self._document.change_layers(label, lambda old: old.change(
                steady=dataclasses.replace(old.steady, **values)), merge, [layer])

    def _follow(self, choice: tuple[int, int] | None):
        project, layer, now = self._document.project, self._document.layer, self._player.position
        if not layer or not layer.has_picture:
            return
        follow = None
        if choice:
            other = project.layer(choice[0])
            follow = Follow(*choice, time=min(max(other.source_at(now), other.first), other.last))
        self._document.change_layers("Follow", lambda old: attach(project, old, follow, now), layers=[layer])

    def _follow_turn(self, on: bool):
        project, layer, now = self._document.project, self._document.layer, self._player.position
        if layer and layer.follow:
            other = project.layer(layer.follow.layer)
            follow = dataclasses.replace(layer.follow, turn=on,
                                         time=min(max(other.source_at(now), other.first), other.last))
            self._document.change_layers("Follow", lambda old: attach(project, old, follow, now), layers=[layer])

    # --- showing ---

    def refresh(self):
        tracking, layer = self._tracking, self._tracking.layer
        targets = layer.targets if layer else ()
        tracked = [target for target in targets if target.tracked]
        job = tracking.job
        idle = job is None
        # A target can also be dropped on a clip that isn't selected.
        videos = any(other.kind == "video" for other in self._document.project.layers)
        self.add_button.setEnabled(idle and videos)
        self.add_button.setChecked(tracking.placing)
        self.add_button.setText("Click in the Preview..." if tracking.placing else "Add Target")
        self._fill(self.target_box, [("All targets", 0), *((f"Target {target.id}", target.id) for target in targets)]
                   if targets else [("None", 0)], tracking.selected)
        for widget in (self.target_box, self.delete_button, self.back_button, self.forward_button):
            widget.setEnabled(idle and bool(targets))
        self.track_button.setEnabled(bool(targets) or not idle)
        self.track_button.setText("Track Clip" if idle else f"Stop  ({job.done * 100:.0f} %)")

        steady = layer.steady if layer else None
        self.steady_box.setEnabled(bool(tracked) or bool(steady and steady.mode))
        self.steady_box.setToolTip("" if tracked else "Track a target first")
        self.steady_box.setCurrentIndex(self.steady_box.findData(steady.mode if steady else ""))
        active = bool(steady and steady.mode)
        self.smooth_box.setVisible(active and steady.mode == "smooth")
        self._form.setRowVisible(self._options, active)
        self._form.setRowVisible(self.fill_check, active)
        if active:
            self.smooth_box.show_value(steady.smooth)
            several = len(tracked) > 1
            for check, on in ((self.rotation_check, steady.rotation), (self.scale_check, steady.scale)):
                check.setEnabled(several)
                check.setChecked(on and several)
                check.setToolTip("" if several else "Needs two tracked targets")
            self.fill_check.setChecked(steady.fill)
            zoom = cover_zoom(layer.targets, steady, layer.width, layer.height)
            self.fill_check.setText(f"Zoom in to hide the edges ({zoom * 100:.0f} %)" if steady.fill
                                    else "Zoom in to hide the edges")
        self._show_follow(self._document.layer)
        self.hint.setText(self._hint(layer, tracked, active))
        self.hint.setVisible(bool(self.hint.text()))

    def _hint(self, layer: Layer | None, tracked: list, active: bool) -> str:
        if self._tracking.job:
            return ""
        if not layer:
            selected = self._document.layer
            return "" if selected and selected.has_picture else _HINTS["none"]
        if not layer.targets:
            return _HINTS["start"]
        if len(tracked) < len(layer.targets):
            return _HINTS["track"]
        if len(tracked) > 1 and not motion(layer.targets):
            return "These targets are never tracked at the same time. Track them over the same part of the clip."
        if active and layer.steady.mode == "lock" and layer.steady.fill and cover_zoom(layer.targets, layer.steady, layer.width, layer.height) > 1.4:
            return _HINTS["zoom"]
        return _HINTS["turn"] if active and len(tracked) == 1 else ""

    def _show_follow(self, layer: Layer | None):
        project = self._document.project
        choices = [("Nothing", None)]
        if layer and layer.has_picture:
            for other in project.layers:
                if other.targets and may_follow(project, layer, other):
                    choices += [(f"Target {target.id} of {other.name}", (other.id, target.id)) for target in other.targets]
        follow = layer.follow if layer else None
        self._fill(self.follow_box, choices, (follow.layer, follow.target) if follow else None)
        linked = bool(layer and layer.link and layer.link.place)  # then that decides where it is
        self.follow_box.setEnabled(len(choices) > 1 and not self._tracking.job and not linked)
        other = project.layer(follow.layer) if follow else None
        self._form.setRowVisible(self.turn_check, bool(other))
        if other:
            several = sum(target.tracked for target in other.targets) > 1
            self.turn_check.setEnabled(several)
            self.turn_check.setChecked(follow.turn and several)
            self.turn_check.setToolTip("" if several else "Needs two tracked targets in that clip")

    @staticmethod
    def _fill(box: QComboBox, choices: list, current) -> None:
        if [(box.itemText(i), box.itemData(i)) for i in range(box.count())] != choices:
            box.clear()
            for text, data in choices:
                box.addItem(text, data)
        box.setCurrentIndex(next((i for i, (_, data) in enumerate(choices) if data == current), 0))
