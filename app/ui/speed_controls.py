"""Speed of the selected clip: presets, a number box and the ramp."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QFormLayout, QHBoxLayout, QLabel, QPushButton, QWidget

from app.project.document import Document
from app.timeline.speed import MAX_SPEED, MIN_SPEED, PRESETS
from app.timeline.speed_state import SpeedState
from app.ui.number_box import NumberBox


class SpeedControls(QWidget):
    def __init__(self, state: SpeedState, document: Document, parent=None):
        super().__init__(parent)
        self._state = state
        self._document = document
        self.preset_box = QComboBox()
        for speed in PRESETS:
            self.preset_box.addItem(f"{speed:g}x", speed)
        self.preset_box.setPlaceholderText("Custom")
        self.speed_box = NumberBox(MIN_SPEED, MAX_SPEED, "x", 2, 0.05)
        self.speed_box.drag_speed = 0.01
        self.ramp_button = QPushButton("Speed Ramp: Off")
        self.ramp_button.setCheckable(True)
        self.ramp_button.setToolTip("Change the speed along this clip with keyframes")
        self.remap_button = QPushButton("Time Remap: Off")
        self.remap_button.setCheckable(True)
        self.remap_button.setToolTip("Keyframes say which moment of the footage is seen when: freeze it, play it backward or jump")
        self.slow_label = QLabel("Slow parts")
        self.slow_box = QComboBox()
        self.slow_box.addItem("Repeat frames", False)
        self.slow_box.addItem("Blend frames", True)
        self.slow_box.setToolTip("For exports without Optical Flow. The preview always repeats frames.")

        speed_row = QHBoxLayout()
        speed_row.addWidget(self.preset_box, 1)
        speed_row.addWidget(self.speed_box)
        form = QFormLayout(self)
        form.setContentsMargins(0, 0, 0, 0)
        self.speed_label = QLabel("Speed")
        form.addRow(self.speed_label, speed_row)
        form.addRow("Ramp", self.ramp_button)
        form.addRow("Remap", self.remap_button)
        form.addRow(self.slow_label, self.slow_box)

        for widget in (self.preset_box, self.ramp_button, self.remap_button, self.slow_box):
            widget.setFocusPolicy(Qt.NoFocus)

        self.preset_box.activated.connect(lambda index: state.set_speed(self.preset_box.itemData(index)))
        self.speed_box.changed.connect(lambda speed: state.set_speed(speed, "speed box"))
        self.speed_box.done.connect(document.end_merge)
        self.ramp_button.clicked.connect(state.set_ramp)
        self.slow_box.activated.connect(
            lambda index: document.set_values("Slow parts", blend_frames=self.slow_box.itemData(index)))
        state.changed.connect(self.refresh)
        state.selection_changed.connect(self.refresh)
        self.refresh()

    def refresh(self):
        state, key, layer = self._state, self._state.selected_key, self._state.layer
        speed = key.speed if key else state.speed
        usable = layer is not None
        editable = usable and (not state.ramp or key is not None)
        self.speed_box.show_value(speed)
        self.preset_box.setCurrentIndex(next((i for i, s in enumerate(PRESETS) if abs(s - speed) < 0.001), -1))
        self.preset_box.setEnabled(editable)
        self.speed_box.setEnabled(editable)
        self.ramp_button.setEnabled(usable)
        self.ramp_button.setChecked(state.ramp)
        self.ramp_button.setText("Speed Ramp: On" if state.ramp else "Speed Ramp: Off")
        remap = bool(layer and layer.remap)
        self.remap_button.setEnabled(usable)
        self.remap_button.setChecked(remap)
        self.remap_button.setText("Time Remap: On" if remap else "Time Remap: Off")
        self.speed_label.setText("Keyframe speed" if state.ramp else "Speed")
        slow = layer is not None and layer.kind == "video" and not layer.flow
        self.slow_box.setCurrentIndex(int(bool(layer and layer.blend_frames)))
        self.slow_box.setEnabled(slow)
        self.slow_label.setEnabled(slow)
