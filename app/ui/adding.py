"""Adding things to the timeline: one list, shown as the Add tab and as the menu
of the right mouse button on the timeline. What is added there goes into the row
and to the moment under the mouse."""
import os
from typing import Callable, NamedTuple

from PySide6.QtCore import QMimeData, QPoint, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QDrag, QIcon, QKeySequence, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QGridLayout, QLabel, QMenu, QScrollArea, QSizePolicy, QVBoxLayout, QWidget

from app.player.media import MODELS
from app.project.document import Document
from app.project.things import SOLIDS, SPACE, TOOLS, Thing
from app.ui.icons import draw_icon, make_icon
from app.ui.theme import mix, theme

ADD_MIME = "application/x-fx-editor-add"
COMMANDS = {"adjust": "add_adjust", "text": "add_text", "precompose": "precompose", "import": "import"}
COLUMNS = 3
MOST_FILES = 30  # in a menu


class Place(NamedTuple):
    """Where something new goes. None: not decided by the mouse."""
    row: int | None = None
    seconds: float | None = None


def is_model(path: str) -> bool:
    return path.lower().endswith(MODELS)


class Catalog:
    """What there is to add right now, in groups."""

    def __init__(self, document: Document):
        self._document = document
        self.pictures: dict[str, QPixmap] = {}  # small pictures of files, by path

    def groups(self) -> list[tuple[str, list[Thing]]]:
        media = self._document.project.media
        comps = [Thing(f"comp:{comp.id}", comp.name, "comp", "Puts this comp on the timeline") for comp in self._document.comps_to_add()]
        files = [Thing(f"file:{path}", os.path.basename(path), "cube" if is_model(path) else "file", path) for path in media]
        return [("Tools", [*TOOLS, *comps]), ("Solids", list(SOLIDS)),
                ("Media", [Thing("import", "Import...", "import", "Bring videos, pictures, sounds or 3D models into the project"),
                           *(file for file in files if not is_model(file.key))]),
                ("3D", [*SPACE, Thing("import_model", "Import 3D Model...", "import", "A model in GLB, glTF or OBJ format"),
                        *(file for file in files if is_model(file.key))])]

    def icon(self, thing: Thing) -> QIcon:
        picture = self.pictures.get(thing.key[5:]) if thing.key.startswith("file:") else None
        return QIcon(picture) if picture and not picture.isNull() else make_icon(thing.icon)

    def fill(self, menu: QMenu, add: Callable[[str], None], keys: dict[str, str]) -> None:
        """One menu for each group."""
        for name, things in self.groups():
            part = menu.addMenu(name)
            part.setToolTipsVisible(True)
            for thing in things[:MOST_FILES + 12]:
                action = part.addAction(self.icon(thing), thing.name.replace("&", "&&"), lambda key=thing.key: add(key))
                action.setToolTip(thing.tip)
                shortcut = keys.get(COMMANDS.get(thing.key, ""), "")
                if shortcut:
                    # Only to read: the menu bar has the real one, and two would block each other.
                    action.setText(f"{action.text()}\t{QKeySequence(shortcut).toString(QKeySequence.NativeText)}")
                if thing.key == "precompose":
                    action.setEnabled(bool(self._document.selection))


