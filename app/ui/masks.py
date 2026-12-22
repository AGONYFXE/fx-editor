"""Masks in the preview: the pen, and dragging points, handles, the frame and
the whole mask. The masks themselves are effects of the layer."""
import math

import numpy as np
from PySide6.QtCore import QObject, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QMenu

from app.effects.model import Effect
from app.effects.shapes import Outline, corner, is_corner
from app.ui.on_layer import Places

COLORS = ("#ffd23f", "#4fd8ff", "#ff7ad9", "#7cf07c", "#ff9a4d", "#a99bff")
GRAB, GRAB_LINE = 8, 6
AWAY = 13  # of the frame from the mask, in pixels of the screen
TURN = 22  # of the round handle from the frame
STICK = 6
FRAME = {"tl": (0, 0), "t": (0.5, 0), "tr": (1, 0), "r": (1, 0.5), "br": (1, 1), "b": (0.5, 1), "bl": (0, 1), "l": (0, 0.5)}
CURSORS = {"tl": Qt.SizeFDiagCursor, "br": Qt.SizeFDiagCursor, "tr": Qt.SizeBDiagCursor, "bl": Qt.SizeBDiagCursor,
           "l": Qt.SizeHorCursor, "r": Qt.SizeHorCursor, "t": Qt.SizeVerCursor, "b": Qt.SizeVerCursor}


def _point(place) -> QPointF:
    return QPointF(float(place[0]), float(place[1]))


def _far(one: QPointF, two: QPointF) -> float:
    return math.hypot(one.x() - two.x(), one.y() - two.y())


