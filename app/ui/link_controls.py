"""The Link section of the Inspector, and the commands of the Layer menu: a
layer moves along with another one, or is exactly where that one is."""
from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QCheckBox, QComboBox, QLabel, QPushButton

from app.project.document import Document
from app.project.links import chain_of, leader_of, led_by, may_link
from app.project.model import LINK_PARTS, Layer
from app.project.ties import change_link, kept, link_to, same_place, unlinked
from app.ui.number_panel import Section


class Links(QObject):
    """What can be done with links."""
    notice = Signal(str)

    def __init__(self, document: Document, parent=None):
        super().__init__(parent)
        self._document = document

    def name_of(self, layer: Layer, most: int = 40) -> str:
        """With its row, since the same file can be there several times."""
        row = next(i for i, other in enumerate(self._document.project.layers, 1) if other.id == layer.id)
        name = " ".join(layer.text.text.split()) or "Empty text" if layer.text else layer.name
        return f"{row}: {name if len(name) <= most else name[:most - 2] + '...'}"

    def _chosen(self) -> list[Layer]:
        return [layer for layer in self._document.selected if layer.has_picture]

    def leaders(self) -> list[Layer]:
        """What all selected layers could be linked to."""
        project, chosen = self._document.project, self._chosen()
        return [other for other in project.layers if chosen and all(may_link(project, layer, other) for layer in chosen)]

    def link(self, leader: Layer, layers: list[Layer], same: bool = False):
        project, now, done = self._document.project, self._document.now(), 0
        for layer in layers:
            # Asked again each time, since the links before this one count too.
            if may_link(project, layer, leader):
                layer = link_to(project, layer, leader, now)
                project = project.with_layer(layer)
                if same and layer.link.rest:
                    project = project.with_layer(same_place(project, layer, now))
                done += 1
        if not done:
            self.notice.emit("These can't be linked: that would be a circle, or one of them has no picture")
            return
        self._document.edit("Link", project)
        self.notice.emit(f"Linked to {self.name_of(leader)}. {'It moves' if done == 1 else 'They move'} along, "
                         "and can still be dragged where you want")

    def link_by_id(self, layer_id: int, leader_id: int):
        """The link icon of one layer was dragged onto another one."""
        project = self._document.project
        layer, leader = project.layer(layer_id), project.layer(leader_id)
        if layer and leader:
            self.link(leader, self._chosen() if layer_id in self._document.selection else [layer])

    def link_selected(self, same: bool = False):
        """The one with keyframes leads. With several or none, the one that was selected first."""
        layers = self._chosen()
        if len(layers) < 2:
            self.notice.emit("Select the clip that should lead, then hold Ctrl and click the ones that should follow it")
            return
        names = {name for _, _, part in LINK_PARTS for name in part}
        moving = [layer for layer in layers if not layer.link and any(name in names for name, _ in layer.moves)]
        leader = moving[0] if len(moving) == 1 else layers[0]
        self.link(leader, [layer for layer in layers if layer.id != leader.id], same)

    def _change(self, label: str, change):
        layers = [layer for layer in self._chosen() if layer.link]
        if not layers:
            self.notice.emit("This clip isn't linked to another one")
            return False
        project, now = self._document.project, self._document.now()
        self._document.change_layers(label, lambda layer: change(project, layer, now), layers=layers)
        return True

    def unlink(self):
        if self._change("Unlink", unlinked):
            self.notice.emit("Unlinked. It stays where it is now")

    def unlink_keeping(self):
        if self._change("Unlink", lambda project, layer, now: kept(project, layer, now)):
            self.notice.emit("Unlinked. It keeps the movement as keyframes of its own")

    def same_place(self):
        self._change("Same place", lambda project, layer, now: same_place(project, layer, now) if layer.link.rest else layer)

    def change(self, label: str, **values):
        self._change(label, lambda project, layer, now: change_link(project, layer, now, **values))

    def fill_menu(self, menu):
        menu.clear()
        for leader in self.leaders():
            menu.addAction(self.name_of(leader).replace("&", "&&"), lambda leader=leader: self.link(leader, self._chosen()))
        if menu.isEmpty():
            menu.addAction("No other clip to link to").setEnabled(False)


