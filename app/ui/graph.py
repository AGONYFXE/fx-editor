"""The Graph Editor: curves of everything that has keyframes on the selected
layer, with handles to shape them. The list at its left, or above them in a
narrow panel, chooses the curves."""
import math

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QInputDialog, QMenu, QSizePolicy

from app.common.timefmt import format_time
from app.effects.model import values_over
from app.project.channels import SPEED, Channel, Id, keys_of, value_of
from app.project.document import Document
from app.project.model import Layer
from app.timeline.curves import PRESETS
from app.timeline.graph_state import GraphState, Picked
from app.timeline.speed import MAX_SPEED, MIN_SPEED
from app.timeline.view import MARGIN, SharedView, TimeView
from app.ui.playhead import ruler_label, ruler_step
from app.ui.theme import mix, theme
from app.ui.timeline_widget import TimelineWidget

GRAB = 14
GRAB_HANDLE = 9
STICK = 6  # pixels within which a keyframe sticks to the playhead
EDGE = 9  # room above and below the graph
SPEED_LINES = (0.05, 0.1, 0.25, 0.5, 0.75, 1, 1.5, 2, 3, 4, 6, 8, 10)
MAIN_LINES = (0.1, 0.25, 0.5, 1, 2, 4, 8)
STICKY = (0.1, 0.25, 0.5, 1, 1.5, 2, 4)
LOW, HIGH = math.log2(MIN_SPEED), math.log2(MAX_SPEED)  # equal steps for "twice as fast"
SMALLEST = 0.06  # the closest vertical zoom, as a part of everything
ROW, LIST_TOP = 19, 46
NARROW = 620  # below this width the list goes above the curves
NARROW_LEFT, NARROW_TOP, TIMES = 50, 22, 18  # where they begin then, and the room for the times
COLORS = ("#ff6b6b", "#51cf66", "#ffa94d", "#b197fc", "#66d9e8", "#f783ac", "#d8e05a", "#74a0ff")
NO_SPEED = "Nothing is animated yet. Click a stopwatch to begin"
EMPTY = "Select a layer on the timeline to see its graph"
FIRST = "Double-click to add a keyframe and start a speed ramp"


def _round_step(span: float) -> float:
    """A step of 1, 2 or 5 that gives a handful of lines."""
    rough = max(span, 1e-9) / 5
    size = 10 ** math.floor(math.log10(rough))
    return next(size * part for part in (1, 2, 5, 10) if size * part >= rough)


def channel_color(channels: list[Channel], channel: Id) -> QColor:
    """Each curve has its own; speed has the one from the theme."""
    speed = theme["graph"]
    if channel == SPEED:
        return speed
    index = next((i for i, one in enumerate(one for one in channels if one.id != SPEED) if one.id == channel), 0)
    colors = [color for color in map(QColor, COLORS)  # not to be mixed up with speed
              if sum(abs(a - b) for a, b in zip(color.getRgb()[:3], speed.getRgb()[:3])) > 90]
    color = colors[index % len(colors)]
    return color.darker(150) if theme["timeline"].lightness() > 128 else color