class MaskTool(QObject):
    changed = Signal()
    began = Signal()  # the pen: other tools stop

    def __init__(self, owner):
        super().__init__(owner)
        self._owner = owner  # the Effects tab, which changes the project
        self.area = None  # the preview
        self.pen = False
        self.drawing: list[list[float]] = []  # points of a mask that isn't closed yet
        self._drawn_on = 0
        self._chosen = 0, 0  # layer and effect
        self.points: set[int] = set()  # the chosen ones of that mask
        self._part: tuple = ()  # what is dragged
        self._drags = 0
        self._closed = False

    # --- which mask ---

    @property
    def layer(self):
        layer = self._owner.layer
        return layer if layer and self.area and self.area.usable(layer) else None

    @property
    def masks(self) -> list[Effect]:
        """Those that can be seen in the preview: while the Effects tab is open."""
        layer = self.layer
        if not layer or not self.area.show_handles or not (self._owner.in_sight or self.pen):
            return []
        return [effect for effect in layer.effects if effect.kind == "mask" and effect.on]

    @property
    def current(self) -> Effect | None:
        layer = self.layer
        return next((one for one in self.masks if (layer.id, one.id) == self._chosen), None)

    @property
    def chosen(self) -> int:
        """Number of the effect, also while the playhead is elsewhere."""
        layer = self._owner.layer
        return self._chosen[1] if layer and layer.id == self._chosen[0] else 0

    def choose(self, effect_id: int) -> None:
        layer = self._owner.layer
        chosen = (layer.id, effect_id) if layer and effect_id else (0, 0)
        if chosen != self._chosen:
            self._chosen, self.points = chosen, set()
            self.changed.emit()

    def color(self, effect_id: int) -> QColor:
        layer = self._owner.layer
        ids = [one.id for one in layer.effects if one.kind == "mask"] if layer else []
        return QColor(COLORS[(ids.index(effect_id) if effect_id in ids else 0) % len(COLORS)])

    def outline(self, effect: Effect) -> Outline:
        return self._owner.now(effect, "path")

    def refresh(self) -> None:
        """The project or the selection has changed."""
        layer = self._owner.layer
        if self.drawing and (not layer or layer.id != self._drawn_on):
            self.drawing = []
        ids = {(layer.id, one.id) for one in layer.effects if one.kind == "mask"} if layer else set()
        if self._chosen not in ids and self._chosen[0] == (layer.id if layer else 0):
            self._chosen, self.points = (0, 0), set()
        current = self.current
        if current and self.points:
            count = len(self.outline(current).points)
            self.points = {i for i in self.points if i < count}

    def write(self, effect: Effect, outline: Outline, label: str, merge: str = "") -> None:
        self._owner.put_shape(effect.id, "path", outline, label, merge)

    # --- the pen ---

    def set_pen(self, on: bool) -> None:
        if on and not self._owner.layer and not any(map(self.area.usable, self.area.project.layers)):
            self._owner.notice.emit("Put a video or picture on the timeline first, then draw around something in it")
            on = False
        if on:
            self.began.emit()
            self._owner.pause()
            self._owner.notice.emit("Click to add points, drag for a curve. Click the first point to finish, Backspace takes one back, Esc cancels")
        self.pen, self.drawing = on, []
        self.changed.emit()

    def undo_point(self) -> bool:
        if not self.drawing:
            return False
        self.drawing.pop()
        self.changed.emit()
        return True

    def finish(self) -> bool:
        """Closes the line, which makes it a mask."""
        if len(self.drawing) < 3:
            if self.drawing:
                self._owner.notice.emit("A mask needs at least three points")
            return False
        outline, self.drawing, self.pen, self._part = Outline.of(self.drawing), [], False, ()
        self._owner.add_outline(outline)
        self.changed.emit()
        return True

    def _press_pen(self, place: QPointF) -> None:
        if not self.drawing:
            found = self._line_near(place)
            if found:  # on a mask that is there already: another point for it
                self._insert(*found)
                return
            layer = self.layer or self.area.layer_at(place)
            if not layer or layer.kind == "audio":
                self._owner.notice.emit("Click on a clip that can be seen here")
                return
            self._owner.select(layer.id)
            self._drawn_on = layer.id
        if not self.layer:
            self._owner.notice.emit("Move the playhead back onto the clip to go on drawing")
            return
        places = Places(self.area, self.layer)
        if not places.possible:
            return
        if len(self.drawing) >= 3 and _far(places.screen(*self.drawing[0][:2]), place) <= GRAB + 2:
            self._closed = self.finish()
            return
        self.drawing.append(list(corner(*places.own(place))))
        self._part, self._from = ("pull",), place
        self.changed.emit()

    # --- what is under the mouse ---

    def _near_line(self, outline: Outline, places: Places, place: QPointF) -> tuple[float, float]:
        """How far away it is on the screen, and where on it (its side and the part of it)."""
        line, sides = outline.line
        line = places.many(line)
        after, more = np.roll(line, -1, 0), np.append(sides[1:], len(outline.points))
        way, here = after - line, np.array([place.x(), place.y()])
        part = np.clip(((here - line) * way).sum(1) / np.maximum((way ** 2).sum(1), 1e-9), 0, 1)
        away = np.hypot(*(line + way * part[:, None] - here).T)
        best = int(away.argmin())
        return float(away[best]), float(sides[best] + (more[best] - sides[best]) * part[best])

    def _line_near(self, place: QPointF) -> tuple[Effect, float] | None:
        masks = self.masks
        if not masks:
            return None
        places = Places(self.area, self.layer)
        for mask in sorted(masks, key=lambda one: one.id != self.chosen):
            away, side = self._near_line(self.outline(mask), places, place)
            if away <= GRAB_LINE:
                return mask, side
        return None

    def _frame(self, outline: Outline, places: Places) -> dict[str, QPointF]:
        """Handles around the mask, a little away from it."""
        left, top, right, bottom = outline.bounds
        spots = places.many([(left, top), (right, top), (left, bottom)])
        across = spots[1] - spots[0]
        down = spots[2] - spots[0]
        across, down = (way / max(np.hypot(*way), 1e-6) for way in (across, down))
        result = {}
        for name, (x, y) in FRAME.items():
            here = places.many([(left + (right - left) * x, top + (bottom - top) * y)])[0]
            result[name] = _point(here + across * (2 * x - 1) * AWAY + down * (2 * y - 1) * AWAY)
        top_middle = np.array([result["t"].x(), result["t"].y()])
        result["turn"] = _point(top_middle - down * TURN)
        return result

    def _handles(self, outline: Outline, places: Places) -> list[tuple[int, int, QPointF]]:
        """The handles of the chosen points: number, 2 for the one before and 4 for the one after, and where."""
        return [(i, side, places.screen(point[0] + point[side], point[1] + point[side + 1]))
                for i, point in enumerate(outline.points) if i in self.points
                for side in (2, 4) if max(abs(point[side]), abs(point[side + 1])) > 1e-7]

    def part_at(self, place: QPointF) -> tuple:
        current = self.current
        if current:
            outline, places = self.outline(current), Places(self.area, self.layer)
            for number, side, spot in self._handles(outline, places):
                if _far(spot, place) <= GRAB:
                    return "handle", number, side
            spots = places.many([point[:2] for point in outline.points])
            away = np.hypot(spots[:, 0] - place.x(), spots[:, 1] - place.y())
            if away.min() <= GRAB:
                return "point", int(away.argmin())
            for name, spot in self._frame(outline, places).items():
                if _far(spot, place) <= GRAB:
                    return ("turn",) if name == "turn" else ("frame", name)
        found = self._line_near(place)
        if found:
            return "line", found[0].id, found[1]
        if current and QPolygonF(list(map(_point, places.many(outline.line[0])))).containsPoint(place, Qt.WindingFill):
            return ("inside",)
        return ()

    def cursor(self, place: QPointF):
        """None: this is not for a mask."""
        if self.pen:
            return Qt.CrossCursor
        part = self.part_at(place)
        if not part:
            return None
        return (CURSORS[part[1]] if part[0] == "frame" else Qt.CrossCursor if part[0] == "turn" else
                Qt.SizeAllCursor if part[0] == "inside" else Qt.PointingHandCursor)

    # --- mouse ---

    @property
    def dragging(self) -> bool:
        return bool(self._part)

    def press(self, place: QPointF, modifiers) -> bool:
        """False: the click is for something else."""
        self._closed = False
        if self.pen:
            self._press_pen(place)
            return True
        part = self.part_at(place)
        if not part:
            self.choose(0)  # from now on the layer can be dragged here
            return False
        if part[0] == "line" and part[1] != self.chosen:
            self.choose(part[1])
        if part[0] == "point":
            if modifiers & Qt.ShiftModifier:
                self.points ^= {part[1]}
            elif part[1] not in self.points:
                self.points = {part[1]}
            if modifiers & Qt.AltModifier:
                self.points, part = {part[1]}, ("new handles", part[1])
        self._owner.pause()
        self._drags += 1
        self._part, self._from, self._base = part, place, self.outline(self.current)
        self._begin = Places(self.area, self.layer).own(place)
        self._moved = False
        self.changed.emit()
        return True

    def _pull(self, places: Places, values, axis: int) -> float:
        """How far to go so that one of these places lies on an edge or in the middle of the layer."""
        size = (places.wide, places.high)[axis]
        found = [target - value for value in values for target in (0.0, 0.5, 1.0) if abs(target - value) * size <= STICK]
        return min(found, key=abs, default=0.0)

    def move(self, place: QPointF, modifiers) -> None:
        if not self._part:
            return
        layer = self.layer
        if not layer:
            return
        places = Places(self.area, layer)
        here = places.own(place)
        if self._part[0] == "pull":  # the pen: handles for the point that was just set
            if _far(place, self._from) >= 3:
                x, y = here - self.drawing[-1][:2]
                self.drawing[-1][2:] = [-x, -y, x, y]
            self.changed.emit()
            return
        current = self.current
        if not current or not self._moved and _far(place, self._from) < 3:
            return
        self._moved = True
        base, kind, size = self._base, self._part[0], np.array(places.size, float)
        free, straight = bool(modifiers & Qt.ControlModifier), bool(modifiers & Qt.ShiftModifier)
        way = here - self._begin
        if kind in ("inside", "line", "point"):
            if straight:
                way[int(abs(way[0]) * places.wide > abs(way[1]) * places.high)] = 0.0
            if not free:
                left, top, right, bottom = base.bounds
                spot = base.points[self._part[1]] if kind == "point" else ()
                edges = ((spot[0],), (spot[1],)) if spot else ((left, (left + right) / 2, right), (top, (top + bottom) / 2, bottom))
                for axis in (0, 1):
                    if way[axis] or not straight:
                        way[axis] += self._pull(places, [edge + way[axis] for edge in edges[axis]], axis)
            new, label = base.moved(*way, self.points if kind == "point" else None), "Move mask" if kind != "point" else "Reshape mask"
        elif kind in ("handle", "new handles"):
            new, label = self._bent(base, here, size, bool(modifiers & Qt.AltModifier)), "Reshape mask"
        elif kind == "turn":
            left, top, right, bottom = base.bounds
            middle = np.array([(left + right) / 2, (top + bottom) / 2])
            one, two = (self._begin - middle) * size, (here - middle) * size
            angle = math.atan2(two[1], two[0]) - math.atan2(one[1], one[0])
            if straight:
                angle = round(angle / (math.pi / 12)) * math.pi / 12
            matrix = np.array([[math.cos(angle), -math.sin(angle)], [math.sin(angle), math.cos(angle)]])
            new, label = base.turned(np.diag(1 / size) @ matrix @ np.diag(size), middle), "Rotate mask"
        else:
            new, label = self._resized(base, way, places, straight, bool(modifiers & Qt.AltModifier), free), "Resize mask"
        if new.fine:
            self.write(current, new, label, f"mask{self._drags}")

    def _bent(self, base: Outline, here, size, alone: bool) -> Outline:
        number = self._part[1]
        point = list(base.points[number])
        way = here - point[:2]
        if self._part[0] == "new handles":
            point[2:] = [*-way, *way]
        else:
            side = self._part[2]
            other = 6 - side
            one, two = np.array(point[side:side + 2]) * size, np.array(point[other:other + 2]) * size
            long = np.hypot(*one) * np.hypot(*two)
            point[side:side + 2] = way
            if not alone and long > 1e-9 and np.dot(one, two) < -0.999 * long and np.hypot(*(way * size)) > 1e-6:
                point[other:other + 2] = -(way * size) / np.hypot(*(way * size)) * np.hypot(*two) / size  # stays a smooth curve
        return Outline.of((*base.points[:number], point, *base.points[number + 1:]))

    def _resized(self, base: Outline, way, places: Places, even: bool, middle: bool, free: bool) -> Outline:
        left, top, right, bottom = base.bounds
        low, high = np.array([left, top]), np.array([right, bottom])
        part = np.array(FRAME[self._part[1]])
        grow, still = np.ones(2), (low + high) / 2
        for axis in (0, 1):
            if part[axis] == 0.5:
                continue
            edge, other = (high, low) if part[axis] else (low, high)
            if not middle:
                still[axis] = other[axis]
            new = edge[axis] + way[axis]
            if not free:
                new += self._pull(places, [new], axis)
            long = edge[axis] - still[axis]
            grow[axis] = max((new - still[axis]) / long, 0.01) if abs(long) > 1e-9 else 1.0
        if even:
            grow[:] = max(grow, key=lambda one: abs(math.log(one)))
        return base.turned(np.diag(grow), still)

    def release(self) -> None:
        if self._part and self._part[0] != "pull":
            self._owner.finish()
        self._part = ()
        self.changed.emit()

    def double_click(self, place: QPointF) -> bool:
        """A corner gets round, or the other way around. On the line: a new point."""
        if self.pen or self._closed:  # a double click on the first point has closed the line already
            self.finish()
            return True
        part = self.part_at(place)
        if not part:
            return False
        if part[0] == "point":
            self.toggle_corner(part[1])
        elif part[0] == "line":
            self._insert(next(one for one in self.masks if one.id == part[1]), part[2])
        return True

    # --- points ---

    def _insert(self, mask: Effect, side: float) -> None:
        outline, number = self.outline(mask).split(side)
        self.choose(mask.id)
        self.write(mask, outline, "Add point")
        self.points = {number}
        self.changed.emit()

    def toggle_corner(self, number: int) -> None:
        current = self.current
        if current:
            self.points = {number}
            self.write(current, self.outline(current).smoothed(number, *Places(self.area, self.layer).size), "Reshape mask")

    def delete(self) -> bool:
        """The last point of the pen, the chosen points, or else the chosen mask."""
        if self.pen:
            self.undo_point()
            return True
        current = self.current
        if not current:
            return False
        left = self.outline(current).without(self.points)
        if self.points and len(left.points) >= 3:
            self.points = set()
            self.write(current, left, "Delete point")
        else:
            self._owner.remove(current.id)
        return True

    def cancel(self) -> bool:
        if self.pen:
            self.set_pen(False)
            return True
        if self.current:
            self.choose(0)
            return True
        return False

    def menu(self, place: QPointF, parent) -> QMenu | None:
        part = self.part_at(place) if not self.pen else ()
        if not part:
            return None
        menu = QMenu(parent)
        mask = next(one for one in self.masks if one.id == (part[1] if part[0] == "line" else self.chosen))
        if part[0] == "point":
            sharp = is_corner(self.outline(mask).points[part[1]])
            menu.addAction("Round Point" if sharp else "Corner Point", lambda: self.toggle_corner(part[1]))

            def delete_point():
                self.points = {part[1]}
                self.delete()
            menu.addAction("Delete Point", delete_point).setEnabled(len(self.outline(mask).points) > 3)
            menu.addSeparator()
        elif part[0] == "line":
            menu.addAction("Add Point Here", lambda: self._insert(mask, part[2]))
            menu.addSeparator()
        invert = menu.addAction("Inverted", lambda: self._owner.set_by_name(mask.id, "invert", not mask.raw("invert")))
        invert.setCheckable(True)
        invert.setChecked(mask.raw("invert"))
        menu.addAction("Delete Mask", lambda: self._owner.remove(mask.id))
        return menu

    # --- drawing ---

    def paint(self, painter: QPainter, mouse: QPointF | None) -> None:
        masks = self.masks
        if not masks and not self.drawing:
            return
        places, current = Places(self.area, self.layer), self.current
        if not places.possible:
            return
        for mask in masks:
            outline, color, picked = self.outline(mask), self.color(mask.id), mask is current
            line = QPolygonF(list(map(_point, places.many(outline.line[0]))))
            self._stroke(painter, color, 1.8 if picked else 1.1, lambda line=line: painter.drawPolygon(line))
            if picked and not self.pen:
                self._paint_frame(painter, outline, places, color)
            if picked or self.pen:
                self._paint_points(painter, outline.points, places, color, self.points if picked else set())
        if self.drawing:
            self._paint_drawing(painter, places, mouse)

    @staticmethod
    def _stroke(painter: QPainter, color: QColor, width: float, draw) -> None:
        """Dark below light, to be seen on anything."""
        painter.setBrush(Qt.NoBrush)
        for pen in (QPen(QColor(0, 0, 0, 170), width + 1.8), QPen(color, width)):
            painter.setPen(pen)
            draw()

    def _paint_frame(self, painter: QPainter, outline: Outline, places: Places, color: QColor) -> None:
        frame = self._frame(outline, places)
        painter.setBrush(Qt.NoBrush)
        faint = QColor(color)
        faint.setAlpha(150)
        for pen in (QPen(QColor(0, 0, 0, 110), 2.4), QPen(faint, 1, Qt.DashLine)):
            painter.setPen(pen)
            painter.drawPolygon(QPolygonF([frame[name] for name in ("tl", "tr", "br", "bl")]))
            painter.drawLine(frame["t"], frame["turn"])
        painter.setPen(QPen(Qt.black, 1))
        painter.setBrush(Qt.white)
        for spot in frame.values():
            painter.drawEllipse(spot, 4, 4)

    def _paint_points(self, painter: QPainter, points, places: Places, color: QColor, chosen) -> None:
        for number in chosen:
            if number < len(points):
                point = points[number]
                middle = places.screen(*point[:2])
                for side in (2, 4):
                    if max(abs(point[side]), abs(point[side + 1])) > 1e-7:
                        end = places.screen(point[0] + point[side], point[1] + point[side + 1])
                        self._stroke(painter, color, 1.1, lambda: painter.drawLine(middle, end))
                        painter.setBrush(color)
                        painter.setPen(QPen(Qt.black, 1))
                        painter.drawEllipse(end, 3.5, 3.5)
        painter.setPen(QPen(Qt.black, 1))
        for number, spot in enumerate(places.many([point[:2] for point in points])):
            painter.setBrush(color if number in chosen else Qt.white)
            painter.drawRect(QRectF(spot[0] - 3.5, spot[1] - 3.5, 7, 7))

    def _paint_drawing(self, painter: QPainter, places: Places, mouse: QPointF | None) -> None:
        color, count = QColor(COLORS[0]), len(self.drawing)
        if count > 1:
            line, sides = Outline.of(self.drawing).line
            line = [*map(_point, places.many(line[sides < count - 1])), places.screen(*self.drawing[-1][:2])]
            self._stroke(painter, color, 1.8, lambda: painter.drawPolyline(QPolygonF(line)))
        if mouse is not None and not self._part:
            last = self.drawing[-1]
            path = np.linspace(0, 1, 25)[:, None]
            begin, end = np.array(last[:2]), places.own(mouse)
            bend = begin + last[4:]
            rest = 1 - path
            way = begin * rest ** 3 + 3 * bend * path * rest ** 2 + 3 * end * path ** 2 * rest + end * path ** 3
            painter.setPen(QPen(color, 1, Qt.DashLine))
            painter.drawPolyline(QPolygonF(list(map(_point, places.many(way)))))
        self._paint_points(painter, self.drawing, places, color, {count - 1})
        if count >= 3 and mouse is not None and _far(places.screen(*self.drawing[0][:2]), mouse) <= GRAB + 2:
            self._stroke(painter, color, 1.6, lambda: painter.drawEllipse(places.screen(*self.drawing[0][:2]), 9, 9))
