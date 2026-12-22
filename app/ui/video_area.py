"""The preview: the project's picture, and handles to move, resize and turn
layers with the mouse."""
import dataclasses
import logging
import math
import time

import moderngl
import numpy as np
from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QGuiApplication, QImage, QPainter, QPainterPath, QPen, QPolygonF, QSurfaceFormat, QTransform
from PySide6.QtOpenGLWidgets import QOpenGLWidget
from PySide6.QtWidgets import QWidget

from app.engine.compositor import Compositor, Item
from app.engine.frame_cache import FrameCache
from app.engine.player import Player
from app.project.document import Document
from app.project.links import leader_of, led_by
from app.project.model import Layer, Target
from app.project.motion import place_of, pose_of, shown, way_of
from app.roto.select import Stroke
from app.ui.effect_controls import EffectControls
from app.ui.roto import RotoTool
from app.ui.space_handles import SpaceHandles
from app.ui.theme import theme
from app.ui.tracking import TARGET_MIME, Tracking

log = logging.getLogger("preview")

GRAB = 9
STICK = 6  # pixels within which a layer sticks to the middle and the edges
TURN_HANDLE = 26  # pixels above the layer
TINY_SCALE = 0.1
LENS, LENS_ZOOM = 64, 4  # the magnifying glass while a target is dragged
TRAIL_S = 1.0
_HURRY_S = 0.2  # after a change with the mouse down, the next one may follow
_SLOW_S = 0.02  # a picture that takes longer is drawn smaller meanwhile
# Handles: place on the layer, from -1 to 1
CORNERS = {"tl": (-1, -1), "tr": (1, -1), "br": (1, 1), "bl": (-1, 1)}
SIDES = {"t": (0, -1), "r": (1, 0), "b": (0, 1), "l": (-1, 0)}


def gl_format() -> QSurfaceFormat:
    form = QSurfaceFormat()
    form.setVersion(3, 3)
    form.setProfile(QSurfaceFormat.CoreProfile)
    form.setSwapInterval(1)
    return form


class Canvas(QOpenGLWidget):
    def __init__(self, player: Player, parent=None):
        super().__init__(parent)
        self.setFormat(gl_format())
        self._player = player
        self._compositor: Compositor | None = None
        self.problem = ""
        self.drawn = 0  # pictures so far
        self.frames: FrameCache | None = None  # finished pictures
        self.from_cache = False  # was the last one such a picture?
        self.changed_at = 0.0  # by the clock: the project, with the mouse still down
        self._pace = 0.0  # seconds that a picture in full size takes
        self._sharp_timer = QTimer(self, singleShot=True, interval=round(_HURRY_S * 1000) + 20)
        self._sharp_timer.timeout.connect(self.update)
        self.only: tuple[int, int] | None = None  # for the eyedropper: this layer alone, as it goes into this effect
        player.repaint.connect(self.update)

    def initializeGL(self):
        # Called again when the panel moves to another window.
        try:
            self._compositor = Compositor(moderngl.create_context(require=330))
            self.context().aboutToBeDestroyed.connect(self._forget, Qt.DirectConnection)
        except Exception as error:
            log.exception("The graphics card can't draw the preview")
            self.problem = str(error)

    def _forget(self):
        if self._compositor:
            self.makeCurrent()
            self._compositor.release()
            self._compositor = None
            self.doneCurrent()

    def picture_rect(self) -> QRectF:
        """Where the project's picture is, in pixels of this widget."""
        project = self._player.project
        scale = min(self.width() / project.width, self.height() / project.height)
        width, height = project.width * scale, project.height * scale
        return QRectF((self.width() - width) / 2, (self.height() - height) / 2, width, height)

    def paintGL(self):
        if not self._compositor:
            return
        context = self._compositor.context
        ratio = self.devicePixelRatioF()
        rect, project = self.picture_rect(), self._player.project
        screen = context.detect_framebuffer(self.defaultFramebufferObject())
        width, height = max(1, round(rect.width() * ratio)), max(1, round(rect.height() * ratio))
        # No more detail than fits on screen; large projects stay quick this way.
        size = (min(width, project.width), min(height, project.height))
        finished = None
        if self.frames:
            self.frames.set_size(size)
            if self._player.as_finished and not self.only:
                finished = self.frames.find(project, self._player.position, size)
        self.from_cache = finished is not None
        if self.from_cache:
            self._compositor.keep(finished, size)
        else:
            part = self._part_of_size()
            began = time.perf_counter()
            self._compositor.compose(tuple(max(1, round(side * part)) for side in size), (project.width, project.height), self._items())
            if self._hurried:
                context.finish()  # or the time would not count what the graphics card does
                self._pace = (time.perf_counter() - began) / part ** 2
        screen.use()
        screen.viewport = (0, 0, round(self.width() * ratio), round(self.height() * ratio))
        back = theme["window"]
        screen.clear(back.redF() * 0.6, back.greenF() * 0.6, back.blueF() * 0.6, 1.0)
        bottom = round(self.height() * ratio) - round(rect.top() * ratio) - height
        self._compositor.show(screen, (round(rect.left() * ratio), bottom, width, height), self.from_cache)
        self.drawn += 1

    @property
    def _hurried(self) -> bool:
        return time.monotonic() - self.changed_at < _HURRY_S

    def _part_of_size(self) -> float:
        """While something is dragged, a heavy picture has less detail, so that it keeps up with the mouse."""
        if not self._hurried:
            return 1.0
        self._sharp_timer.start()
        return 1.0 if self._pace < _SLOW_S else 0.5 if self._pace < _SLOW_S * 5 else 0.35

    def touched(self) -> None:
        if QGuiApplication.mouseButtons() != Qt.NoButton:
            self.changed_at = time.monotonic()

    def _items(self) -> list[Item]:
        items = self._player.items()
        place = next((i for i, item in enumerate(items) if self.only and item.layer.id == self.only[0]), None)
        if place is None:
            return items
        layer, effects = items[place].layer, []
        for effect in layer.effects:
            if effect.id == self.only[1]:
                break
            effects.append(effect)
        plain = layer.change(effects=tuple(effects), opacity=100.0, blend="normal",
                             moves=tuple(move for move in layer.moves if move[0] != "opacity"))
        below = items[:place] if layer.kind == "adjust" else []
        return [*below, dataclasses.replace(items[place], layer=plain, mask=None, trail=())]

    def color_at(self, x: float, y: float) -> str | None:
        """Around a place of the project's picture, 0 to 1, from the picture itself and not from the screen."""
        if not self._compositor:
            return None
        project = self._player.project
        scale = min(1.0, 1920 / max(project.width, project.height))
        width, height = max(1, round(project.width * scale)), max(1, round(project.height * scale))
        data = np.empty((height, width, 4), np.uint8)
        self.makeCurrent()
        try:
            self._compositor.compose((width, height), (project.width, project.height), self._items())
            self._compositor.read_into(data)
        finally:
            self.doneCurrent()
            self.update()
        column, row = min(int(x * width), width - 1), min(int(y * height), height - 1)
        around = data[max(0, row - 1):row + 2, max(0, column - 1):column + 2, :3].reshape(-1, 3)
        return "#{:02x}{:02x}{:02x}".format(*(int(round(float(value))) for value in np.median(around, axis=0)))