class Graph(TimelineWidget):
    def __init__(self, state: GraphState, document: Document, view: TimeView, parent=None):
        super().__init__(SharedView(view), parent)
        self._beside = view.left  # where time begins on the timeline
        self._above = 0  # room for the list when it is above the curves
        self._list = QRectF()
        self.graph = state
        self._state = state.speed
        self._document = document
        self._drags = 0
        self._position = 0.0
        self._mode = ""  # key, handle, box
        self._grab = QPointF()
        self._pressed_at = QPointF()
        self._base: Layer | None = None
        self._held: tuple[Id, int, str] = (SPEED, -1, "")  # what is dragged: channel, keyframe, handle
        self._box: QRectF | None = None
        self._box_first: set[Picked] = set()
        self._hover: Picked | None = None
        self._low, self._high = 0.0, 1.0  # the visible part, from bottom to top
        self._ranges: dict[str, tuple[float, float]] = {}  # by family; stays while dragging
        self._top = 0  # first visible row of the list
        self.setMinimumHeight(70)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.ClickFocus)
        state.changed.connect(self._refresh)
        document.changed.connect(self._refresh)
        theme.changed.connect(self.update)
        self._refresh()

    @property
    def narrow(self) -> bool:
        return self._beside > 100 and self.width() < NARROW

    def _arrange(self):
        channels = len(self.graph.curves) if self.graph.layer and self.graph.shown else 0
        if self.narrow:
            rows = min(channels, max(1, min(7, int((self.height() * 0.42 - NARROW_TOP - TIMES) // ROW))))
            self.view.left = NARROW_LEFT
            self._above = NARROW_TOP + rows * ROW + TIMES if rows else 0
            self._list = QRectF(0, NARROW_TOP, self.width(), rows * ROW)
        else:
            self.view.left, self._above = self._beside, 0
            wide = self._beside - 46 if self._beside > 100 else 0
            self._list = QRectF(0, LIST_TOP, wide, max(0, self.height() - LIST_TOP))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._arrange()

    def _refresh(self):
        self._arrange()
        if not self._mode:
            self._find_ranges()
        self.update()

    @property
    def dragging(self) -> bool:
        return bool(self._mode)

    def cancel_drag(self):
        self._mode, self._box = "", None
        self._refresh()

    def set_position(self, seconds: float):
        self._position = seconds
        self.update()

    def color_of(self, channel: Id) -> QColor:
        return channel_color(self.graph.channels, channel)

    # --- up and down: every family of numbers has its own scale ---

    def _find_ranges(self):
        self._ranges = {"speed": (LOW, HIGH)}
        layer = self.graph.layer
        for one in self.graph.shown:
            if one.id == SPEED:
                continue
            keys = self.graph.keys(one.id)
            times = np.concatenate([np.linspace(layer.first, layer.last, 200), [key.time for key in keys]])
            values = values_over(keys, times)
            low, high = float(values.min()), float(values.max())
            if one.family in self._ranges:
                old = self._ranges[one.family]
                low, high = min(low, old[0]), max(high, old[1])
            self._ranges[one.family] = low, high
        for family, (low, high) in self._ranges.items():
            if family != "speed":
                room = max((high - low) * 0.16, 1.0 if high - low < 1e-6 else 0.0, (abs(high) + abs(low)) * 1e-4)
                self._ranges[family] = low - room, high + room

    def _part(self, channel: Channel, value: float) -> float:
        low, high = self._ranges.get(channel.family, (0.0, 1.0))
        if channel.id == SPEED:
            value = math.log2(min(max(value, MIN_SPEED), MAX_SPEED))
        return (value - low) / (high - low)

    def _value(self, channel: Channel, part: float) -> float:
        low, high = self._ranges.get(channel.family, (0.0, 1.0))
        value = low + part * (high - low)
        return 2 ** value if channel.id == SPEED else value

    def _room(self) -> float:
        return max(1.0, self.height() - self._above - 2 * EDGE)

    def _y(self, part: float) -> float:
        return self.height() - EDGE - (part - self._low) / (self._high - self._low) * self._room()

    def _part_at(self, y: float) -> float:
        return self._low + (self.height() - EDGE - y) / self._room() * (self._high - self._low)

    def y_of(self, channel: Id, value: float) -> float:
        return self._y(self._part(self.graph.channel(channel), value))

    def value_at_y(self, channel: Id, y: float) -> float:
        about = self.graph.channel(channel)
        if channel == SPEED:
            for speed in STICKY:
                if abs(self.y_at(speed) - y) <= 2:
                    return speed
        value = self._value(about, self._part_at(y))
        return round(min(max(value, about.low), about.high), about.decimals)

    def y_at(self, speed: float) -> float:
        return self._y((math.log2(speed) - LOW) / (HIGH - LOW))

    def zoom_vertical(self, factor: float, y: float) -> bool:
        place = min(max((self.height() - EDGE - y) / self._room(), 0.0), 1.0)
        around, height = self._part_at(y), self._high - self._low
        height = min(max(height / factor, SMALLEST), 1.0)
        self._set_low(around - place * height, height)
        return True

    def _set_low(self, low: float, height: float):
        self._low = min(max(low, 0.0), 1.0 - height)
        self._high = self._low + height
        self.update()

    def fit(self):
        self._low, self._high = 0.0, 1.0
        self.view.fit()
        self._refresh()

    # --- places ---

    def time_at(self, x: float) -> float:
        """On the timeline, at whole frames inside the clip."""
        layer, project = self.graph.layer, self._document.project
        seconds = project.snap(self.view.time_at(x, self.width()))
        return min(max(seconds, layer.start), max(layer.start, layer.end - project.frame))

    def point(self, index: int, channel: Id = SPEED) -> QPointF:
        key = self.graph.keys(channel)[index]
        return QPointF(self.x_at(self.graph.layer.time_of(key.time)), self.y_of(channel, key.value))

    def handle(self, channel: Id, index: int, side: str) -> QPointF | None:
        """Where a handle is: "out" goes to the next keyframe, "in" comes from the one before."""
        keys = self.graph.keys(channel)
        first = index if side == "out" else index - 1
        if not 0 <= first < len(keys) - 1 or keys[first].ease == "hold":
            return None
        one, two = keys[first], keys[first + 1]
        x, y = one.handles[:2] if side == "out" else one.handles[2:]
        time, value = one.time + (two.time - one.time) * x, one.value + (two.value - one.value) * y
        return QPointF(self.x_at(self.graph.layer.time_of(time)), self.y_of(channel, value))

    def _visible(self, point: QPointF) -> bool:
        return self.view.left - 7 <= point.x() <= self.width() - MARGIN + 7 and self._above <= point.y() <= self.height()

    def _key_near(self, place: QPointF) -> Picked | None:
        found = []
        for one in self.graph.shown:
            for index in self.graph.visible(one.id):
                point = self.point(index, one.id)
                if self._visible(point):
                    found.append(((point - place).manhattanLength(), one is not self.graph.active, (one.id, index)))
        distance, _, picked = min(found, default=(math.inf, False, None), key=lambda entry: entry[:2])
        return picked if distance <= GRAB else None

    def _handle_near(self, place: QPointF) -> tuple[Id, int, str] | None:
        found = []
        for channel, index in self.graph.selected:
            if self.graph.channel(channel).shape or index not in self.graph.visible(channel):
                continue
            for side in ("out", "in"):
                point = self.handle(channel, index, side)
                if point is not None:
                    away = (point - place).manhattanLength()
                    if away <= GRAB_HANDLE and away < (self.point(index, channel) - place).manhattanLength():
                        found.append((away, (channel, index, side)))
        return min(found, default=(0, None), key=lambda entry: entry[0])[1]

    def _row_at(self, place: QPointF) -> Channel | None:
        if not self._list.contains(place):
            return None
        index = int((place.y() - self._list.top()) // ROW) + self._top
        return self.graph.curves[index] if index < len(self.graph.curves) else None

    def row_center(self, channel: Id) -> QPointF:
        index = next(i for i, one in enumerate(self.graph.curves) if one.id == channel)
        return QPointF(60, self._list.top() + (index - self._top + 0.5) * ROW)

    # --- mouse and keyboard ---

    def wheelEvent(self, event):
        rows = max(0, len(self.graph.curves) - max(1, int(self._list.height() // ROW)))
        if rows and self._list.contains(event.position()) and not event.modifiers():
            self._top = min(max(self._top - round(event.angleDelta().y() / 120), 0), rows)
            self.update()
            event.accept()
        else:
            super().wheelEvent(event)

    def mousePressEvent(self, event):
        place = event.position()
        if self.pan_press(event):
            self._pressed_at = place
            return
        if not self.graph.layer:
            return
        more = bool(event.modifiers() & Qt.ControlModifier)
        row = self._row_at(place)
        if row:
            if event.button() == Qt.LeftButton:
                self.graph.show(row.id, more)
            return
        left = event.button() == Qt.LeftButton
        held = self._handle_near(place) if left else None
        self._base = self.graph.layer
        self._drags += left
        if held:
            channel, index, side = self._held = held
            self._mode, self._grab = "handle", place - self.handle(channel, index, side)
            return
        picked = self._key_near(place)
        selected = self.graph.selected
        if not picked:
            if not more:
                self.graph.select(())
            if left:
                self._mode, self._pressed_at = "box", place
                self._box_first = set(selected) if more else set()
            return
        if more and left:
            self.graph.select(selected ^ {picked})
            if picked not in self.graph.selected:
                return
        elif picked not in selected:
            self.graph.select({picked})
        if left:
            self._held = (*picked, "")
            self._pressed_at = self.point(picked[1], picked[0])
            self._mode, self._grab = "key", place - self._pressed_at

    def mouseMoveEvent(self, event):
        place = event.position()
        if self.pan_move(event):
            height = self._high - self._low
            moved = place.y() - self._pressed_at.y()
            self._pressed_at = place
            self._set_low(self._low + moved / self._room() * height, height)
            return
        if not self._mode:
            hover = self._key_near(place) if self.graph.layer else None
            over = bool(hover or self.graph.layer and self._handle_near(place))
            self.setCursor(Qt.SizeAllCursor if over else Qt.PointingHandCursor if self._row_at(place) else Qt.ArrowCursor)
            if hover != self._hover:
                self._hover = hover
                self.update()
        elif self._mode == "box":
            self._box = QRectF(self._pressed_at, place).normalized()
            inside = {(one.id, index) for one in self.graph.shown for index in self.graph.visible(one.id)
                      if self._box.contains(self.point(index, one.id))}
            self.graph.select(self._box_first | inside)
        elif self._mode == "handle":
            self._move_handle(place - self._grab, event.modifiers())
        elif self.graph.selected:
            self._move_keys(place - self._grab, event.modifiers())

    def _move_handle(self, place: QPointF, modifiers):
        channel, index, side = self._held
        keys, about = keys_of(self._base, channel), self.graph.channel(channel)
        first = index if side == "out" else index - 1
        if not about or not 0 <= first < len(keys) - 1:
            return
        one, two = keys[first], keys[first + 1]
        begin, end = self._base.time_of(one.time), self._base.time_of(two.time)
        seconds = min(max(self.view.time_at(place.x(), self.width()), begin), end)
        x = (self._base.source_at(seconds) - one.time) / (two.time - one.time)
        high = two.value - one.value
        y = (self._value(about, self._part_at(place.y())) - one.value) / high if abs(high) > 1e-9 else 0.0
        flat = 0.0 if side == "out" else 1.0
        if modifiers & Qt.ShiftModifier or abs(self.y_of(channel, one.value + high * flat) - place.y()) <= 3:
            y = flat
        self.graph.bend(self._base, channel, index, side, x, y, bool(modifiers & Qt.AltModifier), f"bend{self._drags}")

    def _move_keys(self, place: QPointF, modifiers):
        if modifiers & Qt.ShiftModifier:  # only sideways, or only up and down
            away = place - self._pressed_at
            place = QPointF(place.x(), self._pressed_at.y()) if abs(away.x()) > abs(away.y()) \
                else QPointF(self._pressed_at.x(), place.y())
        # Past an end of the visible part, the view scrolls on.
        place.setX(min(max(place.x(), self.view.left - 12), self.width() - MARGIN + 12))
        seconds = self.time_at(place.x())
        self.view.pan(min(0.0, seconds - self.view.start) + max(0.0, seconds - self.view.end))
        if abs(self.x_at(self._position) - place.x()) <= STICK:
            seconds = self._position
        merge = f"graph{self._drags}"
        channel, index, _ = self._held
        if len(self.graph.selected) == 1:
            self.graph.place(seconds, self.value_at_y(channel, place.y()), merge)
            return
        key = keys_of(self._base, channel)[index]
        up = self._part_at(place.y()) - self._part(self.graph.channel(channel), key.value)
        self.graph.moved(self._base, self.graph.selected, seconds - self._base.time_of(key.time), lambda one, value: self._value(
            self.graph.channel(one), self._part(self.graph.channel(one), value) + up) if abs(up) > 1e-9 else value, merge)

    def mouseReleaseEvent(self, event):
        if self.pan_release(event):
            return
        if event.button() == Qt.LeftButton and self._mode:
            self._mode, self._box = "", None
            self._document.end_merge()
            self._refresh()

    def leaveEvent(self, event):
        self._hover = None
        self.update()

    def add_at(self, seconds: float) -> bool:
        """At a moment on the timeline. For speed, also switches the ramp on."""
        return self.graph.add(seconds)

    def mouseDoubleClickEvent(self, event):
        place = event.position()
        if event.button() == Qt.LeftButton and self.graph.active and not self._row_at(place) and not self._key_near(place):
            self._mode = ""
            self.add_at(self.time_at(place.x()))

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Delete, Qt.Key_Backspace):
            self.graph.delete()
        else:
            super().keyPressEvent(event)

    def contextMenuEvent(self, event):
        self.cancel_drag()
        if not self.graph.active or self._row_at(QPointF(event.pos())):
            return
        menu = self.build_menu(QPointF(event.pos()))
        menu.exec(event.globalPos())
        menu.deleteLater()

    def build_menu(self, place: QPointF) -> QMenu:
        picked, state = self._key_near(place), self.graph
        if picked and picked not in state.selected:
            state.select({picked})
        menu = QMenu(self)
        if not picked:
            seconds = self.time_at(place.x())
            menu.addAction("Add keyframe here", lambda: self.add_at(seconds))
        elif state.only and not state.only[0].shape:
            menu.addAction("Set value...", self._type_value)
        if state.ways():
            for key, name, _, _ in PRESETS:
                menu.addAction(name, lambda key="ease" if key == "easy" else key: state.shape(key))
            menu.addAction("Linear", lambda: state.shape("linear"))
            menu.addAction("Hold", lambda: state.shape("hold"))
        menu.addSeparator()
        if picked:
            menu.addAction("Smooth: no corner here", state.smooth)
            menu.addAction("Delete", state.delete)
        else:
            menu.addAction("Show the whole graph", self.fit)
        return menu

    def _type_value(self):
        channel, _, key = self.graph.only
        value, accepted = QInputDialog.getDouble(
            self, "Keyframe", f"{channel.name} ({channel.unit.strip() or 'number'}):", key.value, channel.low, channel.high,
            channel.decimals)
        if accepted:
            self.graph.place(self.graph.layer.time_of(key.time), value)

    # --- drawing ---

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        back, text, view = theme["timeline"], theme["text"], self.view
        painter.fillRect(self.rect(), back)
        font = painter.font()
        font.setPointSizeF(7.5)
        painter.setFont(font)
        layer, shown = self.graph.layer, self.graph.shown
        if not layer or not shown or view.span <= 0:
            painter.setPen(theme.dim)
            painter.drawText(self.rect().adjusted(12, 0, -12, 0), Qt.AlignCenter | Qt.TextWordWrap, NO_SPEED if layer else EMPTY)
            return
        area = QRectF(view.left, self._above, self.width() - view.left - MARGIN, self.height() - self._above)
        if self._list.width() > 0:
            self._draw_names(painter, layer)
        if self._above:
            self._draw_times(painter, area)
        painter.setClipRect(area)
        self._draw_grid(painter, area, back, text)
        for one in shown:
            self._draw_curve(painter, area, one, 2 if one is shown[-1] else 1.3)
        for x in (self.x_at(layer.start), self.x_at(layer.end)):
            painter.setPen(QPen(mix(back, text, 0.3), 1, Qt.DotLine))
            painter.drawLine(QPointF(x, area.top()), QPointF(x, area.bottom()))
        painter.setClipping(False)
        x = self.x_at(self._position)
        if area.left() <= x <= area.right():
            painter.setPen(QPen(theme["accent"], 1.5))
            painter.drawLine(QPointF(x, area.top()), QPointF(x, area.bottom()))
        for one in shown:
            self._draw_keys(painter, one)
        self._draw_label(painter)
        if shown[-1].id == SPEED and not layer.ramp:
            painter.setPen(theme.dim)
            painter.drawText(area.adjusted(0, 0, 0, -6), Qt.AlignHCenter | Qt.AlignBottom | Qt.TextWordWrap, FIRST)
        if self._box:
            color = theme["accent"]
            painter.setPen(QPen(color, 1))
            color.setAlpha(40)
            painter.setBrush(color)
            painter.drawRect(self._box)

    def _draw_names(self, painter: QPainter, layer: Layer):
        width, text = self._list.width() - (20 if self._above else 10), painter.fontMetrics()
        length = f"{format_time(layer.length)} long"
        room = width - text.horizontalAdvance(length) - 12 if self._above else width
        painter.setPen(theme["text"])
        painter.drawText(QRectF(10, 2 if self._above else 6, room, 18), Qt.AlignLeft | Qt.AlignVCenter,
                         text.elidedText(layer.name, Qt.ElideRight, int(room)))
        painter.setPen(theme.dim)
        if self._above:
            painter.drawText(QRectF(10, 2, width, 18), Qt.AlignRight | Qt.AlignVCenter, length)
        else:
            painter.drawText(QRectF(10, 24, width, 18), Qt.AlignLeft | Qt.AlignVCenter, length)
        shown, active = self.graph.shown, self.graph.active
        time, _ = layer.moment(self._position, self._document.project.frame)
        for number, one in enumerate(self.graph.curves[self._top:]):
            row = QRectF(8, self._list.top() + number * ROW, width + 4, ROW - 1)
            if row.top() >= self._list.bottom() - 1:
                break
            if one in shown:
                painter.fillRect(row, mix(theme["timeline"], theme["accent"], 0.35 if one is active else 0.16))
            painter.setPen(Qt.NoPen)
            painter.setBrush(self.color_of(one.id))
            painter.drawEllipse(QPointF(row.left() + 8, row.center().y()), 3.5, 3.5)
            value = f"{value_of(layer, one.id, time):.{one.decimals}f}".rstrip("0").rstrip(".") + one.unit \
                if one.decimals else f"{value_of(layer, one.id, time):.0f}{one.unit}"
            painter.setPen(theme.dim)
            painter.drawText(row.adjusted(0, 0, -4, 0), Qt.AlignRight | Qt.AlignVCenter, value)
            painter.setPen(theme["text"] if one in shown else theme.dim)
            room = row.adjusted(17, 0, -10 - text.horizontalAdvance(value), 0)
            painter.drawText(room, Qt.AlignLeft | Qt.AlignVCenter, text.elidedText(one.name, Qt.ElideRight, int(room.width())))

    def _draw_times(self, painter: QPainter, area: QRectF):
        """Away from the timeline, the graph needs its own."""
        view = self.view
        step = ruler_step(view, self.width())
        painter.setPen(theme.dim)
        for number in range(int(view.start / step), int(view.end / step) + 2):
            x = self.x_at(number * step)
            if area.left() - 1 <= x < area.right() - 24:
                painter.drawText(QPointF(x, area.top() - 5), ruler_label(number * step, view.frame))

    def _draw_grid(self, painter: QPainter, area: QRectF, back: QColor, text: QColor):
        layer, view, active = self.graph.layer, self.view, self.graph.active
        left, right = self.x_at(layer.start), self.x_at(layer.end)
        painter.fillRect(QRectF(left, area.top(), right - left, area.height()).intersected(area), mix(back, text, 0.055))
        step = ruler_step(view, self.width())
        painter.setPen(QPen(mix(back, text, 0.09), 1))
        for number in range(int(view.start / step), int(view.end / step) + 2):
            x = self.x_at(number * step)
            painter.drawLine(QPointF(x, area.top()), QPointF(x, area.bottom()))
        if active.id == SPEED:
            close = self._room() / ((self._high - self._low) * (HIGH - LOW)) < 45  # pixels for one doubling
            lines, strong = MAIN_LINES if close else SPEED_LINES, 1
        else:
            low, high = self._value(active, self._low), self._value(active, self._high)
            size = _round_step((high - low) * min(1.0, 160 / self._room()) if self._room() < 160 else high - low)
            lines, strong = [i * size for i in range(math.floor(low / size), math.ceil(high / size) + 1)], 0
        label_y = math.inf
        for value in lines:
            y = self.y_of(active.id, value)
            if not area.top() <= y <= area.bottom():
                continue
            painter.setPen(QPen(mix(back, text, 0.34 if value == strong else 0.13), 1))
            painter.drawLine(QPointF(area.left(), y), QPointF(area.right(), y))
            if label_y - y >= 11:
                label_y = y
                painter.setPen(theme.dim)
                painter.setClipping(False)
                unit = active.unit.strip() if active.unit.strip() in ("x", "%", "°") else ""
                painter.drawText(QRectF(area.left() - 46, y - 7, 40, 14), Qt.AlignRight | Qt.AlignVCenter,
                                 f"{round(value, 4):.6g}{unit}")
                painter.setClipRect(area)

    def _draw_curve(self, painter: QPainter, area: QRectF, channel: Channel, width: float):
        layer, keys = self.graph.layer, self.graph.keys(channel.id)
        left, right = max(area.left(), self.x_at(layer.start)), min(area.right(), self.x_at(layer.end))
        if right <= left:
            return
        places = {left + i * 2.0 for i in range(int((right - left) / 2) + 1)} | {right}
        for index in self.graph.visible(channel.id):  # with the keyframes, so that sharp corners stay sharp
            x = self.point(index, channel.id).x()
            places |= {place for place in (x, x - 0.01) if left <= place <= right}
        places = np.array(sorted(places))
        times = layer.source_at(self.view.start + (places - self.view.left) / self.view.scale(self.width()))
        values = layer.curve.speeds(times) if channel.id == SPEED else values_over(keys, times)
        painter.setPen(QPen(self.color_of(channel.id), width))
        painter.drawPolyline(QPolygonF([QPointF(x, self._y(self._part(channel, value)))
                                        for x, value in zip(places.tolist(), values.tolist())]))

    def _draw_keys(self, painter: QPainter, channel: Channel):
        color = self.color_of(channel.id)
        for index in self.graph.visible(channel.id):
            point, picked = self.point(index, channel.id), (channel.id, index)
            if not self._visible(point):
                continue
            chosen = picked in self.graph.selected
            if chosen:
                for side in ("in", "out"):
                    place = self.handle(channel.id, index, side)
                    if place is not None:
                        painter.setPen(QPen(theme["keyframe"], 1.2))
                        painter.drawLine(point, place)
                        painter.setBrush(theme["timeline"])
                        painter.drawEllipse(place, 4, 4)
            size = 8 if chosen or picked == self._hover else 6
            painter.setPen(QPen(theme["timeline"], 1.2))
            painter.setBrush(theme["keyframe"] if chosen else color)
            painter.drawPolygon(QPolygonF([point + QPointF(0, -size), point + QPointF(size, 0),
                                           point + QPointF(0, size), point + QPointF(-size, 0)]))

    def _draw_label(self, painter: QPainter):
        picked = self._held[:2] if self._mode in ("key", "handle") else self._hover
        about = self.graph.channel(picked[0]) if picked else None
        if not about or picked[1] not in self.graph.visible(picked[0]):
            return
        key, point = self.graph.keys(picked[0])[picked[1]], self.point(picked[1], picked[0])
        if not self._visible(point):
            return
        label = f"{key.value:g}{about.unit}   {format_time(self.graph.layer.time_of(key.time))}"
        box = QRectF(painter.fontMetrics().boundingRect(label)).adjusted(-6, -3, 6, 3)
        x = min(max(point.x() + 12, 2.0), self.width() - box.width() - 2)
        y = point.y() - box.height() - 8
        box.moveTopLeft(QPointF(x, y if y > self._above + 2 else point.y() + 12))
        painter.setPen(QPen(theme.line, 1))
        painter.setBrush(theme["header"])
        painter.drawRoundedRect(box, 3, 3)
        painter.setPen(theme["text"])
        painter.drawText(box, Qt.AlignCenter, label)
