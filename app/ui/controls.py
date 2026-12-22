"""The row under the preview: time, play buttons, volume. Also owns the Export
button, which sits above the timeline."""
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QSizePolicy, QSlider, QWidget

from app.common.timefmt import format_time
from app.ui.icons import IconButton


class ControlBar(QWidget):
    play_clicked = Signal()
    pause_clicked = Signal()
    step_clicked = Signal(int)
    ends_clicked = Signal(int)  # -1 the start, 1 the end
    volume_changed = Signal(int)
    mute_toggled = Signal(bool)
    export_clicked = Signal()
    fullscreen_clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._position = 0.0
        self._duration = 0.0

        self.time_label = QLabel(objectName="timecode")
        self.time_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)  # gives way in a narrow panel
        self.first_button = IconButton("first", "Go to the start")
        self.back_button = IconButton("back", "One frame back")
        self.play_button = IconButton("play", "Play")
        self.pause_button = IconButton("pause", "Pause")
        self.forward_button = IconButton("forward", "One frame forward")
        self.last_button = IconButton("last", "Go to the end")
        self.mute_button = IconButton("sound", "Sound on or off", checkable=True)
        self.fullscreen_button = IconButton("fullscreen", "Fullscreen")
        self.volume_slider = QSlider(Qt.Horizontal)
        self.volume_slider.setRange(0, 100)
        self.volume_slider.setFixedWidth(84)
        self.loop_button = IconButton("loop", "Loop", checkable=True)
        self.export_button = QPushButton("Export...")
        for widget in (self.volume_slider, self.export_button):
            widget.setFocusPolicy(Qt.NoFocus)  # or space would press it instead of playing

        layout = QHBoxLayout(self)
        layout.setContentsMargins(9, 3, 9, 3)
        layout.setSpacing(3)
        layout.addWidget(self.time_label, 1)
        middle = (self.first_button, self.back_button, self.play_button, self.pause_button, self.forward_button,
                  self.last_button, self.loop_button)
        for button in middle:
            layout.addWidget(button)
        right = QHBoxLayout()
        right.addStretch()
        right.addWidget(self.mute_button)
        right.addWidget(self.volume_slider)
        right.addWidget(self.fullscreen_button)
        layout.addLayout(right, 1)

        self.play_button.clicked.connect(self.play_clicked)
        self.pause_button.clicked.connect(self.pause_clicked)
        self.back_button.clicked.connect(lambda: self.step_clicked.emit(-1))
        self.forward_button.clicked.connect(lambda: self.step_clicked.emit(1))
        self.first_button.clicked.connect(lambda: self.ends_clicked.emit(-1))
        self.last_button.clicked.connect(lambda: self.ends_clicked.emit(1))
        self.export_button.clicked.connect(self.export_clicked)
        self.fullscreen_button.clicked.connect(self.fullscreen_clicked)
        self.mute_button.toggled.connect(self._on_mute)
        self.volume_slider.valueChanged.connect(self._on_volume)
        self.set_playback_state(has_file=False, paused=True)
        self._refresh_time()

    def _on_mute(self, muted: bool):
        self.mute_button.set_icon("muted" if muted else "sound")
        self.mute_toggled.emit(muted)

    def _on_volume(self, value: int):
        self.volume_slider.setToolTip(f"Volume {value}%")
        self.volume_changed.emit(value)

    def set_playback_state(self, has_file: bool, paused: bool):
        self.play_button.setEnabled(has_file and paused)
        self.pause_button.setEnabled(has_file and not paused)
        for button in (self.first_button, self.back_button, self.forward_button, self.last_button):
            button.setEnabled(has_file)

    def set_position(self, seconds: float):
        self._position = seconds
        self._refresh_time()

    def set_duration(self, seconds: float):
        self._duration = seconds
        self._refresh_time()

    def _refresh_time(self):
        self.time_label.setText(f"{format_time(self._position)} / {format_time(self._duration)}")
