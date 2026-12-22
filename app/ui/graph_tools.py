"""The row of buttons above the graph: keyframes, presets, and the place and
value of the selected keyframe."""
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QBoxLayout, QFrame, QHBoxLayout, QLabel, QWidget

from app.project.document import Document
from app.timeline.curves import PRESETS
from app.timeline.graph_state import GraphState
from app.ui.icons import IconButton
from app.ui.number_box import NumberBox, TimeBox


NARROW = 560  # below this width the numbers go below the buttons


class GraphTools(QWidget):
    add_clicked = Signal()
    notice = Signal(str)

    def __init__(self, state: GraphState, document: Document, parent=None):
        super().__init__(parent)
        self._state, self._document = state, document
        self.add_button = IconButton("key_add", "Add a keyframe at the playhead")
        self.delete_button = IconButton("trash", "Delete the selected keyframes")
        self.fit_button = IconButton("fit", "Show the whole graph")
        self._rows = QBoxLayout(QBoxLayout.LeftToRight, self)
        self._rows.setContentsMargins(9, 3, 9, 3)
        self._rows.setSpacing(3)
        self._buttons, self._numbers = QWidget(), QWidget()
        line, numbers = QHBoxLayout(self._buttons), QHBoxLayout(self._numbers)
        for row in (line, numbers):
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(3)
        self._rows.addWidget(self._buttons)
        self._rows.addWidget(self._numbers, 1)
        line.addWidget(self.add_button)
        line.addWidget(self.delete_button)
        line.addWidget(QFrame(frameShape=QFrame.VLine, objectName="dim"))
        self.shapes: dict[str, IconButton] = {}
        choices = [("ease" if key == "easy" else key, f"curve_{key}", name, tip) for key, name, tip, _ in PRESETS]
        choices += [("linear", "linear", "Linear", "Straight, always equally fast"),
                    ("hold", "hold", "Hold", "Stays, then jumps")]
        for key, icon, name, tip in choices:
            button = self.shapes[key] = IconButton(
                icon, f"{name}: {tip}.\nFor the selected keyframes, or else around the playhead")
            button.setAccessibleName(name)
            button.clicked.connect(lambda _=False, key=key: self._shape(key))
            line.addWidget(button)
        line.addWidget(self.fit_button)
        line.addStretch()
        self.key_label = QLabel(objectName="dim")
        self.time_box = TimeBox()
        self.value_box = NumberBox(0, 1)
        for widget in (self.key_label, self.time_box, self.value_box):
            numbers.addWidget(widget)
        numbers.addStretch()
        self._numbers.setMinimumHeight(self.value_box.sizeHint().height())  # so that nothing jumps
        self.add_button.clicked.connect(self.add_clicked)
        self.delete_button.clicked.connect(state.delete)
        self.time_box.entered.connect(lambda seconds: self._place(seconds=seconds))
        self.time_box.nudged.connect(self._nudge)
        self.value_box.changed.connect(lambda value: self._place(value=value, merge="graph value"))
        self.value_box.done.connect(document.end_merge)
        state.changed.connect(self.refresh)
        self.refresh()

    def minimumSizeHint(self):
        size = super().minimumSizeHint()
        size.setWidth(self._buttons.minimumSizeHint().width() + 18)  # the numbers can go below
        return size

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._rows.setDirection(QBoxLayout.TopToBottom if self.width() < NARROW else QBoxLayout.LeftToRight)

    def _shape(self, key: str):
        if not self._state.shape(key):
            self.notice.emit("Select two keyframes, or put the playhead between them")

    def _place(self, seconds: float | None = None, value: float | None = None, merge: str = ""):
        if self._state.only:
            _, _, key = self._state.only
            self._state.place(self._state.layer.time_of(key.time) if seconds is None else seconds,
                              key.value if value is None else value, merge)

    def _nudge(self, way: int, whole_second: bool):
        if self._state.only:
            place = self._state.layer.time_of(self._state.only[2].time)
            self._place(seconds=place + way * (1.0 if whole_second else self._document.project.frame))

    def refresh(self):
        state, only = self._state, self._state.only
        count = len(state.selected)
        self.key_label.setText(f"{count} keyframes selected" if count > 1 else
                               f"{only[0].name} at" if only else "Click a keyframe for its numbers" if state.shown else "")
        self.time_box.setVisible(only is not None)
        self.value_box.setVisible(only is not None and not only[0].shape)
        self.add_button.setEnabled(state.active is not None)
        self.delete_button.setEnabled(count > 0)
        for button in self.shapes.values():
            button.setEnabled(any(len(state.keys(one.id)) > 1 for one in state.shown))
        if only:
            channel, _, key = only
            self.time_box.set_time(state.layer.time_of(key.time))
            if channel.shape:
                return
            box = self.value_box
            box.blockSignals(True)
            box.setDecimals(channel.decimals)
            box.setRange(channel.low, channel.high)
            box.setSuffix(channel.unit)
            box.setSingleStep(0.05 if channel.decimals > 1 else 1)
            box.drag_speed = 0.01 if channel.decimals > 1 else 0.5
            box.setValue(key.value)
            box.blockSignals(False)
