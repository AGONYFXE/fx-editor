"""The Project panel: the imported files and facts about them."""
import os

from PySide6.QtCore import QItemSelectionModel, QMimeData, QSize, Qt, QUrl, Signal
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QHBoxLayout, QLabel, QMenu, QPushButton, QSizePolicy, QTreeWidget, QTreeWidgetItem,
    QVBoxLayout, QWidget)

from app.cache.store import format_size
from app.common.timefmt import format_time
from app.player.media import MediaInfo, MediaReader
from app.ui.icons import IconButton

COLUMNS = ("Name", "Length", "Size", "Frame rate", "Type", "File size")
PICTURE = QSize(128, 72)


def same_file(path: str) -> str:
    return os.path.normcase(os.path.abspath(path))


def dropped_files(event) -> list[str]:
    paths = [url.toLocalFile() for url in event.mimeData().urls()]
    return [os.path.abspath(path) for path in paths if os.path.isfile(path)]


class FileList(QTreeWidget):
    """Files can be dragged from here to the timeline, and from Windows to here."""
    files_dropped = Signal(list)

    def __init__(self):
        super().__init__()
        self.setHeaderLabels(COLUMNS)
        self.setRootIsDecorated(False)
        self.setAlternatingRowColors(True)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.setIconSize(QSize(32, 18))
        self.setColumnWidth(0, 170)
        for column in range(1, len(COLUMNS)):
            self.setColumnWidth(column, 84)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.viewport().setAcceptDrops(True)

    def mimeTypes(self) -> list[str]:
        return ["text/uri-list"]

    def mimeData(self, items) -> QMimeData:
        data = QMimeData()
        data.setUrls([QUrl.fromLocalFile(item.data(0, Qt.UserRole)) for item in items])
        return data

    def supportedDropActions(self):
        return Qt.CopyAction

    def dragEnterEvent(self, event):
        if event.source() is not self and dropped_files(event):
            event.acceptProposedAction()

    def dragMoveEvent(self, event):
        event.acceptProposedAction() if event.source() is not self else event.ignore()

    def dropEvent(self, event):
        event.acceptProposedAction()
        self.files_dropped.emit(dropped_files(event))