class LinkSection(Section):
    def __init__(self, document: Document, links: Links):
        super().__init__("Link to Another Clip")
        self._document, self._links = document, links
        self.leader_box = QComboBox()
        self.leader_box.setToolTip("This layer moves, grows and turns along with that one")
        self.kind_box = QComboBox()
        self.kind_box.addItem("Moves along, place it freely", True)
        self.kind_box.addItem("Exactly where that clip is", False)
        self.kind_box.setToolTip("The first one keeps a position, size and keyframes of its own, on top of the movement")
        self.time_box = QComboBox()
        self.time_box.addItem("Same moment on the timeline", False)
        self.time_box.addItem("Both from their beginning", True)
        self.time_box.setToolTip("Choose the second one if the clips come one after the other")
        for box in (self.leader_box, self.kind_box, self.time_box):
            box.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            box.setMinimumContentsLength(8)
        self.parts = {key: QCheckBox(name) for key, name, _ in LINK_PARTS}
        self.fit_check = QCheckBox("Equally large in the picture")
        self.fit_check.setToolTip("These files have different sizes. Off: both get the same percentage instead")
        self.place_button = QPushButton("Put It on That Clip")
        self.place_button.setToolTip("Same place, size and rotation as the other clip. You can move it from there")
        self.chain, self.followers = QLabel(objectName="dim", wordWrap=True), QLabel(objectName="dim", wordWrap=True)
        for label in (self.chain, self.followers):
            label.setTextFormat(Qt.PlainText)
        self._details = []
        self.row("Linked to", self.leader_box)
        for name, box in (("Movement", self.kind_box), ("Timing", self.time_box)):
            self.row(name, box)
            self._details += [self.grid.itemAtPosition(self._row - 1, 0).widget(), box]
        checks = list(self.parts.values())
        for one, two in zip(checks[::2], [*checks[1::2], None]):
            self.row("", *([one, two] if two else [one]))
        self.beside(self.fit_check)
        self.beside(self.place_button)
        self.wide(self.chain)
        self.wide(self.followers)
        for widget in (self.leader_box, self.kind_box, self.time_box, *checks, self.fit_check, self.place_button):
            widget.setFocusPolicy(Qt.NoFocus)
        self.leader_box.activated.connect(self._choose)
        self.kind_box.activated.connect(lambda index: links.change("Kind of link", free=self.kind_box.itemData(index)))
        self.time_box.activated.connect(
            lambda index: links.change("Timing of the link", own_time=self.time_box.itemData(index), after=0.0))
        for key, check in self.parts.items():
            check.clicked.connect(lambda on, key=key: links.change("What is linked", **{key: on}))
        self.fit_check.clicked.connect(lambda on: links.change("Size of the link", fit=on))
        self.place_button.clicked.connect(links.same_place)

    def _choose(self, index: int):
        leader = self._document.project.layer(self.leader_box.itemData(index))
        if leader:
            self._links.link(leader, [layer for layer in self._document.selected if layer.has_picture])
        elif any(layer.link for layer in self._document.selected):
            self._links.unlink()
        self.refresh(self._document.layer)

    def refresh(self, layer: Layer | None):
        if not layer or not layer.has_picture:
            return
        project, name_of = self._document.project, self._links.name_of
        leader = leader_of(project, layer)
        choices = [("Nothing", 0), *((name_of(other), other.id) for other in self._links.leaders())]
        if leader and leader.id not in [i for _, i in choices]:
            choices.append((name_of(leader), leader.id))
        if [(self.leader_box.itemText(i), self.leader_box.itemData(i)) for i in range(self.leader_box.count())] != choices:
            self.leader_box.clear()
            for choice in choices:
                self.leader_box.addItem(*choice)
        self.leader_box.setCurrentIndex(self.leader_box.findData(leader.id if leader else 0))
        self.leader_box.setEnabled(len(choices) > 1)
        for widget in (*self._details, *self.parts.values()):
            widget.setVisible(bool(leader))
        free = bool(leader and layer.link.rest)
        self.place_button.setVisible(free)
        self.fit_check.setVisible(bool(leader and not free and layer.link.size
                                       and (leader.width, leader.height) != (layer.width, layer.height)))
        chain, others = chain_of(project, layer), led_by(project, layer)
        self.chain.setVisible(len(chain) > 2)
        self.chain.setText("Chain:  " + "  \u2192  ".join(name_of(one, 24) for one in chain))
        self.followers.setVisible(bool(others))
        self.followers.setText("Linked to this one:  " + ",  ".join(name_of(one, 24) for one in others))
        if leader:
            self.kind_box.setCurrentIndex(self.kind_box.findData(free))
            self.time_box.setCurrentIndex(self.time_box.findData(layer.link.own_time))
            self.fit_check.setChecked(layer.link.fit)
            for key, check in self.parts.items():
                check.setChecked(getattr(layer.link, key))
