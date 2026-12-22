"""The keyframes of a clip below it on the timeline (U): one row for everything
that is animated, its name at the left. They are the same keyframes as in the
Graph Editor, and both share what is selected."""
from typing import NamedTuple

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QMenu

from app.common.timefmt import format_time
from app.effects.model import SHAPES, shape_of
from app.project.channels import SPEED, Channel, Id, channels, keys_of, value_of
from app.project.document import Document
from app.project.model import Layer, Project
from app.timeline.graph_state import GraphState, Picked
from app.ui.graph import channel_color
from app.ui.theme import mix, theme

KEY_ROW = 20
GRAB = 8


class Spot(NamedTuple):
    """Something in these rows."""
    layer: Layer
    channel: Channel
    index: int = -1  # of a keyframe
    name: bool = False  # the part at the left


def animated(layer: Layer) -> list[Channel]:
    return [one for one in channels(layer) if keys_of(layer, one.id)]


class KeyRows:
    """Belongs to the timeline, which tells it where the rows are."""

    def __init__(self, timeline, document: Document, left: int):
        self._timeline, self._document, self._left = timeline, document, left
        self.graph: GraphState | None = None
        self._open: set[int] = set()  # the layers that show theirs
        self.picked = False  # was a keyframe clicked last, or a clip?
        self._known: tuple[Project | None, dict[int, list[Channel]]] = (None, {})
        self._base: Layer | None = None
        self._held: Picked = (SPEED, -1)
        self._drags = 0
        self._from = QPointF()
        self._box: QRectF | None = None
        self._first: set[Picked] = set()
        self.mode = ""  # key or box

    # --- which are open ---

    def rows(self, layer: Layer) -> list[Channel]:
        if layer.id not in self._open:
            return []
        if self._known[0] is not self._document.project:
            self._known = self._document.project, {}
        known = self._known[1]
        if layer.id not in known:
            known[layer.id] = animated(layer)
        return known[layer.id]

    def height(self, layer: Layer) -> int:
        return len(self.rows(layer)) * KEY_ROW

    def is_open(self, layer: Layer) -> bool:
        return layer.id in self._open

    def show(self, ids) -> None:
        self._open |= set(ids)
        self._timeline.arrange()

    def close_all(self) -> None:
        self._open.clear()
        self._timeline.arrange()

    def toggle(self, layers: list[Layer]) -> bool:
        """Opens them, or closes them if all are open. False if none of them has keyframes."""
        ids = {layer.id for layer in layers if animated(layer)}
        if not ids:
            return False
        self._open = self._open - ids if ids <= self._open else self._open | ids
        self._timeline.arrange()
        return True

    # --- places ---

    def _visible(self, layer: Layer, channel: Id) -> list[tuple[int, float]]:
        """Numbers of the keyframes inside the clip, and where they are."""
        return [(i, self._timeline.x_at(layer.time_of(key.time))) for i, key in enumerate(keys_of(layer, channel))
                if layer.first - 1e-6 <= key.time <= layer.last + 1e-6]

    def hit(self, layer: Layer, below: float, x: float) -> Spot | None:
        """`below`: pixels under the clip's own row."""
        rows, number = self.rows(layer), int(below // KEY_ROW)
        if not 0 <= number < len(rows):
            return None
        channel = rows[number]
        if x < self._left:
            return Spot(layer, channel, name=True)
        near = min(((abs(place - x), i) for i, place in self._visible(layer, channel.id)), default=(GRAB + 1, -1))
        return Spot(layer, channel, near[1] if near[0] <= GRAB else -1)

    def place(self, layer: Layer, channel: Id, index: int) -> QPointF:
        """Where a keyframe is in the timeline."""
        number = next(i for i, one in enumerate(self.rows(layer)) if one.id == channel)
        x = self._timeline.x_at(layer.time_of(keys_of(layer, channel)[index].time))
        return QPointF(x, self._timeline.keys_top(layer) + (number + 0.5) * KEY_ROW)

    # --- mouse ---

    @property
    def began(self) -> QPointF:
        """Where the mouse was pressed."""
        return self._from

    def _choose(self, layer: Layer) -> None:
        """The graph shows the layer that was selected last."""
        ids = self._document.selection
        if not ids or ids[-1] != layer.id:
            self._document.select([layer.id])

    def _select(self, picked: set[Picked]) -> None:
        """Their curves come into sight in the graph."""
        wanted = {channel for channel, _ in picked}
        shown = {one.id for one in self.graph.shown}
        add_to = bool(wanted & shown)
        for one in self.graph.channels:
            if one.id in wanted - shown:
                self.graph.show(one.id, add_to)
                add_to = True
        self.graph.select(picked)

    def press(self, spot: Spot, place: QPointF, event) -> None:
        layer, channel, index, name = spot
        more = bool(event.modifiers() & (Qt.ControlModifier | Qt.ShiftModifier))
        left = event.button() == Qt.LeftButton
        self._choose(layer)
        self.picked = True
        graph = self.graph
        if name:
            if left:
                self._select((graph.selected if more else set()) | {(channel.id, i) for i, _ in self._visible(layer, channel.id)})
            return
        if index < 0:
            if left:
                if not more:
                    graph.select(set())
                self.mode, self._from, self._first = "box", place, set(graph.selected)
                self._base = layer
            return
        picked = (channel.id, index)
        if more and left:
            self._select(graph.selected ^ {picked})
            if picked not in graph.selected:
                return
        elif picked not in graph.selected:
            self._select({picked})
        if left:
            self.mode, self._held, self._base = "key", picked, self._document.project.layer(layer.id)
            self._from = place
            self._drags += 1

    def move(self, place: QPointF, modifiers) -> None:
        if self.mode == "box":
            self._box = QRectF(self._from, place).normalized()
            layer = self._document.project.layer(self._base.id)
            if layer:
                top = self._timeline.keys_top(layer)
                self._select(self._first | {
                    (one.id, i) for number, one in enumerate(self.rows(layer)) for i, x in self._visible(layer, one.id)
                    if self._box.contains(QPointF(x, top + (number + 0.5) * KEY_ROW))})
        elif self.mode == "key":
            timeline, base = self._timeline, self._base
            channel, index = self._held
            old = base.time_of(keys_of(base, channel)[index].time)
            view, width = timeline.view, timeline.width()
            seconds = old + view.time_at(place.x(), width) - view.time_at(self._from.x(), width)
            pulled = timeline.pull(seconds, bool(modifiers & Qt.ControlModifier))
            self._shift(self._document.project.snap(seconds) if pulled is None else pulled, old)
        self._timeline.update()

    def _shift(self, seconds: float, old: float) -> None:
        merge, graph = f"key rows{self._drags}", self.graph
        if graph.selected == {self._held} and self._held[0] == SPEED:
            # Its place changes how long the footage before it takes; that has to be searched for.
            graph.place(seconds, graph.only[2].value, merge)
        else:
            graph.moved(self._base, graph.selected, seconds - old, lambda _, value: value, merge)

    def release(self) -> None:
        self.mode, self._box, self._base = "", None, None
        self._document.end_merge()

    def double_click(self, spot: Spot, seconds: float) -> None:
        """On an empty place of a row: a new keyframe."""
        self._choose(spot.layer)
        self.graph.show(spot.channel.id)
        self.graph.add(seconds, spot.channel.id)
        self.picked = True

    def fill_menu(self, menu: QMenu, spot: Spot) -> None:
        graph = self.graph
        if graph.selected:
            only = graph.only
            for key, name in SHAPES:
                action = menu.addAction(name, lambda key=key: graph.shape(key))
                action.setCheckable(True)
                action.setChecked(bool(only) and shape_of(only[2]) == key)
            menu.addSeparator()
            menu.addAction("Delete Keyframes" if len(graph.selected) > 1 else "Delete Keyframe", graph.delete)
        menu.addAction("Hide Keyframes", lambda: self.toggle([spot.layer]))

    def tip(self, spot: Spot) -> str:
        if spot.name:
            return "Click to select all of its keyframes" + ("" if spot.channel.shape else " and to see its curve in the Graph Editor")
        if spot.index < 0:
            return "Double-click to add a keyframe"
        key = keys_of(spot.layer, spot.channel.id)[spot.index]
        return f"{spot.channel.name}: {key.value if spot.channel.shape else f'{key.value:g}{spot.channel.unit}'}\n{format_time(spot.layer.time_of(key.time))}"

    # --- drawing ---

    def draw(self, painter: QPainter, layer: Layer, chosen: bool, seconds: float) -> None:
        rows = self.rows(layer)
        if not rows:
            return
        timeline, left, back, text = self._timeline, self._left, theme["timeline"], theme["text"]
        top, width = timeline.keys_top(layer), timeline.width()
        active = bool(self.graph and self._document.layer and self._document.layer.id == layer.id)
        selected = self.graph.selected if active else set()
        shown = {one.id for one in self.graph.shown} if active else set()
        begin = timeline.x_at(layer.start)
        area = QRectF(left, top, width - left, len(rows) * KEY_ROW)
        painter.fillRect(area, mix(back, theme["window"], 0.35))
        painter.fillRect(QRectF(begin, top, timeline.x_at(layer.end) - begin, area.height()).intersected(area),
                         mix(back, text, 0.07 if chosen else 0.035))
        time, _ = layer.moment(seconds, self._document.project.frame)
        everything, metrics = channels(layer), painter.fontMetrics()
        for number, one in enumerate(rows):
            box = QRectF(0, top + number * KEY_ROW, left, KEY_ROW)
            if box.bottom() < 0 or box.top() > timeline.height():
                continue
            middle, color = box.center().y(), channel_color(everything, one.id)
            painter.fillRect(box, mix(theme["panel"], theme["accent"], 0.2 if one.id in shown else 0.07 if chosen else 0.0))
            painter.setPen(Qt.NoPen)
            painter.setBrush(color)
            painter.drawEllipse(QPointF(62, middle), 3.2, 3.2)
            value = value_of(layer, one.id, time)
            label = one.text(value)
            painter.setPen(theme.dim)
            painter.drawText(box.adjusted(0, 0, -8, 0), Qt.AlignRight | Qt.AlignVCenter, label)
            painter.setPen(text if one.id in shown else mix(theme["panel"], text, 0.75))
            room = box.adjusted(74, 0, -16 - metrics.horizontalAdvance(label), 0)
            painter.drawText(room, Qt.AlignLeft | Qt.AlignVCenter, metrics.elidedText(one.name, Qt.ElideRight, int(room.width())))
            painter.save()
            painter.setClipRect(area)
            painter.setPen(QPen(mix(back, text, 0.1), 1))
            painter.drawLine(QPointF(left, box.bottom()), QPointF(width, box.bottom()))
            places = self._visible(layer, one.id)
            if len(places) > 1:
                painter.setPen(QPen(mix(back, color, 0.55), 1.4))
                painter.drawLine(QPointF(places[0][1], middle), QPointF(places[-1][1], middle))
            keys = keys_of(layer, one.id)
            for i, x in places:
                if left - 8 <= x <= width + 8:
                    on = (one.id, i) in selected
                    painter.setPen(QPen(back, 1))
                    painter.setBrush(theme["keyframe"] if on else color)
                    self._draw_key(painter, QPointF(x, middle), 6.5 if on else 5.5, keys[i].ease == "hold")
            painter.restore()

    @staticmethod
    def _draw_key(painter: QPainter, at: QPointF, size: float, hold: bool) -> None:
        if hold:  # a square, as it stays
            painter.drawRect(QRectF(at.x() - size * 0.75, at.y() - size * 0.75, size * 1.5, size * 1.5))
        else:
            painter.drawPolygon(QPolygonF([at + QPointF(0, -size), at + QPointF(size, 0),
                                           at + QPointF(0, size), at + QPointF(-size, 0)]))

    def draw_box(self, painter: QPainter) -> None:
        if self._box:
            color = theme["accent"]
            painter.setPen(QPen(color, 1))
            color.setAlpha(40)
            painter.setBrush(color)
            painter.drawRect(self._box)
