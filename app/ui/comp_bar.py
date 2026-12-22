"""Shows which timeline is open once a project has comps, with the way back:
Main > Comp 1 > Comp 2. Also everything the menus do with comps."""
from typing import Callable

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QInputDialog, QLabel, QMenu, QPushButton, QWidget

from app.project.comps import comp_of, real_comps, renamed
from app.project.document import Document
from app.project.model import Layer
from app.ui.icons import IconButton

LONGEST_NAME = 60


class Comps(QObject):
    """Opening, closing and making comps. The playhead stays at the same picture."""
    notice = Signal(str)

    def __init__(self, document: Document, go: Callable[[float], None], window: QWidget):
        super().__init__(window)
        self._document, self._go, self._window = document, go, window

    @property
    def chosen(self) -> Layer | None:
        layer = self._document.layer
        return layer if layer and layer.kind == "comp" else None

    def precompose(self) -> None:
        if self._document.precompose():
            self.notice.emit("Pre-composed. Double-click the comp to open it")
        else:
            self.notice.emit("Select the layers that should become one comp first")

    def open(self, layer: Layer | None = None) -> None:
        layer = layer or self.chosen
        if not layer or layer.kind != "comp":
            self.notice.emit("Select a comp on the timeline first")
            return
        now = min(max(self._document.now(), layer.start), max(layer.start, layer.end - self._document.project.frame))
        place = layer.footage_at(now)
        self._document.open_comp(layer.comp, layer.id)
        self._go(place)
        self.notice.emit("The comp is open. The bar above the timeline leads back")

    def go_to(self, comp_id: int) -> None:
        """To one of the timelines that lead to the open one."""
        way, document = self._document.way, self._document
        ids = [one for one, _ in way]
        if comp_id not in ids or comp_id == document.project.open:
            return
        seconds = document.now()
        for (_, layer_id), (outer, _) in zip(reversed(way[1:]), reversed(way[:-1])):
            layer = next((one for one in comp_of(document.project, outer).layers if one.id == layer_id), None)
            if layer:
                seconds = layer.time_showing(min(max(seconds, layer.footage[0]), layer.footage[1]))
            if outer == comp_id:
                break
        document.open_comp(comp_id)
        self._go(seconds)

    def back(self) -> None:
        way = self._document.way
        if len(way) > 1:
            self.go_to(way[-2][0])
        else:
            self.notice.emit("This is the main timeline already")

    def rename(self) -> None:
        project = self._document.project
        comp_id = self.chosen.comp if self.chosen else project.open
        if not comp_id:
            self.notice.emit("Select a comp on the timeline first")
            return
        name, good = QInputDialog.getText(self._window, "Rename Comp", "Name:", text=comp_of(project, comp_id).name)
        name = " ".join(name.split())[:LONGEST_NAME]
        if good and name:
            self._document.edit("Rename comp", renamed(project, comp_id, name))

    def fill_menu(self, menu: QMenu) -> None:
        """Comps of the project, to put one on the timeline again."""
        menu.clear()
        comps = self._document.comps_to_add()
        for comp in comps:
            menu.addAction(comp.name.replace("&", "&&"), lambda comp=comp: self._document.add_comp(comp.id, self._document.now()))
        if not comps:
            menu.addAction("None yet. Pre-compose some layers first").setEnabled(False)


class CompBar(QWidget):
    def __init__(self, document: Document, comps: Comps, parent=None):
        super().__init__(parent)
        self._document, self._comps = document, comps
        self._shown: list | None = None
        self.buttons: list[QPushButton] = []
        self.back_button = IconButton("comp_back", "Close this comp and go back to where it is used")
        self.back_button.clicked.connect(comps.back)
        self._row = QHBoxLayout(self)
        self._row.setContentsMargins(9, 1, 9, 3)
        self._row.setSpacing(3)
        self._row.addWidget(self.back_button)
        self._row.addStretch()
        document.changed.connect(self.refresh)
        self.refresh()

    def refresh(self) -> None:
        project = self._document.project
        self.setVisible(bool(real_comps(project)))
        way = [(one, comp_of(project, one).name) for one, _ in self._document.way]
        if way == self._shown:
            return
        self._shown = way
        while self._row.count() > 2:  # all but the arrow and the empty room
            self._row.takeAt(1).widget().deleteLater()
        self.buttons = []
        for number, (comp_id, name) in enumerate(way):
            if number:
                self._add(QLabel("\u203a", objectName="dim"))
            button = QPushButton(name.replace("&", "&&"))
            button.setFlat(number < len(way) - 1)
            button.setFocusPolicy(Qt.NoFocus)
            button.setEnabled(number < len(way) - 1)
            button.setToolTip("Go back to this timeline" if number < len(way) - 1 else "This timeline is open")
            button.clicked.connect(lambda _=False, comp_id=comp_id: self._comps.go_to(comp_id))
            self._add(button)
            self.buttons.append(button)
        self.back_button.setEnabled(len(way) > 1)

    def _add(self, widget: QWidget) -> None:
        self._row.insertWidget(self._row.count() - 1, widget)