class Tile(QWidget):
    """One thing in the Add tab."""
    wanted = Signal(str)
    touched = Signal()

    def __init__(self, thing: Thing, picture: QPixmap | None):
        super().__init__()
        self.thing, self._picture, self._over = thing, picture, False
        self._press: QPoint | None = None
        self.setFixedHeight(64)
        self.setMinimumWidth(64)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.setToolTip(f"{thing.name}\n{thing.tip}")
        self.setAccessibleName(thing.name)
        self.setFocusPolicy(Qt.TabFocus)
        self.setCursor(Qt.OpenHandCursor)

    def paintEvent(self, event):
        painter = QPainter(self)
        self.draw(painter, self._over or self.hasFocus())

    def draw(self, painter: QPainter, strong: bool):
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        back = mix(theme["panel"], theme["button"], 1.0 if strong else 0.45)
        painter.setPen(theme["accent"] if strong else Qt.NoPen)
        painter.setBrush(back)
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5), 5, 5)
        middle = self.width() / 2
        if self._picture and not self._picture.isNull():
            size = QSize(self._picture.size()).scaled(self.width() - 14, 32, Qt.KeepAspectRatio)
            painter.drawPixmap(QRectF(middle - size.width() / 2, 24 - size.height() / 2, size.width(), size.height()), self._picture,
                               QRectF(self._picture.rect()))
        else:
            painter.save()
            painter.translate(middle - 13, 10)
            painter.scale(26 / 16, 26 / 16)
            draw_icon(painter, self.thing.icon, QPointF(0, 0), theme["text"])
            painter.restore()
        font = painter.font()
        font.setPointSizeF(7.5)
        painter.setFont(font)
        painter.setPen(theme["text"])
        painter.drawText(QRectF(4, 42, self.width() - 8, 18), Qt.AlignCenter,
                         painter.fontMetrics().elidedText(self.thing.name, Qt.ElideRight, self.width() - 8))

    def enterEvent(self, event):
        self._over = True
        self.update()

    def leaveEvent(self, event):
        self._over = False
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._press = event.position().toPoint()

    def mouseMoveEvent(self, event):
        if self._press is None or (event.position().toPoint() - self._press).manhattanLength() < QApplication.startDragDistance():
            return
        press, self._press = self._press, None
        if self.thing.key in ("import", "import_model", "precompose"):
            return
        data = QMimeData()
        data.setData(ADD_MIME, self.thing.key.encode("utf-8"))
        picture = QPixmap(self.size() * self.devicePixelRatioF())
        picture.setDevicePixelRatio(self.devicePixelRatioF())
        picture.fill(Qt.transparent)
        painter = QPainter(picture)
        painter.setOpacity(0.85)
        self.draw(painter, True)
        painter.end()
        drag = QDrag(self)
        drag.setMimeData(data)
        drag.setPixmap(picture)
        drag.setHotSpot(press)
        drag.exec(Qt.CopyAction)

    def mouseReleaseEvent(self, event):
        if self._press is not None:
            self._press = None
            if self.thing.key in ("import", "import_model"):  # nothing to drag, so one click is enough
                self.wanted.emit(self.thing.key)
            else:
                self.touched.emit()

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton and self.thing.key not in ("import", "import_model"):
            self.wanted.emit(self.thing.key)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.wanted.emit(self.thing.key)
        else:
            super().keyPressEvent(event)


class AddPanel(QScrollArea):
    """The Add tab."""
    wanted = Signal(str)
    notice = Signal(str)

    def __init__(self, document: Document, catalog: Catalog, parent=None):
        super().__init__(parent)
        self._catalog, self._known = catalog, None
        self.tiles: dict[str, Tile] = {}
        self.setWidgetResizable(True)
        self.setFrameShape(QScrollArea.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._content = QWidget()
        self._column = QVBoxLayout(self._content)
        self._column.setContentsMargins(9, 4, 9, 8)
        self._column.setSpacing(4)
        self._groups: list[tuple[QWidget, QGridLayout]] = []
        for name, _ in catalog.groups():
            self._column.addWidget(QLabel(name, objectName="heading"))
            box = QWidget()
            grid = QGridLayout(box)
            grid.setContentsMargins(0, 2, 0, 6)
            grid.setSpacing(4)
            for column in range(COLUMNS):
                grid.setColumnStretch(column, 1)
            self._column.addWidget(box)
            self._groups.append((box, grid))
        hint = QLabel("Drag something to the timeline, or double-click it to put it above the selected layer.", objectName="dim", wordWrap=True)
        self._column.addWidget(hint)
        self._column.addStretch()
        self.setWidget(self._content)
        document.changed.connect(self.refresh)
        theme.changed.connect(self._content.update)
        self.refresh()

    def refresh(self) -> None:
        """Only if there is something else to add than before."""
        groups = self._catalog.groups()
        known = [(thing, self._catalog.pictures.get(thing.key[5:]) is not None) for _, things in groups for thing in things]
        if known == self._known:
            return
        self._known, self.tiles = known, {}
        for (box, grid), (_, things) in zip(self._groups, groups):
            while grid.count():
                old = grid.takeAt(0).widget()
                old.hide()
                old.deleteLater()
            for number, thing in enumerate(things):
                tile = self.tiles[thing.key] = Tile(thing, self._catalog.pictures.get(thing.key[5:]))
                tile.wanted.connect(self.wanted)
                tile.touched.connect(lambda: self.notice.emit("Drag it to the timeline, or double-click it"))
                grid.addWidget(tile, number // COLUMNS, number % COLUMNS)
