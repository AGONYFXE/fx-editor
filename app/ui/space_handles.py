"""The preview's handles for layers in 3D space: where they are seen, the arrows
to move them along their own directions, and flying with the camera.

Places are in pixels of the project, counted from the top left of the picture,
unless they are called a place on the screen."""
import math

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF, QTransform

from app.project import space
from app.project.document import Document
from app.project.model import Layer
from app.project.motion import shown, steady_of
from app.ui.icons import draw_icon
from app.ui.theme import theme

ARROW, GRAB, ICON = 62, 8, 13  # pixels on the screen
AXES = {"x": QColor("#ff4d4d"), "y": QColor("#5fd35f"), "z": QColor("#4d9bff")}
CLOSE = 0.02  # of the zoom: what is closer to the camera is left out of outlines
ORBIT = 0.3  # degrees for each pixel of the mouse
NEAREST = 10.0  # the camera stays this far away from what it looks at
EDGES = ((0, 1), (1, 3), (3, 2), (2, 0), (4, 5), (5, 7), (7, 6), (6, 4), (0, 4), (1, 5), (2, 6), (3, 7))


def _hull(points: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """The outline around points."""
    points = sorted(set(points))
    if len(points) < 3:
        return points

    def half(line):
        result = []
        for point in line:
            while len(result) > 1 and ((result[-1][0] - result[-2][0]) * (point[1] - result[-2][1])
                                       - (result[-1][1] - result[-2][1]) * (point[0] - result[-2][0])) <= 0:
                result.pop()
            result.append(point)
        return result[:-1]
    return half(points) + half(reversed(points))


class SpaceHandles:
    def __init__(self, area, document: Document, player):
        self._area, self._document, self._player = area, document, player

    # --- where things are ---

    @property
    def _project(self):
        return self._document.project

    @property
    def _now(self) -> float:
        return self._player.position

    def camera(self) -> Layer | None:
        return space.camera_of(self._project, self._now)

    def flown(self) -> Layer | None:
        """The camera that the picture is seen through, if it is the selected layer."""
        layer, camera = self._document.layer, self.camera()
        return layer if layer and camera and layer.id == camera.id and len(self._document.selection) == 1 else None

    def is_eye(self, layer: Layer) -> bool:
        camera = self.camera()
        return bool(camera and camera.id == layer.id)

    def transform(self, layer: Layer, picture: bool = False) -> QTransform:
        """From its own pixels, counted from its middle, to the project."""
        form = space.on_screen(self._project, layer, self._now)
        steady = steady_of(layer, self._now) if picture else None
        if steady is not None:
            form = form @ steady
        form = form / max(abs(form[2, 2]), 1e-3)
        return QTransform(form[0, 0], form[1, 0], form[2, 0], form[0, 1], form[1, 1], form[2, 1], form[0, 2], form[1, 2], form[2, 2])

    def _seen(self, places) -> list[tuple[float, float, float]]:
        """Places in space as x and y times the distance, and the distance."""
        matrix, zoom = space.camera_matrix(self._project, self._now)
        there = matrix[:3] @ np.array([(*place, 1.0) for place in places]).T
        half = self._project.width / 2, self._project.height / 2
        return [(x * zoom + half[0] * z, y * zoom + half[1] * z, z) for x, y, z in there.T]

    def spot(self, place) -> QPointF | None:
        """A place in space. None behind the camera."""
        (x, y, far), = self._seen([place])
        return QPointF(x / far, y / far) if far > self._close else None

    @property
    def _close(self) -> float:
        return max(space.NEAR, space.camera_matrix(self._project, self._now)[1] * CLOSE)

    def pivot(self, layer: Layer) -> np.ndarray:
        """What it turns around, in space."""
        now = layer.at(self._now)
        own = (0.0, 0.0, 0.0) if layer.kind in ("camera", "light") else (now.anchor_x, now.anchor_y, now.anchor_z)
        return (space.place_in_space(self._project, layer, self._now) @ (*own, 1.0))[:3]

    def _polygon(self, places) -> QPolygonF:
        """On the screen, without the part behind the camera."""
        points, near, result = self._seen(places), self._close, []
        for one, two in zip(points, [*points[1:], points[0]]):
            if one[2] > near:
                result.append(one)
            if (one[2] > near) != (two[2] > near):
                part = (near - one[2]) / (two[2] - one[2])
                result.append(tuple(a + (b - a) * part for a, b in zip(one, two)))
        return QPolygonF([self._area.to_screen(x / far, y / far) for x, y, far in result])

    def _box(self, layer: Layer) -> np.ndarray:
        """The eight corners of a model, in space."""
        half = layer.width / 2, layer.height / 2, layer.depth / 2
        own = np.array([(x * half[0], y * half[1], z * half[2], 1.0) for z in (-1, 1) for y in (-1, 1) for x in (-1, 1)])
        return (space.place_in_space(self._project, layer, self._now) @ own.T).T[:, :3]

    def outline(self, layer: Layer) -> QPolygonF:
        """On the screen. Empty if it can't be seen."""
        if layer.kind in ("camera", "light"):
            place = None if self.is_eye(layer) else self.spot(self.pivot(layer))
            if place is None:
                return QPolygonF()
            middle = self._area.to_screen(place.x(), place.y())
            return QPolygonF(QRectF(middle.x() - ICON, middle.y() - ICON, ICON * 2, ICON * 2))
        if layer.kind == "model":
            near = self._close
            points = [(x / far, y / far) for x, y, far in self._seen(self._box(layer)) if far > near]
            return QPolygonF([self._area.to_screen(*point) for point in _hull(points)])
        now = shown(self._project, layer, self._now)
        left, right = (now.crop_left / 50 - 1) * layer.width / 2, (1 - now.crop_right / 50) * layer.width / 2
        top, bottom = (now.crop_top / 50 - 1) * layer.height / 2, (1 - now.crop_bottom / 50) * layer.height / 2
        place = space.place_in_space(self._project, layer, self._now)
        return self._polygon([(place @ (x, y, 0.0, 1.0))[:3] for x, y in ((left, top), (right, top), (right, bottom), (left, bottom))])

    # --- arrows and the aim ---

    def arrows(self, layer: Layer) -> dict[str, tuple[QPointF, QPointF, float]]:
        """For each axis: where its arrow ends on the screen, its direction, and how many
        pixels of the project one step goes."""
        pivot = None if self.is_eye(layer) else self.spot(self.pivot(layer))
        if pivot is None:
            return {}
        steps = space.way_of(self._project, layer, self._now).T
        lengths = [float(np.hypot(*step)) for step in steps]
        largest = max(*lengths, 1e-6)
        begin, result = self._area.to_screen(pivot.x(), pivot.y()), {}
        for name, step, length in zip("xyz", steps, lengths):
            if length < largest * 0.3:  # it points at the viewer, or away
                way, strength = QPointF(0.7071, -0.7071), largest
            else:
                way, strength = QPointF(*(step / length)), length
            result[name] = begin + way * ARROW * min(max(length / largest, 0.6), 1.0), way, strength
        return result

    def aim(self, layer: Layer) -> QPointF | None:
        """Where the point that it looks at is on the screen."""
        if not space.aims(layer) or self.is_eye(layer):
            return None
        now = layer.at(self._now)
        place = self.spot((space.along(self._project, layer, self._now) @ (*space.aim_of(self._project, now), 1.0))[:3])
        return None if place is None else self._area.to_screen(place.x(), place.y())

    def part_at(self, layer: Layer, place: QPointF) -> str:
        pivot = None if self.is_eye(layer) else self.spot(self.pivot(layer))
        if pivot is not None:
            begin = self._area.to_screen(pivot.x(), pivot.y())
            for name, (end, way, _) in self.arrows(layer).items():
                along = QPointF.dotProduct(place - begin, way)
                beside = place - begin - way * along
                if 12 <= along <= math.hypot(*(end - begin).toTuple()) + GRAB and math.hypot(beside.x(), beside.y()) <= GRAB:
                    return f"axis {name}"
        aim = self.aim(layer)
        return "aim" if aim is not None and (aim - place).manhattanLength() <= GRAB + 4 else ""

    # --- moving ---

    def _slid(self, layer: Layer, place, moved: QPointF) -> np.ndarray:
        """How far a place in space goes when the mouse takes it along, as deep as it is, in the layer's own directions."""
        matrix, zoom = space.camera_matrix(self._project, self._now)
        far = max(float((matrix @ (*place, 1.0))[2]), space.NEAR)
        step = np.linalg.inv(matrix)[:3, :3] @ (moved.x() * far / zoom, moved.y() * far / zoom, 0.0)
        if layer.link and layer.link.place:
            step = np.linalg.inv(space.solid_form(space.along(self._project, layer, self._now))[:3, :3]) @ step
        return step

    @staticmethod
    def _changed(now: Layer, names, step) -> dict[str, float]:
        return {name: round(float(getattr(now, name) + one), 1) for name, one in zip(names, step) if abs(one) > 0.04}

    def moved(self, layer: Layer, moved: QPointF) -> dict[str, float]:
        """New numbers for a layer that is dragged through the picture."""
        return self._changed(layer.at(self._now), ("x", "y", "z"), self._slid(layer, self.pivot(layer), moved))

    def moved_aim(self, layer: Layer, moved: QPointF) -> dict[str, float]:
        now = layer.at(self._now)
        place = (space.along(self._project, layer, self._now) @ (*space.aim_of(self._project, now), 1.0))[:3]
        return self._changed(now, ("aim_x", "aim_y", "aim_z"), self._slid(layer, place, moved))

    def own(self, layer: Layer, place: QPointF) -> tuple[float, float] | None:
        """What lies under a place of the project, in pixels of the layer from the point it turns around."""
        transform = self.transform(layer)
        back, possible = transform.inverted()
        if not possible or abs(transform.determinant()) < 1e-4:  # seen from the side
            return None
        now, found = layer.at(self._now), back.map(place)
        return found.x() - now.anchor_x, found.y() - now.anchor_y

    def turned(self, layer: Layer, begin: QPointF, end: QPointF) -> float:
        """How far it was turned like a wheel, in degrees."""
        if layer.kind != "model":
            one, two = self.own(layer, begin), self.own(layer, end)
            if one and two:
                now = shown(self._project, layer, self._now, True)
                angle = lambda spot: math.atan2(spot[1] * now.scale_y, spot[0] * now.scale_x)
                return math.degrees(angle(two) - angle(one))
        pivot = self.spot(self.pivot(layer))
        if pivot is None:
            return 0.0
        one, two = begin - pivot, end - pivot
        # What is seen from behind turns the other way.
        facing = (space.camera_matrix(self._project, self._now)[0] @ space.place_in_space(self._project, layer, self._now))[2, 2]
        return math.degrees(math.atan2(two.y(), two.x()) - math.atan2(one.y(), one.x())) * (-1 if facing < 0 else 1)

    def grown(self, layer: Layer, begin: QPointF, end: QPointF, across: bool, down: bool) -> tuple[float, float]:
        """How much larger it gets when a handle goes from one place to the other."""
        one, two = (None, None) if layer.kind == "model" else (self.own(layer, begin), self.own(layer, end))
        if one is None or two is None:
            pivot = self.spot(self.pivot(layer))
            if pivot is None:
                return 1.0, 1.0
            one, two, across, down = (begin - pivot).toTuple(), (end - pivot).toTuple(), True, True
        if across and down:
            size = one[0] ** 2 + one[1] ** 2
            grow = (one[0] * two[0] + one[1] * two[1]) / size if size > 1e-6 else 1.0
            return grow, grow
        return (two[0] / one[0] if across and abs(one[0]) > 1e-6 else 1.0), (two[1] / one[1] if down and abs(one[1]) > 1e-6 else 1.0)

    # --- flying ---

    def fly(self, layer: Layer, how: str, across: float, down: float) -> dict[str, float]:
        """New numbers for the camera. `across` and `down`: pixels on the screen."""
        now, project = layer.at(self._now), self._project
        place = np.array((project.width / 2 + now.x, project.height / 2 + now.y, now.z))
        turn = space.own_place(project, layer, self._now)[:3, :3]
        aims = space.aims(layer)
        aim = np.array(space.aim_of(project, now)) if aims else place + turn[:, 2] * now.cam_zoom
        away = place - aim
        far = max(float(np.linalg.norm(away)), 1e-3)
        if how == "pan":
            step = -(turn[:, 0] * across + turn[:, 1] * down) * far / now.cam_zoom * project.width / max(
                self._area.canvas.picture_rect().width(), 1)
            place, aim = place + step, aim + step
        elif how == "dolly":
            place = aim + away / far * max(far * math.exp(down * 0.005), NEAREST)
        else:
            side = math.atan2(away[0], -away[2]) - math.radians(across * ORBIT)
            up = math.asin(min(max(away[1] / far, -1.0), 1.0)) - math.radians(down * ORBIT)
            up = min(max(up, math.radians(-89)), math.radians(89))
            there = aim + far * np.array((math.sin(side) * math.cos(up), math.sin(up), -math.cos(side) * math.cos(up)))
            found = {}
            if not aims:  # its rotation has to follow, and it keeps leaning as it did
                lean = space.toward(place, aim)[:3, :3].T @ turn
                x, y, z = space.angles(space.toward(there, aim)[:3, :3] @ lean)
                found = {"turn_x": x, "turn_y": y, "rotation": z}
            return {name: round(float(value), 2) for name, value in {
                "x": there[0] - project.width / 2, "y": there[1] - project.height / 2, "z": there[2], **found}.items()}
        found = {"x": place[0] - project.width / 2, "y": place[1] - project.height / 2, "z": place[2]}
        if aims and how == "pan":
            found |= {"aim_x": aim[0] - project.width / 2, "aim_y": aim[1] - project.height / 2, "aim_z": aim[2]}
        return {name: round(float(value), 2) for name, value in found.items()}

    # --- drawing ---

    def paint_icons(self, painter: QPainter, all_of_them: bool) -> None:
        """Lights and cameras can't be seen themselves."""
        for layer in self._project.layers:
            chosen = layer.id in self._document.selection
            if layer.kind not in ("camera", "light") or not layer.visible or not layer.active(self._now) or not (chosen or all_of_them):
                continue
            box = self.outline(layer).boundingRect()
            if box.isEmpty():
                continue
            painter.setPen(QPen(theme["accent"] if chosen else QColor(0, 0, 0, 140), 1.4))
            painter.setBrush(QColor(20, 20, 22, 170))
            painter.drawEllipse(box)
            color = QColor(layer.light.color) if layer.light else QColor("white")
            draw_icon(painter, layer.kind, QPointF(box.center().x() - 8, box.center().y() - 8), color)
            painter.setBrush(Qt.NoBrush)

    def paint_box(self, painter: QPainter, layer: Layer) -> None:
        near = self._close
        points = [self._area.to_screen(x / far, y / far) if far > near else None for x, y, far in self._seen(self._box(layer))]
        for one, two in EDGES:
            if points[one] is not None and points[two] is not None:
                painter.drawLine(points[one], points[two])

    def paint_arrows(self, painter: QPainter, layer: Layer) -> None:
        pivot, aim = None if self.is_eye(layer) else self.spot(self.pivot(layer)), self.aim(layer)
        if pivot is None:
            return
        begin = self._area.to_screen(pivot.x(), pivot.y())
        if aim is not None:
            painter.setPen(QPen(theme["keyframe"], 1.2, Qt.DashLine))
            painter.drawLine(begin, aim)
            for pen in (QPen(Qt.black, 3.4), QPen(theme["keyframe"], 1.6)):
                painter.setPen(pen)
                painter.drawEllipse(aim, 6, 6)
                for x, y in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    painter.drawLine(aim + QPointF(x, y) * 3, aim + QPointF(x, y) * 11)
        for name, (end, way, _) in self.arrows(layer).items():
            side = QPointF(-way.y(), way.x())
            for color, width in ((QColor(0, 0, 0, 150), 4.4), (AXES[name], 2.2)):
                painter.setPen(QPen(color, width, Qt.SolidLine, Qt.RoundCap))
                painter.drawLine(begin + way * 4, end - way * 7)
            painter.setPen(QPen(QColor(0, 0, 0, 150), 1))
            painter.setBrush(AXES[name])
            painter.drawPolygon(QPolygonF([end, end - way * 11 + side * 5, end - way * 11 - side * 5]))
            painter.setBrush(Qt.NoBrush)
            painter.setPen(AXES[name])
            painter.drawText(QRectF(end.x() + way.x() * 10 - 8, end.y() + way.y() * 10 - 8, 16, 16), Qt.AlignCenter, name.upper())