class VideoArea(QWidget):
    double_clicked = Signal()
    mouse_moved = Signal()

    def __init__(self, document: Document, player: Player, tracking: Tracking, roto: RotoTool, parent=None):
        super().__init__(parent)
        self._document = document
        self._roto = roto
        self._stroke: list[QPointF] = []  # on the screen
        self._adding = True
        self._mouse: QPointF | None = None
        self._tracking = tracking
        self._lens: QImage | None = None
        self._target = 0  # the one being dragged
        self._player = player
        self.canvas = Canvas(player, self)
        self.space = SpaceHandles(self, document, player)
        self._bases: list[Layer] = []
        self._wheel_timer = QTimer(self, singleShot=True, interval=700)  # turning the wheel for a while is one step for undo
        self._wheel_timer.timeout.connect(document.end_merge)
        self._overlay = _Overlay(self)
        document.changed.connect(self.canvas.touched)
        self.setMinimumSize(240, 135)
        self.show_handles = True
        self._part = ""
        self._grab = QPointF()
        self._base: Layer | None = None
        self._guides: list[tuple[str, float]] = []
        self._hover = 0
        self._drags = 0
        self._overlay.setMouseTracking(True)
        self.effects: EffectControls | None = None  # its centers can be dragged here
        for signal in (document.changed, document.selection_changed, player.position_changed, theme.changed,
                       tracking.changed, roto.changed):
            signal.connect(self._overlay.update)

    def resizeEvent(self, event):
        self.canvas.setGeometry(self.rect())
        self._overlay.setGeometry(self.rect())
        self._overlay.raise_()

    @property
    def dragging(self) -> bool:
        return bool(self._part)

    def take_focus(self):
        self._overlay.setFocus()

    def owns(self, widget) -> bool:
        return widget is self._overlay

    def set_handles(self, shown: bool):
        self.show_handles = shown
        self._overlay.update()

    def hide_cursor(self, hidden: bool):
        self._overlay.setCursor(Qt.BlankCursor if hidden else Qt.ArrowCursor)

    def over(self, layer: Layer) -> bool:
        """Is the mouse on this layer?"""
        return self._usable(layer) and self.outline(layer).containsPoint(
            QPointF(self.mapFromGlobal(QCursor.pos())), Qt.OddEvenFill)

    # --- places ---

    def to_screen(self, x: float, y: float) -> QPointF:
        """From project pixels, counted from the top left."""
        rect, project = self.canvas.picture_rect(), self._document.project
        return QPointF(rect.left() + x * rect.width() / project.width, rect.top() + y * rect.height() / project.height)

    def to_project(self, place: QPointF) -> QPointF:
        rect, project = self.canvas.picture_rect(), self._document.project
        return QPointF((place.x() - rect.left()) * project.width / rect.width(),
                       (place.y() - rect.top()) * project.height / rect.height())

    def _middle(self, layer: Layer) -> QPointF:
        return self._transform(layer).map(QPointF(0, 0))

    def _transform(self, layer: Layer, picture: bool = False) -> QTransform:
        """From the layer's own pixels, counted from its middle, to the project.
        `picture`: with stabilizing, which moves the picture inside its frame."""
        if layer.in_space:
            return self.space.transform(layer, picture)
        pose = pose_of(self._document.project, layer, self._player.position)
        matrix = pose.picture if picture else pose.frame
        return QTransform(matrix[0, 0], matrix[1, 0], matrix[0, 1], matrix[1, 1], matrix[0, 2], matrix[1, 2])

    def _own(self, layer: Layer, moved: QPointF) -> tuple[float, float]:
        """A way through the picture in the layer's own position, which can be
        turned and resized by what it follows or is linked to."""
        way = way_of(self._document.project, layer, self._player.position)
        if abs(np.linalg.det(way)) < 1e-9:
            return 0.0, 0.0
        return tuple(np.linalg.solve(way, (moved.x(), moved.y())))

    def point_on(self, layer: Layer, across: float, down: float) -> QPointF:
        """A place on the layer, -1 to 1 in both directions, on the screen."""
        if layer.kind == "model":
            box = self.outline(layer).boundingRect()
            return QPointF(box.center().x() + across * box.width() / 2, box.center().y() + down * box.height() / 2)
        place = self._transform(layer).map(QPointF(across * layer.width / 2, down * layer.height / 2))
        return self.to_screen(place.x(), place.y())

    def outline(self, layer: Layer) -> QPolygonF:
        if layer.in_space:
            return self.space.outline(layer)
        now = shown(self._document.project, layer, self._player.position)
        left, right = now.crop_left / 50 - 1, 1 - now.crop_right / 50
        top, bottom = now.crop_top / 50 - 1, 1 - now.crop_bottom / 50
        return QPolygonF([self.point_on(layer, x, y) for x, y in ((left, top), (right, top), (right, bottom), (left, bottom))])

    def turn_handle(self, layer: Layer) -> QPointF:
        top, middle = self.point_on(layer, 0, -1), self.point_on(layer, 0, 0)
        away = top - middle
        size = math.hypot(away.x(), away.y()) or 1
        place = top + away / size * TURN_HANDLE
        # Inside the layer if there is no room beside it.
        return place if self.rect().contains(place.toPoint()) else top - away / size * TURN_HANDLE

    @property
    def project(self):
        return self._document.project

    def transform(self, layer: Layer) -> QTransform:
        return self._transform(layer)

    def usable(self, layer: Layer | None) -> bool:
        return self._usable(layer)

    def on_screen(self, length: float) -> float:
        """From pixels of the project."""
        return length * self.canvas.picture_rect().width() / self._document.project.width

    def _usable(self, layer: Layer | None) -> bool:
        return bool(layer and layer.visible and layer.has_picture and layer.active(self._player.position))

    def layer_at(self, place: QPointF) -> Layer | None:
        """Adjustment layers cover everything, so a click goes through them."""
        return next((layer for layer in self._document.project.layers
                     if self._usable(layer) and (layer.kind != "adjust" or layer.id in self._document.selection)
                     and self.outline(layer).containsPoint(place, Qt.OddEvenFill)), None)

    def part_at(self, place: QPointF) -> str:
        layer = self._document.layer
        if not self.show_handles or not self._usable(layer):
            return ""
        if layer.in_space:
            part = self.space.part_at(layer, place)
            if part or layer.kind in ("camera", "light") or self.outline(layer).isEmpty():
                return part or ("move" if self.outline(layer).containsPoint(place, Qt.OddEvenFill) else "")
        if not self._mask_chosen and (self.turn_handle(layer) - place).manhattanLength() <= GRAB + 3:
            return "turn"
        for name, (x, y) in {**CORNERS, **SIDES}.items():
            away = self.point_on(layer, x, y) - place
            if max(abs(away.x()), abs(away.y())) <= GRAB:
                return name
        return "move" if self.outline(layer).containsPoint(place, Qt.OddEvenFill) else ""

    # --- centers of effects ---

    def set_effects(self, effects: EffectControls):
        self.effects = effects
        effects.points_changed.connect(self._overlay.update)
        self.masks, self.liquify = effects.masks, effects.liquify
        for tool in (self.masks, self.liquify):
            tool.area = self
            tool.changed.connect(self._overlay.update)
            tool.began.connect(self._stop_others)
        self._roto.changed.connect(self._stop_for_roto)
        effects.dropper_changed.connect(self._on_dropper)
        self._lens_timer = QTimer(self, singleShot=True, interval=30)
        self._lens_timer.timeout.connect(self._new_lens)
        self._player.repaint.connect(self._forget_lens)

    # --- masks and Liquify ---

    @property
    def _mask_chosen(self) -> bool:
        """It has a handle to turn it, often in the same place as that of the layer."""
        return bool(self.effects and self.masks.current)

    def _stop_others(self):
        """The mouse is for one tool at a time."""
        if self._roto.active:
            self._roto.set_active(False)
        if self._tracking.placing:
            self._tracking.set_placing(False)
        if self.canvas.only:
            self.effects.use_dropper(0)
        self.take_focus()  # for Esc

    def _stop_for_roto(self):
        if self._roto.active:
            self.liquify.stop()
            if self.masks.pen:
                self.masks.set_pen(False)

    def double_click(self, event) -> bool:
        """True: it was meant for a mask or the brush."""
        if event.button() != Qt.LeftButton or not self.show_handles:
            return False
        if self.liquify.active:
            self.press(event)  # the second of two quick strokes
            return True
        if self.canvas.only or self._roto.active or self._tracking.placing:
            return False
        return self.masks.double_click(event.position())

    def key(self, event) -> bool:
        """Keys of the pen."""
        if self.masks.drawing and event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.masks.finish()
        elif not (self.masks.drawing and event.key() == Qt.Key_Backspace and self.masks.undo_point()):
            return False
        return True

    # --- the eyedropper ---

    def _on_dropper(self):
        self.canvas.only = self.effects.dropper
        self._lens = None
        self._lens_timer.start()
        self.canvas.update()
        self._overlay.setCursor(Qt.CrossCursor if self.canvas.only else Qt.ArrowCursor)
        if self.canvas.only:
            self.take_focus()  # for Esc
        self._overlay.update()

    def _forget_lens(self):
        """The picture has changed, so the magnifying glass needs a new one."""
        if self.canvas.only:
            self._lens_timer.start()

    def _new_lens(self):
        if self.canvas.only:
            self._lens = self.canvas.grabFramebuffer()
            self._overlay.update()

    def _take_color(self, place: QPointF) -> None:
        layer, rect = self._document.layer, self.canvas.picture_rect()
        if not self._usable(layer) or not rect.contains(place) or not self.outline(layer).containsPoint(place, Qt.OddEvenFill):
            self.effects.notice.emit("Click on the selected clip to take a color, or press Esc")
            return
        color = self.canvas.color_at((place.x() - rect.left()) / rect.width(), (place.y() - rect.top()) / rect.height())
        if color:
            self.effects.take_color(color)

    def _paint_dropper(self, painter: QPainter) -> None:
        if not self._mouse or not self.canvas.picture_rect().contains(self._mouse):
            return
        if self._lens is None:
            return  # until the mouse moves again
        self._paint_lens(painter, self._mouse)
        ratio = self._lens.width() / max(self.canvas.width(), 1)
        color = self._lens.pixelColor(min(int(self._mouse.x() * ratio), self._lens.width() - 1),
                                      min(int(self._mouse.y() * ratio), self._lens.height() - 1))
        box = QRectF(self._mouse.x() + 12, self._mouse.y() + 12, 26, 26)
        painter.setPen(QPen(Qt.black, 3))
        painter.setBrush(color)
        painter.drawRoundedRect(box, 4, 4)
        painter.setPen(QPen(Qt.white, 1.4))
        painter.drawRoundedRect(box, 4, 4)

    def effect_points(self) -> list[tuple[int, QPointF]]:
        layer = self._document.layer
        if not self.effects or not self.show_handles or not self._usable(layer):
            return []
        if layer.kind == "model":  # its effects see the whole picture
            project = self._document.project
            return [(number, self.to_screen(x / 100 * project.width, y / 100 * project.height)) for number, x, y in self.effects.points()]
        return [(number, self.point_on(layer, x / 50 - 1, y / 50 - 1)) for number, x, y in self.effects.points()]

    def _effect_at(self, place: QPointF) -> tuple[int, QPointF] | None:
        return next(((number, point) for number, point in reversed(self.effect_points())
                     if (point - place).manhattanLength() <= 10), None)

    def _move_effect(self, place: QPointF) -> None:
        layer, project = self._document.layer, self._document.project
        if layer and layer.kind == "model":
            spot = self.to_project(place + self._away)
            if (place - self._grab).manhattanLength() >= 2:
                self.effects.move_point(self._target, spot.x() / project.width * 100, spot.y() / project.height * 100)
            return
        back, possible = self._transform(layer).inverted() if layer else (None, False)
        if possible and (place - self._grab).manhattanLength() >= 2:
            own = back.map(self.to_project(place + self._away))
            self.effects.move_point(self._target, (own.x() / layer.width + 0.5) * 100, (own.y() / layer.height + 0.5) * 100)

    def _paint_effects(self, painter: QPainter) -> None:
        painter.setBrush(Qt.NoBrush)
        for _, middle in self.effect_points():
            for pen in (QPen(Qt.black, 3.4), QPen(theme["accent"], 1.6)):
                painter.setPen(pen)
                painter.drawEllipse(middle, 7, 7)
                for x, y in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    painter.drawLine(middle + QPointF(x, y) * 3, middle + QPointF(x, y) * 13)

    # --- tracking targets ---

    def _tracked_layer(self) -> Layer | None:
        layer = self._tracking.layer
        return layer if self.show_handles and self._usable(layer) else None

    def target_boxes(self, layer: Layer, target: Target) -> tuple[QPointF, QPolygonF, QPolygonF]:
        """Its middle, the pattern and the search area, on the screen."""
        transform = self._transform(layer, True)
        x, y = place_of(self._tracking.shown(target), layer, self._player.position)

        def place(across: float, down: float) -> QPointF:
            point = transform.map(QPointF(x + across, y + down))
            return self.to_screen(point.x(), point.y())
        return place(0, 0), *(QPolygonF([place(-size, -size), place(size, -size), place(size, size), place(-size, size)])
                              for size in (target.half, target.search))

    def target_at(self, place: QPointF) -> tuple[Target | None, str]:
        layer = self._tracked_layer()
        if not layer:
            return None, ""
        for target in reversed(layer.targets):
            middle, inner, outer = self.target_boxes(layer, target)
            if (middle - place).manhattanLength() <= 7:
                return target, "target"
            for box, part in ((inner, "target half"), (outer, "target search")):
                if any((box.at(i) - place).manhattanLength() <= 7 for i in range(4)):
                    return target, part
            if inner.containsPoint(place, Qt.OddEvenFill):
                return target, "target"
        return None, ""

    def cancel_placing(self) -> bool:
        if self.canvas.only:
            self.effects.use_dropper(0)
            return True
        if self.show_handles and (self.liquify.stop() or self.masks.cancel()):
            self._overlay.setCursor(Qt.ArrowCursor)
            return True
        if self._roto.active:
            self._stroke, self._part = [], ""
            self._roto.set_active(False)
            self._overlay.setCursor(Qt.ArrowCursor)
            return True
        placing = self._tracking.placing
        if placing:
            self._tracking.set_placing(False)
            self._overlay.setCursor(Qt.ArrowCursor)
        return placing

    def drop_target(self, place: QPointF, hold: bool = False) -> None:
        """Onto the selected clip if it is there, or else the top one."""
        layer = self._tracked_layer()
        if not layer or not self.outline(layer).containsPoint(place, Qt.OddEvenFill):
            layer = next((other for other in self._document.project.layers if other.kind == "video"
                          and self._usable(other) and self.outline(other).containsPoint(place, Qt.OddEvenFill)), None)
        if not layer:
            self._tracking.notice.emit("There is no video at this place")
            return
        own = self._own_place(layer, place)
        self._drags += 1
        number = self._tracking.add(layer, own.x(), own.y(), f"target{self._drags}") if own is not None else 0
        if number and hold:  # keep the button down to find the exact place
            self._hold(number, "target", place, new=True)

    def _own_place(self, layer: Layer, place: QPointF) -> QPointF | None:
        back, possible = self._transform(layer, True).inverted()
        if not possible:
            return None
        own = back.map(self.to_project(place))
        return QPointF(min(max(own.x(), -layer.width / 2), layer.width / 2),
                       min(max(own.y(), -layer.height / 2), layer.height / 2))

    def _hold(self, target_id: int, part: str, place: QPointF, new: bool = False) -> None:
        self._player.pause()
        self._drags += not new  # dropping and moving it is one step for undo
        self._part, self._grab, self._target = part, place, target_id
        self._base = self._document.layer
        middle = self.target_boxes(self._base, self._base.target(target_id))[0]
        self._away = middle - place
        self._lens = self.canvas.grabFramebuffer() if part == "target" else None
        self._overlay.update()

    def _move_target(self, place: QPointF) -> None:
        layer = self._document.layer
        target = layer.target(self._target) if layer else None
        if not target or (place - self._grab).manhattanLength() < 2 and layer == self._base:
            return
        merge = f"target{self._drags}"
        own = self._own_place(layer, place + self._away if self._part == "target" else place)
        if own is None:
            return
        if self._part == "target":
            self._tracking.move(layer, target, own.x(), own.y(), merge)
            return
        x, y = place_of(target, layer, self._player.position)
        size = round(max(abs(own.x() - x), abs(own.y() - y)), 1)
        half, search = target.half, target.search
        if self._part == "target half":
            half = min(max(size, 5.0), layer.width / 4)
            search = max(search, half * 1.3)
        else:
            search = min(max(size, half * 1.3), layer.width / 2)
        self._tracking.change("Resize target", layer, dataclasses.replace(target, half=half, search=search), merge)

    def _paint_targets(self, painter: QPainter) -> None:
        layer = self._tracked_layer()
        if not layer or not layer.targets:
            return
        color = theme["keyframe"]
        for target in layer.targets:
            middle, inner, outer = self.target_boxes(layer, target)
            picked = target.id == self._tracking.selected
            shown = self._tracking.shown(target)
            if not layer.steady.mode:  # the way it goes, around this moment
                now = layer.footage_at(self._player.position)
                trail = shown.track.part(now - TRAIL_S, now + TRAIL_S)
                transform = self._transform(layer, True)
                if trail and len(trail.times) > 1:
                    points = [transform.map(QPointF(x, y)) for x, y in zip(trail.x, trail.y)]
                    painter.setPen(QPen(color, 1))
                    painter.drawPolyline(QPolygonF([self.to_screen(point.x(), point.y()) for point in points]))
            # Dark below light, to be seen on anything
            for pen, dashed in ((QPen(Qt.black, 3.4), QPen(Qt.black, 2.6)),
                                (QPen(color, 2 if picked else 1.4), QPen(color, 1, Qt.DashLine))):
                painter.setBrush(Qt.NoBrush)
                painter.setPen(dashed)
                painter.drawPolygon(outer)
                painter.setPen(pen)
                painter.drawPolygon(inner)
                for across, down in ((5, 0), (0, 5)):
                    painter.drawLine(middle - QPointF(across, down), middle + QPointF(across, down))
            painter.setPen(Qt.NoPen)
            painter.setBrush(color)
            for box in (inner, outer):
                for i in range(4):
                    painter.drawRect(QRectF(box.at(i).x() - 2.5, box.at(i).y() - 2.5, 5, 5))
            name = QRectF(outer.boundingRect().left(), outer.boundingRect().top() - 18, 22, 16)
            painter.drawRoundedRect(name, 3, 3)
            painter.setPen(Qt.black)
            painter.drawText(name, Qt.AlignCenter, str(target.id))
        target = layer.target(self._target)
        if self._lens and target:
            self._paint_lens(painter, self.target_boxes(layer, target)[0])

    def _paint_lens(self, painter: QPainter, middle: QPointF) -> None:
        ratio = self._lens.width() / max(self.canvas.width(), 1)
        place = middle + QPointF(LENS * 1.5, -LENS * 1.5)
        if place.x() + LENS > self.width():
            place.setX(middle.x() - LENS * 1.5)
        if place.y() - LENS < 0:
            place.setY(middle.y() + LENS * 1.5)
        circle = QPainterPath()
        circle.addEllipse(place, LENS, LENS)
        size = LENS / LENS_ZOOM * ratio
        painter.save()
        painter.setClipPath(circle)
        painter.fillPath(circle, Qt.black)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, False)
        painter.drawImage(QRectF(place.x() - LENS, place.y() - LENS, LENS * 2, LENS * 2), self._lens,
                          QRectF(middle.x() * ratio - size, middle.y() * ratio - size, size * 2, size * 2))
        painter.restore()
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(theme["keyframe"], 2))
        painter.drawEllipse(place, LENS, LENS)
        painter.setPen(QPen(theme["keyframe"], 1))
        painter.drawLine(place - QPointF(LENS, 0), place + QPointF(LENS, 0))
        painter.drawLine(place - QPointF(0, LENS), place + QPointF(0, LENS))

    # --- the Roto Brush ---

    def _brush_radius(self) -> float:
        """On the screen."""
        return max(1.0, self._roto.size / 2 * self.canvas.picture_rect().width() / self._document.project.width)

    def _begin_stroke(self, place: QPointF, modifiers):
        self._player.pause()
        self._grab, self._base = place, self._document.layer
        if modifiers & Qt.ControlModifier:
            self._part, self._old_size = "brush size", self._roto.size
            return
        if not self._usable(self._base):  # another clip is selected than the one that is seen
            seen = self.layer_at(place)
            if not seen or seen.kind not in ("video", "image"):
                self._roto.notice.emit("There is no video or picture at this place")
                return
            self._document.select([seen.id])
            if not self._roto.active:
                self._roto.notice.emit("The cut-out of this clip is frozen. Unfreeze it to change it")
                return
            self._base = self._document.layer
        self._part, self._stroke = "brush", [place]
        self._adding = not modifiers & Qt.AltModifier
        self._overlay.update()

    def _end_stroke(self):
        places, self._stroke = self._stroke, []
        layer = self._document.layer
        if not layer or not self._base or layer.id != self._base.id:
            return
        transform = self._transform(layer, True)
        back, possible = transform.inverted()
        if possible:
            own = [back.map(self.to_project(place)) for place in places]
            form = pose_of(self._document.project, layer, self._player.position).picture
            scale = math.sqrt(abs(np.linalg.det(form[:2, :2]))) or 1.0
            self._roto.paint(Stroke(self._adding, tuple((point.x() / layer.width + 0.5, point.y() / layer.height + 0.5)
                                                        for point in own), self._roto.size / 2 / scale / layer.width))

    def _paint_brush(self, painter: QPainter) -> None:
        radius = self._brush_radius()
        painter.setBrush(Qt.NoBrush)
        if self._stroke:
            color = QColor(60, 210, 90, 120) if self._adding else QColor(235, 50, 50, 130)
            path = QPainterPath(self._stroke[0])
            for place in [*self._stroke[1:], self._stroke[-1] + QPointF(0.01, 0)]:
                path.lineTo(place)
            painter.setPen(QPen(color, radius * 2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            painter.drawPath(path)
        if self._mouse:
            for pen in (QPen(Qt.black, 2.6), QPen(Qt.white, 1.2)):
                painter.setPen(pen)
                painter.drawEllipse(self._mouse if self._part != "brush size" else self._grab, radius, radius)

    # --- mouse, passed on by the overlay ---

    def press(self, event):
        if event.button() == Qt.RightButton and self.show_handles and not (self.liquify.active or self._roto.active or self._part):
            menu = self.masks.menu(event.position(), self)
            if menu:
                menu.exec(event.globalPosition().toPoint())
                menu.deleteLater()
            return
        if event.button() != Qt.LeftButton or not self.show_handles:
            return
        place = event.position()
        if self.canvas.only:
            self._take_color(place)
            return
        if self._tracking.placing:
            self.drop_target(place, True)
            return
        if self._roto.active:
            self._begin_stroke(place, event.modifiers())
            return
        if self.liquify.active:
            self._part = "liquify"
            self.liquify.press(place, event.modifiers())
            return
        center = None if self.masks.pen else self._effect_at(place)
        if not center and self.masks.press(place, event.modifiers()):
            self._part = "mask"
            return
        if center:
            self._drags += 1
            self._part, self._grab, self._target, self._away = "effect", place, center[0], center[1] - place
            return
        target, part = self.target_at(place)
        if target and not self._tracking.job:
            self._tracking.select(target.id)
            self._hold(target.id, part, place)
            return
        if self.space.flown():
            self._part = ("fly pan" if event.modifiers() & Qt.ShiftModifier else "fly dolly" if event.modifiers() & Qt.ControlModifier
                          else "fly orbit")
            self._grab, self._base = place, self._document.layer
            self._player.pause()
            self._drags += 1
            return
        part = self.part_at(place)
        if part in ("", "move"):
            # A click takes what is on top. Alt keeps hold of a layer that is covered.
            found = self.layer_at(place)
            if not (event.modifiers() & Qt.AltModifier and part):
                if not found:
                    self._document.select(())
                    return
                if event.modifiers() & Qt.ControlModifier:
                    ids = self._document.selection
                    self._document.select([i for i in ids if i != found.id] if found.id in ids else [*ids, found.id])
                    return
                if found.id not in self._document.selection:
                    self._document.select([found.id])
            part = "move"
        self._part, self._grab, self._base = part, place, self._document.layer
        self._bases = self._document.selected
        if part.startswith("axis"):
            self._arrow = self.space.arrows(self._base)[part[-1]]
        self._drags += 1

    def move(self, event):
        self.mouse_moved.emit()
        place = event.position()
        self._mouse = place
        if self.canvas.only:
            if self._lens is None:
                self._lens = self.canvas.grabFramebuffer()
            self._overlay.update()
            return
        if self._part == "brush":
            if (place - self._stroke[-1]).manhattanLength() >= 2:
                self._stroke.append(place)
            self._overlay.update()
            return
        if self._part == "brush size":
            across = self.to_project(place).x() - self.to_project(self._grab).x()
            self._roto.set(size=round(min(max(self._old_size + across, 2.0), 2000.0)))
            return
        if self._roto.active and not self._part:
            self._overlay.setCursor(Qt.CrossCursor)
            self._overlay.update()
            return
        if self._part == "liquify" or self.liquify.active and not self._part:
            self.liquify.move(place)
            self._overlay.setCursor(Qt.BlankCursor if self.liquify.active else Qt.ArrowCursor)
            self._overlay.update()
            return
        if self._part == "mask" or self.masks.pen and not self._part:
            self.masks.move(place, event.modifiers())
            if self.masks.pen:
                self._overlay.setCursor(Qt.CrossCursor)
            self._overlay.update()
            return
        if self._part.startswith("target"):
            self._move_target(place)
            return
        if self._part == "effect":
            self._move_effect(place)
            return
        if not self._part:
            if self._tracking.placing:
                self._overlay.setCursor(Qt.CrossCursor)
                return
            if self._effect_at(place):
                self._overlay.setCursor(Qt.SizeAllCursor)
                return
            cursor = self.masks.cursor(place)
            if cursor is not None:
                self._overlay.setCursor(cursor)
                return
            if self.target_at(place)[0] and not self._tracking.job:
                self._overlay.setCursor(Qt.SizeFDiagCursor if self.target_at(place)[1] != "target" else Qt.SizeAllCursor)
                return
            flying = self.show_handles and self.space.flown()
            part = "" if flying else self.part_at(place)
            over = self.layer_at(place) if self.show_handles else None
            self._overlay.setCursor(
                Qt.OpenHandCursor if flying else Qt.PointingHandCursor if part.startswith("axis")
                else Qt.SizeAllCursor if part in ("move", "aim") else Qt.CrossCursor if part == "turn"
                else Qt.SizeHorCursor if part in ("l", "r") else Qt.SizeVerCursor if part in ("t", "b")
                else Qt.SizeFDiagCursor if part in ("tl", "br") else Qt.SizeBDiagCursor if part else Qt.ArrowCursor)
            if (over.id if over else 0) != self._hover:
                self._hover = over.id if over else 0
                self._overlay.update()
            return
        if (place - self._grab).manhattanLength() < 3 and self._document.layer == self._base:
            return  # just a click
        base, merge = self._base, f"preview{self._drags}"
        if self._part.startswith(("fly", "axis", "aim")):
            self._move_in_space(base, place, merge)
            return
        name = {"move": "x", "turn": "rotation"}.get(self._part, "scale_x")
        if all(name in layer.linked_names for layer in (self._bases if self._part == "move" else [base])):
            self._tracking.notice.emit("This comes from the clip it is linked to. Choose \"Moves along\" in the Inspector to move it")
            return
        if self._part == "move":
            moved = self.to_project(place) - self.to_project(self._grab)
            if event.modifiers() & Qt.ShiftModifier:
                moved = QPointF(moved.x(), 0) if abs(moved.x()) > abs(moved.y()) else QPointF(0, moved.y())
            moved = self._stick(base, moved, bool(event.modifiers() & Qt.ControlModifier))
            change = {}
            for layer in self._bases:
                if layer.in_space:
                    change[layer.id] = layer if self.space.is_eye(layer) else self._put(layer, **self.space.moved(layer, moved))
                    continue
                across, down = self._own(layer, moved)
                now = layer.at(self._player.position)
                change[layer.id] = self._put(layer, x=round(now.x + across, 1), y=round(now.y + down, 1))
            self._document.change_layers("Move", lambda layer: change[layer.id], merge)
            return
        now = shown(self._document.project, base, self._player.position)
        middle = self._middle(base)
        here, there = self.to_project(place) - middle, self.to_project(self._grab) - middle
        if self._part == "turn":
            if base.in_space:
                angle = self.space.turned(base, self.to_project(self._grab), self.to_project(place))
            else:
                angle = math.degrees(math.atan2(here.y(), here.x()) - math.atan2(there.y(), there.x()))
            if not base.in_space and np.linalg.det(way_of(self._document.project, base, self._player.position)) < 0:
                angle = -angle  # on something mirrored
            angle += now.rotation
            if event.modifiers() & Qt.ShiftModifier:
                angle = round(angle / 15) * 15
            elif abs(angle - round(angle / 90) * 90) < 2:
                angle = round(angle / 90) * 90
            angle = (angle + 180) % 360 - 180
            self._document.change_layers("Rotate", lambda layer: self._put(layer, rotation=round(angle, 1)), merge, [base])
            return
        # In the layer's own directions, so that it works for turned layers too.
        frame = pose_of(self._document.project, base, self._player.position).frame[:2, :2]
        if abs(np.linalg.det(frame)) < 1e-12 and not base.in_space:
            return
        if not base.in_space:
            back = np.diag(np.hypot(*frame)) @ np.linalg.inv(frame)
            here, there = (QPointF(*(back @ (point.x(), point.y()))) for point in (here, there))
        if base.in_space:
            grow_x, grow_y = self.space.grown(base, self.to_project(self._grab), self.to_project(place),
                                              self._part not in ("t", "b"), self._part not in ("l", "r"))
            if base.even and self._part in SIDES and base.kind != "model":
                grow_x = grow_y = grow_x * grow_y
        elif self._part in CORNERS:
            size = there.x() ** 2 + there.y() ** 2
            grow = (here.x() * there.x() + here.y() * there.y()) / size if size > 1e-6 else 1.0
            grow_x = grow_y = grow
        else:
            grow_x = here.x() / there.x() if self._part in ("l", "r") and abs(there.x()) > 1e-6 else 1.0
            grow_y = here.y() / there.y() if self._part in ("t", "b") and abs(there.y()) > 1e-6 else 1.0
            if base.even:
                grow_x = grow_y = grow_x * grow_y  # one of them is 1

        def scaled(value: float, grow: float) -> float:
            result = value * grow
            return round(result, 2) if abs(result) >= TINY_SCALE else math.copysign(TINY_SCALE, value)

        self._document.change_layers("Scale", lambda layer: self._put(
            layer, scale_x=scaled(now.scale_x, grow_x), scale_y=scaled(now.scale_y, grow_y)), merge, [base])

    def _move_in_space(self, base: Layer, place: QPointF, merge: str) -> None:
        """Arrows, aims and flying with the camera."""
        kind, _, how = self._part.partition(" ")
        if kind == "fly":
            away = place - self._grab
            values, title = self.space.fly(base, how, away.x(), away.y()), "Move camera"
        elif kind == "aim":
            values, title = self.space.moved_aim(base, self.to_project(place) - self.to_project(self._grab)), "Move aim"
        else:
            _, way, strength = self._arrow
            along = QPointF.dotProduct(self.to_project(place) - self.to_project(self._grab), way) / strength
            if how in base.linked_names:
                self._tracking.notice.emit("This comes from the clip it is linked to. Choose \"Moves along\" in the Inspector to move it")
                return
            values, title = {how: round(getattr(base.at(self._player.position), how) + along, 1)}, "Move"
        self._document.change_layers(title, lambda layer: self._put(base, **values), merge, [base])

    def wheel(self, steps: float) -> bool:
        """Gets the selected camera closer, or further away."""
        layer = self.space.flown() if self.show_handles and not self._part else None
        if not layer or not steps:
            return False
        self._player.pause()
        values = self.space.fly(layer, "dolly", 0.0, -steps * 22)
        self._document.change_layers("Move camera", lambda one: self._put(one, **values), "camera wheel", [layer])
        self._wheel_timer.start()
        return True

    def _put(self, layer: Layer, **values) -> Layer:
        """Where a number has keyframes, dragging sets one."""
        values = {name: value for name, value in values.items() if name not in layer.linked_names}
        return layer.put(self._player.position, self._document.project.frame, **values)

    def _stick(self, layer: Layer, moved: QPointF, off: bool) -> QPointF:
        """Pulls the layer's middle and edges to those of the picture."""
        self._guides = []
        if off or not layer.drawn or layer.in_space and self.outline(layer).isEmpty():
            return moved
        project = self._document.project
        if layer.in_space:
            seen = self.outline(layer).boundingRect()
            box = QRectF(self.to_project(seen.topLeft()), self.to_project(seen.bottomRight()))
        else:
            box = self._transform(layer).mapRect(QRectF(-layer.width / 2, -layer.height / 2, layer.width, layer.height))
        reach = STICK * project.width / max(self.canvas.picture_rect().width(), 1)
        result = []
        for axis, shift, low, high, whole in (
                ("x", moved.x(), box.left(), box.right(), project.width),
                ("y", moved.y(), box.top(), box.bottom(), project.height)):
            choices = [(target - place - shift, target) for place, target in (
                ((low + high) / 2, whole / 2), (low, 0), (high, whole)) if abs(target - place - shift) <= reach]
            if choices:
                pull, target = min(choices, key=lambda choice: abs(choice[0]))
                shift += pull
                self._guides.append((axis, target))
            result.append(shift)
        return QPointF(*result)

    def release(self, event):
        if event.button() == Qt.LeftButton and self._part:
            if self._part == "brush":
                self._end_stroke()
            if self._part == "liquify":
                self.liquify.release()
            if self._part == "mask":
                self.masks.release()
            if self._part.startswith("fly") and (event.position() - self._grab).manhattanLength() < 3:
                found = self.layer_at(event.position())  # just a click: on something else
                if found:
                    self._document.select([found.id])
            self._part, self._guides = "", []
            self._lens, self._target = None, 0
            self._document.end_merge()
            self._overlay.update()

    def leave(self):
        self._mouse = None
        self._hover = 0
        self._overlay.update()

    def _draw_links(self, painter: QPainter):
        """Lines from the selected layers to their leaders and to those they lead."""
        project, lines = self._document.project, set()
        for layer in self._document.selected:
            leader = leader_of(project, layer)
            lines |= {(layer.id, leader.id)} if leader else set()
            lines |= {(other.id, layer.id) for other in led_by(project, layer)}
        for one, two in lines:
            layers = project.layer(one), project.layer(two)
            if not all(layer.active(self._player.position) for layer in layers):
                continue
            places = [self.space.spot(self.space.pivot(layer)) if layer.in_space else self._middle(layer) for layer in layers]
            if None in places or any(map(self.space.is_eye, layers)):
                continue
            a, b = (self.to_screen(point.x(), point.y()) for point in places)
            painter.setPen(QPen(theme["keyframe"], 1.4, Qt.DashLine))
            painter.drawLine(a, b)
            painter.setPen(Qt.NoPen)
            painter.setBrush(theme["keyframe"])
            painter.drawEllipse(a, 3, 3)
            painter.drawRect(QRectF(b.x() - 4, b.y() - 4, 8, 8))
            painter.setBrush(Qt.NoBrush)

    def paint(self, painter: QPainter):
        if not self.show_handles:
            return
        painter.setRenderHint(QPainter.Antialiasing)
        self._draw_links(painter)
        accent = theme["accent"]
        for axis, place in self._guides:
            painter.setPen(QPen(theme["keyframe"], 1, Qt.DashLine))
            rect, at = self.canvas.picture_rect(), self.to_screen(place, place)
            if axis == "x":
                painter.drawLine(QPointF(at.x(), rect.top()), QPointF(at.x(), rect.bottom()))
            else:
                painter.drawLine(QPointF(rect.left(), at.y()), QPointF(rect.right(), at.y()))
        painter.setBrush(Qt.NoBrush)
        selected = [layer for layer in self._document.selected if self._usable(layer)]
        if self._hover and not self._part and self._hover not in self._document.selection:
            layer = self._document.project.layer(self._hover)
            if self._usable(layer):
                painter.setPen(QPen(accent, 1, Qt.DotLine))
                painter.drawPolygon(self.outline(layer))
        self.space.paint_icons(painter, self._player.paused)
        for layer in selected:
            painter.setPen(QPen(accent, 1.4))
            if layer.kind == "model":
                self.space.paint_box(painter, layer)
            elif layer.kind not in ("camera", "light"):
                painter.drawPolygon(self.outline(layer))
        layer = self._document.layer
        if not self._usable(layer):
            return
        if self.canvas.only:
            self._paint_dropper(painter)
            return
        if self._roto.active:
            self._paint_brush(painter)
            return
        if self.liquify.active:
            self.liquify.paint(painter, self._mouse)
            return
        if not self.masks.pen:
            self._paint_handles(painter, layer, accent)
        self.masks.paint(painter, self._mouse)
        if self.masks.pen:
            return
        self._paint_targets(painter)
        self._paint_effects(painter)

    def _paint_handles(self, painter: QPainter, layer: Layer, accent) -> None:
        if layer.in_space and (layer.kind in ("camera", "light") or self.outline(layer).isEmpty()):
            self.space.paint_arrows(painter, layer)
            return
        painter.setPen(QPen(accent, 1.2))
        painter.setBrush(Qt.white)
        if not self._mask_chosen:
            painter.drawLine(self.point_on(layer, 0, -1), self.turn_handle(layer))
            painter.drawEllipse(self.turn_handle(layer), 4.5, 4.5)
        for x, y in (*CORNERS.values(), *SIDES.values()):
            place = self.point_on(layer, x, y)
            painter.drawRect(QRectF(place.x() - 3.5, place.y() - 3.5, 7, 7))
        if layer.in_space:
            painter.setBrush(Qt.NoBrush)
            self.space.paint_arrows(painter, layer)


class _Overlay(QWidget):
    """A see-through sheet on top of the picture that has the mouse."""

    def __init__(self, area: VideoArea):
        super().__init__(area)
        self._area = area
        self.setFocusPolicy(Qt.ClickFocus)
        self.setAttribute(Qt.WA_NoSystemBackground)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAcceptDrops(True)

    def dragEnterEvent(self, event):
        # Files are for the window, which takes over when this ignores them.
        if event.mimeData().hasFormat(TARGET_MIME):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event):
        event.acceptProposedAction()
        self._area.drop_target(event.position())

    def event(self, event):
        if event.type() == QEvent.ShortcutOverride and event.key() == Qt.Key_Escape and self._area.cancel_placing():
            event.accept()
            return True
        return super().event(event)

    def mousePressEvent(self, event):
        self._area.press(event)

    def mouseMoveEvent(self, event):
        self._area.move(event)

    def mouseReleaseEvent(self, event):
        self._area.release(event)

    def wheelEvent(self, event):
        if self._area.wheel(event.angleDelta().y() / 120):
            event.accept()
        else:
            super().wheelEvent(event)

    def keyPressEvent(self, event):
        if not self._area.key(event):
            super().keyPressEvent(event)

    def mouseDoubleClickEvent(self, event):
        if self._area.double_click(event):
            return
        if event.button() == Qt.LeftButton:
            self._area.double_clicked.emit()

    def leaveEvent(self, event):
        self._area.leave()

    def paintEvent(self, event):
        self._area.paint(QPainter(self))