class ProjectPanel(QWidget):
    add_requested = Signal(list)  # put these on the timeline
    import_clicked = Signal()
    files_dropped = Signal(list)
    remove_requested = Signal(list)
    info_ready = Signal(object)  # MediaInfo

    def __init__(self, parent=None):
        super().__init__(parent)
        self.infos: dict[str, MediaInfo] = {}
        self.reader = MediaReader(self)
        self.reader.ready.connect(self._on_info)
        self.picture = QLabel(alignment=Qt.AlignCenter)
        self.picture.setFixedSize(PICTURE)
        self.facts = QLabel(wordWrap=True, textFormat=Qt.PlainText, alignment=Qt.AlignTop | Qt.AlignLeft)
        self.facts.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.facts.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.list = FileList()
        self.import_button = QPushButton("Import...")
        self.add_button = QPushButton("Add to Timeline")
        self.add_button.setToolTip("Puts the selected files on the timeline, at the playhead")
        self.remove_button = IconButton(
            "trash", "Take the selected files out of the project, with their clips. The files stay on your PC.")
        for button in (self.import_button, self.add_button):
            button.setFocusPolicy(Qt.NoFocus)

        head = QHBoxLayout()
        head.setContentsMargins(9, 8, 9, 6)
        head.setSpacing(10)
        head.addWidget(self.picture, 0, Qt.AlignTop)
        head.addWidget(self.facts, 1)
        foot = QHBoxLayout()
        foot.setContentsMargins(9, 5, 9, 6)
        foot.addWidget(self.import_button)
        foot.addWidget(self.add_button)
        foot.addStretch()
        foot.addWidget(self.remove_button)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addLayout(head)
        layout.addWidget(self.list, 1)
        layout.addLayout(foot)

        self.import_button.clicked.connect(self.import_clicked)
        self.add_button.clicked.connect(lambda: self.add_requested.emit(self.selected_paths()))
        self.remove_button.clicked.connect(self.remove_selected)
        self.list.files_dropped.connect(self.files_dropped)
        self.list.itemActivated.connect(lambda item: self.add_requested.emit([item.data(0, Qt.UserRole)]))
        self.list.itemSelectionChanged.connect(self._refresh_facts)
        self.list.customContextMenuRequested.connect(self._show_menu)
        self._refresh_facts()

    def _items(self) -> list[QTreeWidgetItem]:
        return [self.list.topLevelItem(i) for i in range(self.list.topLevelItemCount())]

    def paths(self) -> list[str]:
        return [item.data(0, Qt.UserRole) for item in self._items()]

    def selected_paths(self) -> list[str]:
        return [item.data(0, Qt.UserRole) for item in self.list.selectedItems()]

    def info(self, path: str) -> MediaInfo | None:
        return self.infos.get(same_file(path))

    def show_files(self, media: tuple[str, ...], used: set[str]) -> None:
        """The files of the project. Those on the timeline are in bold."""
        wanted = {same_file(path): path for path in media}
        for item in self._items():
            if same_file(item.data(0, Qt.UserRole)) not in wanted:
                self.list.takeTopLevelItem(self.list.indexOfTopLevelItem(item))
        present = {same_file(path) for path in self.paths()}
        for key, path in wanted.items():
            if key not in present:
                self._add(path)
        used = {same_file(path) for path in used}
        for item in self._items():
            font, bold = item.font(0), same_file(item.data(0, Qt.UserRole)) in used
            if font.bold() != bold:
                font.setBold(bold)
                item.setFont(0, font)
        self._refresh_facts()

    def _add(self, path: str) -> None:
        item = QTreeWidgetItem([os.path.basename(path), "..."])
        item.setData(0, Qt.UserRole, path)
        item.setToolTip(0, path)
        self.list.addTopLevelItem(item)
        info = self.info(path)
        if info and not info.problem:
            self._fill(item, info)
        else:
            self.reader.add(path)

    def select(self, path: str) -> None:
        for item in self._items():
            if same_file(item.data(0, Qt.UserRole)) == same_file(path):
                # Without this, a Ctrl key that happens to be down would keep the others selected.
                self.list.setCurrentItem(item, 0, QItemSelectionModel.ClearAndSelect | QItemSelectionModel.Rows)

    def remove_selected(self) -> None:
        paths = self.selected_paths()
        if paths:
            self.remove_requested.emit(paths)

    def _on_info(self, info: MediaInfo) -> None:
        self.infos[same_file(info.path)] = info
        for item in self._items():
            if same_file(item.data(0, Qt.UserRole)) == same_file(info.path):
                self._fill(item, info)
        self._refresh_facts()
        self.info_ready.emit(info)

    @staticmethod
    def _fill(item: QTreeWidgetItem, info: MediaInfo) -> None:
        if info.problem:
            texts = [info.problem, "", "", "", ""]
        else:
            texts = [format_time(info.duration) if info.duration else "",
                     f"{info.width} x {info.height}" if info.width else "",
                     f"{info.rate:.2f}".rstrip("0").rstrip(".") + " fps" if info.rate else "",
                     info.codec, format_size(info.size)]
        for column, text in enumerate(texts, 1):
            item.setText(column, text)
        if info.picture is not None:
            item.setIcon(0, QIcon(QPixmap.fromImage(info.picture)))

    def _refresh_facts(self) -> None:
        selected = self.selected_paths()
        path = selected[0] if selected else ""
        info = self.info(path) if path else None
        self.remove_button.setEnabled(bool(selected))
        self.add_button.setEnabled(bool(selected))
        self.picture.clear()
        if not path:
            self.facts.setText("Import videos, pictures, sounds or 3D models, then drag them to the timeline."
                               if not self._items() else "Select a file to see its details.")
            return
        name = os.path.basename(path)
        if not info:
            self.facts.setText(f"{name}\nReading...")
        elif info.problem:
            self.facts.setText(f"{name}\n{info.problem}")
        elif info.kind == "image":
            self.facts.setText(f"{name}\n{info.width} x {info.height}\n{info.codec} picture")
        elif info.kind == "model":
            self.facts.setText(f"{name}\n3D model, {info.codec}\n{info.corners:,} triangles")
        elif info.kind == "audio":
            self.facts.setText(f"{name}\n{format_time(info.duration)}\n{info.audio}")
        else:
            rate = f"{info.rate:.3f}".rstrip("0").rstrip(".")
            self.facts.setText(f"{name}\n{info.width} x {info.height}, {rate} fps\n{format_time(info.duration)}\n"
                               f"{info.codec}, {info.audio or 'no sound'}")
        if info and info.picture is not None:
            ratio = self.devicePixelRatioF()
            picture = QPixmap.fromImage(info.picture).scaled(
                PICTURE * ratio, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            picture.setDevicePixelRatio(ratio)
            self.picture.setPixmap(picture)

    def _show_menu(self, place) -> None:
        menu = QMenu(self)
        if self.list.itemAt(place):
            menu.addAction("Add to timeline", lambda: self.add_requested.emit(self.selected_paths()))
            menu.addAction("Take out of the project", self.remove_selected)
            menu.addSeparator()
        menu.addAction("Import...", self.import_clicked.emit)
        menu.exec(self.list.viewport().mapToGlobal(place))
        menu.deleteLater()
