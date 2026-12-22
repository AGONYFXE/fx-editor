"""The buttons above the timeline. At the right are the frame rate and Export."""
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QHBoxLayout, QWidget

from app.ui.icons import IconButton

# command, icon, name; None leaves a gap
BUTTONS = (("split", "split", "Split at the playhead"),
           ("trim_start", "trim_start", "Trim: start the clip at the playhead"),
           ("trim_end", "trim_end", "Trim: end the clip at the playhead"),
           None, ("add_text", "text", "Add text"),
           ("add_adjust", "adjust", "New adjustment layer: its effects change everything below it. Also works as a null object"), ("precompose", "comp", "Pre-compose: the selected layers become one, which can be opened again"),
           ("duplicate", "copy", "Duplicate"),
           ("delete", "trash", "Delete the selected layers"),
           None, ("snap", "magnet", "Snapping: clips stick to edges and the playhead"))


class TimelineTools(QWidget):
    clicked = Signal(str)  # a command
    zoom_clicked = Signal(int)  # 1 in, -1 out, 0 everything

    def __init__(self, parent=None):
        super().__init__(parent)
        self.buttons: dict[str, IconButton] = {}
        self.names: dict[str, str] = {}
        layout = QHBoxLayout(self)
        layout.setContentsMargins(9, 3, 9, 3)
        layout.setSpacing(3)
        for entry in BUTTONS:
            if entry is None:
                layout.addSpacing(12)
                continue
            command, icon, name = entry
            button = self.buttons[command] = IconButton(icon, name, checkable=command == "snap")
            self.names[command] = name
            button.clicked.connect(lambda _=False, command=command: self.clicked.emit(command))
            layout.addWidget(button)
        layout.addStretch()
        for icon, name, way in (("zoom_out", "Zoom out", -1), ("fit", "Show everything", 0), ("zoom_in", "Zoom in", 1)):
            button = IconButton(icon, name)
            button.clicked.connect(lambda _=False, way=way: self.zoom_clicked.emit(way))
            layout.addWidget(button)

    def add_right(self, *widgets: QWidget):
        self.layout().addSpacing(12)
        for widget in widgets:
            self.layout().addWidget(widget)

    def set_usable(self, content: bool, selected: bool):
        self.buttons["split"].setEnabled(content)
        for command in ("trim_start", "trim_end", "precompose", "duplicate", "delete"):
            self.buttons[command].setEnabled(selected)
