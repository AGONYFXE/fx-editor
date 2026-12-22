"""The layers on the timeline: one row each, the top row in front.

Drag a clip to move it, its edges to trim it. The parts that are cut off stay
visible as a shadow on both sides; dragging that shadow slides other footage
into the clip. U shows the keyframes of a clip in rows below it, see
key_rows.py."""
import math
import os
from bisect import bisect_right
from typing import NamedTuple

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QCursor, QPainter, QPainterPath, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QMenu, QScrollBar, QSizePolicy

from app.engine.sound import PEAKS, Sounds
from app.project.channels import SPEED, channels, keys_of
from app.project.document import Document
from app.project.links import chain_of, leader_of, led_by, may_link
from app.project.model import BLENDS, Layer, Project
from app.roto.model import BY_HAND, Masks
from app.timeline.view import MARGIN, TimeView
from app.ui.adding import ADD_MIME
from app.ui.icons import draw_icon
from app.ui.key_rows import KeyRows, Spot, animated
from app.ui.theme import mix, theme
from app.ui.timeline_widget import TimelineWidget

ROW = 34
HEADER = 250  # width of the names
FLOW_BOX = 24  # width of the Optical Flow toggle, left of the link icon
SPACE_BOX = 24  # the same for 3D, left of that
EDGE = 8  # grab room at both ends of a clip
STICK = 8
MASKS = QColor("#51cf66")  # where the Roto Brush has been
TWIRL = "Show or hide the keyframes of this clip"
LINES = 14  # room for the lines between linked layers
LINKS = tuple(map(QColor, ("#ffb84d", "#4dd0e1", "#f06292", "#aed581")))  # one for each leader in turn
COLORS = {"video": "trim", "audio": "audio", "image": "image", "text": "words", "adjust": "adjust", "comp": "comp",
          "solid": "solid", "model": "model", "camera": "camera", "light": "light"}


class Hit(NamedTuple):
    layer: Layer | None
    part: str  # eye, sound, link, flow, space, twirl, name, start, end, body, spare, keys or ""
    spot: Spot | None = None  # in the rows of keyframes


SPACE_TIP = "3D layer: puts it into 3D space, where cameras and lights work on it"


def may_be_flat(layer: Layer) -> bool:
    """Those that have a choice between 2D and 3D."""
    return layer.has_picture and layer.kind not in ("model", "camera", "light")


class LayerTimeline(TimelineWidget):
    drag_started = Signal()
    drag_finished = Signal()
    scrub_started = Signal()
    scrub_moved = Signal(float)
    scrub_finished = Signal()
    edit_requested = Signal()  # a text was double-clicked
    link_requested = Signal(int, int)  # a layer and its new leader
    files_dropped = Signal(list, float, int)  # paths, moment and row
    thing_dropped = Signal(str, float, int)  # from the Add tab
    space_toggled = Signal(object)  # a layer
    menu_wanted = Signal(object, object)  # QMenu, to add to; position

    def __init__(self, document: Document, sounds: Sounds, view: TimeView, parent=None):
        super().__init__(view, parent)
        self._document = document
        self._sounds = sounds
        self._position = 0.0
        self.keys = KeyRows(self, document, HEADER)
        self._known: tuple[Project | None, list[int]] = (None, [])  # see _tops
        self.masks_of = lambda layer: layer.roto.masks if layer.roto else Masks()
        self.snapping = True
        self.pictures: dict[str, QPixmap] = {}  # by path
        self._top = 0
        self._part = ""
        self._grab = self._mouse = QPointF()
        self._base: Project | None = None
        self._layer_id = 0
        self._drags = 0
        self._moved = False
        self._guide: float | None = None
        self._hover = Hit(None, "")
        self._drop: float | None = None
        self._drop_row = 0
        self._bar = QScrollBar(Qt.Vertical, self)
        self._bar.valueChanged.connect(self._on_scroll)
        self.setMinimumHeight(ROW * 2)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.ClickFocus)
        self.setAcceptDrops(True)
        document.changed.connect(self._refresh)
        document.selection_changed.connect(self._on_selection)
        theme.changed.connect(self.update)
        sounds.changed.connect(self.update)

    # --- state ---

    @property
    def dragging(self) -> bool:
        return bool(self._part)

    def set_position(self, seconds: float):
        self._position = seconds
        self.update()

    def _refresh(self):
        self._place_bar()
        self.update()

    def arrange(self):
        """Rows of keyframes were opened or closed."""
        self._known = None, []
        self._refresh()

    def _on_selection(self):
        if not self._part and self._document.selection:
            self.reveal(self._document.selection[-1])
        self.update()

    def _on_scroll(self, value: int):
        self._top = value
        self.update()

    def _place_bar(self):
        more = max(0, self._tops()[-1] + 8 - self.height())
        self._bar.setVisible(more > 0)
        self._bar.setRange(0, more)
        self._bar.setPageStep(self.height())
        self._bar.setSingleStep(ROW // 2)
        self._bar.setGeometry(self.width() - 9, 0, 9, self.height())

    def resizeEvent(self, event):
        self._place_bar()

    def reveal(self, layer_id: int):
        index = next((i for i, layer in enumerate(self._document.project.layers) if layer.id == layer_id), None)
        if index is not None:
            top = self._tops()[index]
            if top < self._top:
                self._bar.setValue(top)
            elif top + ROW > self._top + self.height():
                self._bar.setValue(top + ROW - self.height())

    # --- places ---

    def _tops(self) -> list[int]:
        """Where each layer begins, and where the last one ends. Open ones are higher."""
        project = self._document.project
        if self._known[0] is not project:
            tops = [0]
            for layer in project.layers:
                tops.append(tops[-1] + ROW + self.keys.height(layer))
            self._known = project, tops
        return self._known[1]

    def row_top(self, index: int) -> float:
        return self._tops()[index] - self._top

    def index_at(self, y: float) -> int:
        """Of the layer at a height in the widget; -1 above all, or one too many below them."""
        return bisect_right(self._tops(), y + self._top) - 1

    def keys_top(self, layer: Layer) -> float:
        """Where its rows of keyframes begin."""
        return self.row_top(next(i for i, other in enumerate(self._document.project.layers) if other.id == layer.id)) + ROW

    def clip_rect(self, layer: Layer) -> QRectF:
        index = next(i for i, other in enumerate(self._document.project.layers) if other.id == layer.id)
        left, right = self.x_at(layer.start), self.x_at(layer.end)
        return QRectF(left, self.row_top(index) + 3, max(right - left, 2.0), ROW - 6)

    def spare_rect(self, layer: Layer) -> QRectF | None:
        """Where the whole file would be, with the parts that are cut off."""
        if layer.endless or layer.remap:
            return None
        begin, end = layer.extent
        rect = self.clip_rect(layer)
        return QRectF(self.x_at(begin), rect.top() + 4, self.x_at(end) - self.x_at(begin), rect.height() - 8)

    def hit(self, place: QPointF) -> Hit:
        index = self.index_at(place.y())
        layers = self._document.project.layers
        if place.y() < 0 or not 0 <= index < len(layers):
            return Hit(None, "")
        layer, x = layers[index], place.x()
        below = place.y() - self.row_top(index) - ROW
        if below >= 0:
            spot = self.keys.hit(layer, below, x)
            return Hit(layer, "keys", spot) if spot else Hit(None, "")
        if x < HEADER:
            part = ("eye" if x < 26 and layer.has_picture else "sound" if 26 <= x < 50 and layer.has_sound
                    else "link" if x >= HEADER - LINES - 20 and layer.has_picture
                    else "twirl" if 68 <= x < 84 and animated(layer)
                    else "flow" if HEADER - LINES - 22 - FLOW_BOX <= x < HEADER - LINES - 20 and layer.kind == "video"
                    else "space" if HEADER - LINES - 22 - FLOW_BOX - SPACE_BOX <= x < HEADER - LINES - 22 - FLOW_BOX and may_be_flat(layer)
                    else "name")
            return Hit(layer, part)
        rect = self.clip_rect(layer)
        inside = min(EDGE, rect.width() / 3)
        if rect.left() - EDGE <= x <= rect.left() + inside:
            return Hit(layer, "start")
        if rect.right() - inside <= x <= rect.right() + EDGE:
            return Hit(layer, "end")
        if rect.left() < x < rect.right():
            return Hit(layer, "body")
        spare = self.spare_rect(layer)
        if layer.id in self._document.selection and spare and spare.left() <= x <= spare.right():
            return Hit(layer, "spare")
        return Hit(layer, "")

    # --- snapping ---

    def _targets(self, without: set[int]) -> list[float]:
        result = [0.0, self._position]
        for layer in self._base.layers:
            if layer.id not in without:
                result += [layer.start, layer.end]
        return result

    def _pull(self, places: list[float], without: set[int], off: bool) -> float:
        """How far to shift so that one of the places meets an edge or the playhead."""
        self._guide = None
        if off or not self.snapping:
            return 0.0
        reach = STICK / max(self.view.scale(self.width()), 1e-9)
        best = min(((target - place, target) for place in places for target in self._targets(without)),
                   key=lambda pair: abs(pair[0]))
        if abs(best[0]) > reach:
            return 0.0
        self._guide = best[1]
        return best[0]

    def pull(self, seconds: float, off: bool) -> float | None:
        """For a keyframe: the playhead or the edge of a clip close to a moment."""
        self._base = self._document.project
        moved = self._pull([seconds], set(), off)
        self._base = None
        return seconds + moved if self._guide is not None else None

    # --- mouse ---

    def mousePressEvent(self, event):
        if self.pan_press(event):
            return
        document = self._document
        layer, part, spot = hit = self.hit(event.position())
        self.keys.picked = False
        if event.button() == Qt.RightButton:
            if layer and layer.id not in document.selection:
                document.select([layer.id])
            return
        if part == "keys":
            self.keys.press(spot, event.position(), event)
            if self.keys.mode:
                self._part, self._grab, self._moved = "keys", event.position(), False
                self.drag_started.emit()
            self.update()
            return
        if event.button() != Qt.LeftButton:
            return
        if part == "eye":
            document.change_layers("Show or hide", lambda old: old.change(visible=not old.visible), layers=[layer])
            return
        if part == "sound":
            document.change_layers("Sound on or off", lambda old: old.change(audible=not old.audible), layers=[layer])
            return
        if part == "flow":
            self.toggle_flow(layer)
            return
        if part == "space":
            self.space_toggled.emit(layer)
            return
        if part == "twirl":
            self.keys.toggle([layer])
            return
        self._grab, self._moved = event.position(), False
        self._drags += 1
        if not part:
            if event.position().x() >= HEADER:
                self._part = "scrub"
                document.select(())
                self.scrub_started.emit()
                self.scrub_moved.emit(self._time(event.position().x()))
            else:
                document.select(())
            return
        ids = document.selection
        if event.modifiers() & Qt.ControlModifier:
            document.select([i for i in ids if i != layer.id] if layer.id in ids else [*ids, layer.id])
            return
        if event.modifiers() & Qt.ShiftModifier and ids:
            order = [other.id for other in document.project.layers]
            a, b = sorted((order.index(ids[-1]), order.index(layer.id)))
            document.select([*(i for i in order[a:b + 1] if i != layer.id), layer.id])
            return
        if layer.id not in ids:
            document.select([layer.id])
        elif ids[-1] != layer.id:  # the panels show the one that was clicked
            document.select([*(i for i in ids if i != layer.id), layer.id])
        if part == "body" and event.modifiers() & Qt.AltModifier:
            part = "spare"
        self._part, self._layer_id, self._base = part, layer.id, document.project
        self._hover = hit
        self._mouse = event.position()
        self.drag_started.emit()

    def toggle_flow(self, layer: Layer | None = None):
        """Optical Flow of one clip. If it is selected, the other selected videos follow."""
        document = self._document
        videos = [one for one in document.selected if one.kind == "video"]
        if layer and layer.id not in document.selection:
            videos = [layer]
        if videos:
            on = not (layer or videos[-1]).flow
            document.change_layers("Optical Flow", lambda old: old.change(flow=on), layers=videos)

    def _time(self, x: float) -> float:
        return max(0.0, self._document.project.snap(self.view.time_at(x, self.width())))

    def mouseMoveEvent(self, event):
        if self.pan_move(event):
            return
        place = event.position()
        if not self._part:
            hit = self.hit(place)
            if hit != self._hover:
                self._hover = hit
                self.update()
            if hit.spot:
                self.setToolTip(self.keys.tip(hit.spot))
                self.setCursor(Qt.PointingHandCursor if hit.spot.name else Qt.SizeHorCursor if hit.spot.index >= 0 else Qt.ArrowCursor)
                return
            self.setToolTip(TWIRL if hit.part == "twirl" else self._link_tip(hit.layer) if hit.part == "link" else self._flow_tip(hit.layer) if hit.part == "flow"
                            else SPACE_TIP if hit.part == "space" else "")
            self.setCursor({"start": Qt.SizeHorCursor, "end": Qt.SizeHorCursor, "spare": Qt.OpenHandCursor,
                            "eye": Qt.PointingHandCursor, "flow": Qt.PointingHandCursor, "space": Qt.PointingHandCursor, "link": Qt.CrossCursor, "sound": Qt.PointingHandCursor,
                            "twirl": Qt.PointingHandCursor}.get(hit.part, Qt.ArrowCursor))
            return
        if self._part == "scrub":
            self.scrub_moved.emit(self._time(place.x()))
            return
        if not self._moved and (place - self._grab).manhattanLength() < 4:
            return  # just a click
        self._moved = True
        if self._part == "keys":
            self.keys.move(place, event.modifiers())
            return
        if self._part == "link":
            self._mouse = place
            self.update()
            return
        document, base, part = self._document, self._base, self._part
        layer = base.layer(self._layer_id)
        merge = f"timeline{self._drags}"
        off = bool(event.modifiers() & Qt.ControlModifier)
        moved = self.view.time_at(place.x(), self.width()) - self.view.time_at(self._grab.x(), self.width())
        if part in ("body", "name"):
            ids = set(document.selection)
            layers = [base.layer(i) for i in ids]
            if part == "name":
                moved = 0.0
            else:
                moved += self._pull([layer.start + moved, layer.end + moved], ids, off)
            moved = max(base.snap(layer.start + moved) - layer.start, -min(one.start for one in layers))
            project = base
            for one in layers:
                project = project.with_layer(one.change(start=one.start + moved))
            row = self.index_at(place.y())
            index = next(i for i, other in enumerate(base.layers) if other.id == layer.id)
            if len(ids) == 1 and row != index and abs(place.y() - self._grab.y()) > ROW * 0.6:
                others = [one for one in project.layers if one.id != layer.id]
                others.insert(min(max(row, 0), len(others)), project.layer(layer.id))
                project = project.change(layers=tuple(others))
            document.edit("Move", project, merge=merge)
        elif part in ("start", "end"):
            edge = layer.start if part == "start" else layer.end
            wanted = edge + moved
            wanted += self._pull([wanted], {layer.id}, off)
            wanted = base.snap(wanted)
            changed = layer.trim_start(wanted, base.frame) if part == "start" else layer.trim_end(wanted, base.frame)
            document.edit("Trim", base.with_layer(changed), merge=merge)
        elif part == "spare":
            self.setCursor(Qt.ClosedHandCursor)
            document.edit("Slip footage", base.with_layer(layer.slip(moved)), merge=merge)
        self.update()

    def mouseReleaseEvent(self, event):
        if self.pan_release(event) or event.button() != Qt.LeftButton or not self._part:
            return
        part, self._part = self._part, ""
        if part == "keys":
            self.keys.release()
        leader = self._leader_at(event.position()) if part == "link" and self._moved else None
        self._guide, self._base = None, None
        self.unsetCursor()
        if part == "scrub":
            self.scrub_finished.emit()
        else:
            self._document.end_merge()
            self.drag_finished.emit()
        if leader:
            self.link_requested.emit(self._layer_id, leader.id)
        self.update()

    def _leader_at(self, place: QPointF) -> Layer | None:
        """What the link icon would be dropped on."""
        project, other = self._document.project, self.hit(place).layer
        layer = project.layer(self._layer_id)
        return other if layer and other and may_link(project, layer, other) else None

    def _link_tip(self, layer: Layer) -> str:
        project = self._document.project
        chain, others = chain_of(project, layer), led_by(project, layer)
        lines = ["Linked to " + ", which is linked to ".join(map(self.name_of, chain[1:]))] if len(chain) > 1 else []
        lines += ["Linked to this one: " + ", ".join(map(self.name_of, others))] if others else []
        return "\n".join([*lines, "Drag this icon onto another layer to link to it"])

    @staticmethod
    def _flow_tip(layer: Layer) -> str:
        return (f"Optical Flow is {'on' if layer.flow else 'off'}. Click to turn it {'off' if layer.flow else 'on'}.\n"
                "The AI draws extra frames, so the clip moves smoothly up to the frame rate of the project")

    def cancel_drag(self):
        if self._part == "scrub":
            self.scrub_finished.emit()
        if self._part == "keys":
            self.keys.release()
        self._part, self._guide = "", None

    def mouseDoubleClickEvent(self, event):
        hit = self.hit(event.position())
        if event.button() == Qt.LeftButton and hit.spot and hit.spot.index < 0 and not hit.spot.name:
            self.keys.double_click(hit.spot, self._time(event.position().x()))
        elif event.button() == Qt.LeftButton and hit.layer and hit.part in ("body", "name"):
            self._document.select([hit.layer.id])
            self.edit_requested.emit()
        else:
            self.mousePressEvent(event)

    def leaveEvent(self, event):
        if not self._part:
            self._hover = Hit(None, "")
            self.update()

    def wheelEvent(self, event):
        steps = (event.angleDelta().y() or event.angleDelta().x()) / 120
        plain = event.modifiers() in (Qt.NoModifier, Qt.ShiftModifier)
        if plain and (event.position().x() < HEADER or event.modifiers() == Qt.ShiftModifier):
            self._bar.setValue(round(self._bar.value() - steps * ROW))
            event.accept()
        else:
            super().wheelEvent(event)

    def place_at(self, place: QPointF) -> tuple[int, float]:
        """The row and the moment there, for something new. Below all layers it is the last row."""
        row = min(max(self.index_at(place.y()), 0), len(self._document.project.layers))
        return row, self._time(place.x()) if place.x() >= HEADER else self._position

    def under_mouse(self) -> tuple[int, float] | None:
        """The same for the mouse, if it is here."""
        place = self.mapFromGlobal(QCursor.pos())
        return self.place_at(QPointF(place)) if self.underMouse() and self.rect().contains(place) else None

    def contextMenuEvent(self, event):
        menu = QMenu(self)
        layer, _, spot = self.hit(QPointF(event.pos()))
        if spot:
            self.keys.fill_menu(menu, spot)
            menu.exec(event.globalPos())
            menu.deleteLater()
            return
        self.menu_wanted.emit(menu, QPointF(event.pos()))
        if layer and any(one.drawn for one in self._document.selected):
            blends = menu.addMenu("Blend mode")
            current = self._document.layer.blend
            for key, name in BLENDS:
                action = blends.addAction(name, lambda key=key: self._document.set_values("Blend mode", blend=key))
                action.setCheckable(True)
                action.setChecked(key == current)
        if menu.actions():
            menu.exec(event.globalPos())
        menu.deleteLater()

    # --- files from Windows or the Project panel ---

    @staticmethod
    def _files(event) -> list[str]:
        return [url.toLocalFile() for url in event.mimeData().urls() if os.path.isfile(url.toLocalFile())]

    def dragEnterEvent(self, event):
        if self._files(event) or event.mimeData().hasFormat(ADD_MIME):
            event.acceptProposedAction()

    def dragMoveEvent(self, event):
        self._drop_row, self._drop = self.place_at(event.position())
        self.update()
        event.acceptProposedAction()

    def dragLeaveEvent(self, event):
        self._drop = None
        self.update()

    def dropEvent(self, event):
        (row, seconds), self._drop = self.place_at(event.position()), None
        self.update()
        event.acceptProposedAction()
        if event.mimeData().hasFormat(ADD_MIME):
            self.thing_dropped.emit(bytes(event.mimeData().data(ADD_MIME)).decode("utf-8", "replace"), seconds, row)
        else:
            self.files_dropped.emit(self._files(event), seconds, row)

    # --- drawing ---

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        back, text = theme["timeline"], theme["text"]
        painter.fillRect(self.rect(), back)
        font = painter.font()
        font.setPointSizeF(8)
        painter.setFont(font)
        layers = self._document.project.layers
        area = QRectF(HEADER, 0, self.width() - HEADER, self.height())
        if not layers:
            painter.setPen(theme.dim)
            painter.drawText(self.rect(), Qt.AlignCenter,
                             "This comp is empty. Drag something here, or go back with the arrow above" if self._document.project.open
                             else "Drag videos, pictures or sounds here, or double-click one in the Project panel")
        for index in range(max(0, self.index_at(0)), min(len(layers), self.index_at(self.height()) + 1)):
            layer, top = layers[index], self.row_top(index)
            chosen = layer.id in self._document.selection
            row = QRectF(0, top, self.width(), ROW)
            if chosen:
                painter.fillRect(row, mix(back, text, 0.07))
            painter.save()
            painter.setClipRect(area)
            self._draw_clip(painter, layer, chosen)
            painter.restore()
            self._draw_name(painter, layer, QRectF(0, top, HEADER, ROW), chosen)
            self.keys.draw(painter, layer, chosen, self._position)
            bottom = self.row_top(index + 1)
            painter.setPen(QPen(mix(back, text, 0.11), 1))
            painter.drawLine(QPointF(0, bottom), QPointF(self.width(), bottom))
        self._draw_links(painter)
        painter.setPen(QPen(theme["window"], 1))
        painter.drawLine(QPointF(HEADER, 0), QPointF(HEADER, self.height()))
        self.keys.draw_box(painter)
        if self._drop is not None and layers:  # the row where it goes
            y = max(self.row_top(min(self._drop_row, len(layers))), 1.5)
            painter.setPen(QPen(theme["keyframe"], 3))
            painter.drawLine(QPointF(0, y), QPointF(self.width(), y))
        for seconds, color, style in ((self._guide, theme["keyframe"], Qt.DashLine),
                                      (self._drop, theme["keyframe"], Qt.SolidLine),
                                      (self._position if layers else None, theme["accent"], Qt.SolidLine)):
            if seconds is not None and self.x_at(seconds) >= HEADER:
                painter.setPen(QPen(color, 1.5, style))
                painter.drawLine(QPointF(self.x_at(seconds), 0), QPointF(self.x_at(seconds), self.height()))

    def _draw_name(self, painter: QPainter, layer: Layer, box: QRectF, chosen: bool):
        painter.fillRect(box, mix(theme["panel"], theme["accent"], 0.22) if chosen else theme["panel"])
        middle = box.center().y()
        faint = mix(theme["panel"], theme["text"], 0.3)
        if layer.has_picture:
            draw_icon(painter, "eye" if layer.visible else "eye_off", QPointF(6, middle - 8),
                      theme["text"] if layer.visible else faint)
        if layer.has_sound:
            draw_icon(painter, "sound" if layer.audible else "muted", QPointF(30, middle - 8),
                      theme["text"] if layer.audible else faint)
        painter.setPen(Qt.NoPen)
        painter.setBrush(theme[COLORS[layer.kind]])
        badge = QRectF(52, middle - 7, 16, 14)
        painter.drawRoundedRect(badge, 3, 3)
        project = self._document.project
        painter.setPen(QColor("white"))
        painter.drawText(badge, Qt.AlignCenter, str(1 + next(i for i, other in enumerate(project.layers) if other.id == layer.id)))
        leader, moving = leader_of(project, layer), bool(animated(layer))
        if moving:  # a triangle for its keyframes, like in After Effects
            x, opened = 76, self.keys.is_open(layer)
            painter.setPen(Qt.NoPen)
            painter.setBrush(theme["text"] if opened or chosen else theme.dim)
            painter.drawPolygon(QPolygonF(
                [QPointF(x - 4, middle - 2), QPointF(x + 4, middle - 2), QPointF(x, middle + 4)] if opened else
                [QPointF(x - 2, middle - 4), QPointF(x - 2, middle + 4), QPointF(x + 4, middle)]))
        if layer.has_picture:
            over = self._hover.layer is not None and self._hover.layer.id == layer.id
            draw_icon(painter, "link", QPointF(HEADER - LINES - 18, middle - 8),
                      self._link_color(leader) if leader else theme["text"] if over or chosen else faint)
        if layer.kind == "video":
            toggle = QRectF(HEADER - LINES - 20 - FLOW_BOX, middle - 9, FLOW_BOX - 3, 18)
            painter.setPen(QPen(theme["accent"] if layer.flow else faint, 1))
            painter.setBrush(mix(theme["panel"], theme["accent"], 0.75) if layer.flow else Qt.NoBrush)
            painter.drawRoundedRect(toggle, 3, 3)
            draw_icon(painter, "flow", QPointF(toggle.center().x() - 8, middle - 8),
                      QColor("white") if layer.flow else theme["text"] if over or chosen else faint)
        if may_be_flat(layer):
            toggle = QRectF(HEADER - LINES - 20 - FLOW_BOX - SPACE_BOX, middle - 9, SPACE_BOX - 3, 18)
            painter.setPen(QPen(theme["accent"] if layer.deep else faint, 1))
            painter.setBrush(mix(theme["panel"], theme["accent"], 0.75) if layer.deep else Qt.NoBrush)
            painter.drawRoundedRect(toggle, 3, 3)
            draw_icon(painter, "cube", QPointF(toggle.center().x() - 8, middle - 8),
                      QColor("white") if layer.deep else theme["text"] if over or chosen else faint)
        elif layer.kind in ("camera", "light", "model"):
            draw_icon(painter, "cube" if layer.kind == "model" else layer.kind, QPointF(HEADER - LINES - 28 - FLOW_BOX, middle - 8), theme["text"])
        begin = 85 if moving else 74
        room = QRectF(begin, box.top(), box.width() - begin - LINES - 22 - (0 if layer.kind == "audio" else FLOW_BOX + (
            0 if layer.kind in ("camera", "light", "model") else SPACE_BOX)), box.height())
        if leader:
            small = painter.font()
            small.setPointSizeF(7)
            painter.save()
            painter.setFont(small)
            painter.setPen(self._link_color(leader))
            row = 1 + next(i for i, other in enumerate(project.layers) if other.id == leader.id)
            painter.drawText(QRectF(room.left(), middle, room.width(), 14), Qt.AlignVCenter | Qt.AlignLeft,
                             painter.fontMetrics().elidedText(f"\u2192 {row}: {self.name_of(leader)}", Qt.ElideRight, int(room.width())))
            painter.restore()
            room = QRectF(room.left(), middle - 15, room.width(), 15)
        painter.setPen(theme["text"] if layer.visible else theme.dim)
        name = painter.fontMetrics().elidedText(self.name_of(layer), Qt.ElideRight, int(room.width()))
        painter.drawText(room, Qt.AlignVCenter | Qt.AlignLeft, name)

    def _leaders(self) -> list[int]:
        """Each has a color and a lane of its own for the lines that lead to it."""
        wanted = {layer.link.layer for layer in self._document.project.layers if layer.link}
        return [layer.id for layer in self._document.project.layers if layer.id in wanted]

    def _link_color(self, leader: Layer) -> QColor:
        return LINKS[self._leaders().index(leader.id) % len(LINKS)]

    def _draw_links(self, painter: QPainter):
        """From every linked layer to its leader, with an arrow there."""
        project, leaders = self._document.project, self._leaders()
        rows = {layer.id: self.row_top(i) + ROW / 2 for i, layer in enumerate(project.layers)}
        chosen = set(self._document.selection)
        painter.setBrush(Qt.NoBrush)
        for layer in project.layers:
            leader = leader_of(project, layer)
            if not leader:
                continue
            number = leaders.index(leader.id)
            strong = bool(chosen & {layer.id, leader.id})
            color = LINKS[number % len(LINKS)] if strong or not chosen else mix(theme["panel"], LINKS[number % len(LINKS)], 0.55)
            # The line comes in a little above or below the middle, so that a chain can go on from there.
            lane, begin = HEADER - LINES + 3 + number % 4 * 2.6, HEADER - LINES - 2
            down = rows[leader.id] > rows[layer.id]
            start, end = rows[layer.id] + (4 if down else -4), rows[leader.id] + (-4 if down else 4)
            painter.setPen(QPen(color, 1.8 if strong else 1.3))
            painter.drawPolyline([QPointF(begin, start), QPointF(lane, start), QPointF(lane, end), QPointF(begin + 1, end)])
            painter.setPen(Qt.NoPen)
            painter.setBrush(color)
            painter.drawPolygon(QPolygonF([QPointF(begin - 2, end), QPointF(begin + 3, end - 3), QPointF(begin + 3, end + 3)]))
            painter.setBrush(Qt.NoBrush)
        if self._part == "link" and self._moved and self._layer_id in rows:
            leader = self._leader_at(self._mouse)
            color = theme["keyframe"] if leader else theme.dim
            if leader:
                painter.setPen(QPen(color, 2))
                painter.drawRect(QRectF(1, rows[leader.id] - ROW / 2 + 1, self.width() - 3, ROW - 2))
            painter.setPen(QPen(color, 2))
            painter.drawLine(QPointF(HEADER - LINES - 10, rows[self._layer_id]), self._mouse)

    @staticmethod
    def name_of(layer: Layer) -> str:
        return " ".join(layer.text.text.split()) or "Empty text" if layer.text else layer.name

    def _draw_clip(self, painter: QPainter, layer: Layer, chosen: bool):
        rect, color, back = self.clip_rect(layer), theme[COLORS[layer.kind]], theme["timeline"]
        on = layer.visible if layer.has_picture else layer.audible
        hovered = self._hover.layer is not None and self._hover.layer.id == layer.id
        spare = self.spare_rect(layer)
        if spare and (chosen or hovered) and spare.width() > rect.width() + 1:
            path = QPainterPath()
            path.addRoundedRect(spare, 3, 3)
            painter.fillPath(path, mix(back, color, 0.16))
            painter.fillPath(path, QBrush(mix(back, color, 0.42), Qt.BDiagPattern))
            painter.setPen(QPen(mix(back, color, 0.45), 1))
            painter.setBrush(Qt.NoBrush)  # the names leave theirs behind
            painter.drawPath(path)
        if rect.right() < HEADER or rect.left() > self.width():
            return
        path = QPainterPath()
        path.addRoundedRect(rect, 4, 4)
        body = mix(back, color, (0.62 if chosen else 0.5) if on else 0.2)
        painter.fillPath(path, body)
        painter.save()
        painter.setClipPath(path, Qt.IntersectClip)
        if layer.has_sound and layer.path:
            self._draw_wave(painter, layer, rect, mix(body, theme["text"], 0.38 if layer.audible else 0.12))
        left = max(rect.left(), HEADER) + 7
        picture = self.pictures.get(layer.path)
        if picture and not picture.isNull() and rect.width() > 120:
            high = rect.height()
            wide = high * picture.width() / picture.height()
            painter.drawPixmap(QRectF(rect.left(), rect.top(), wide, high), picture, QRectF(picture.rect()))
            left = max(left, rect.left() + wide + 6)
        shade = QColor("white") if body.lightness() < 150 else QColor("black")
        painter.setPen(shade)
        label = self.name_of(layer)
        if not layer.curve.is_normal:
            label += "   ramp" if not layer.curve.is_constant else f"   {layer.curve.speed_at(0):g}x"
        if layer.remap:
            label += "   time remap"
        if layer.flow:
            label += "   flow"
        if layer.motion_blur:
            label += "   blur"
        if layer.kind == "comp" and (chosen or hovered):
            label += "   (double-click to open)"
        if layer.link:
            leader = leader_of(self._document.project, layer)
            label += f"   \u2192 {self.name_of(leader)}" if leader else ""
        if layer.steady.mode:
            label += "   stabilized"
        if any(effect.on for effect in layer.effects):
            label += "   fx"
        if layer.roto and layer.roto.masks.times:
            label += "   frozen" if layer.roto.frozen else "   roto"
        room = QRectF(left, rect.top(), rect.right() - left - 6, rect.height())
        if room.width() > 16:
            painter.drawText(room, Qt.AlignVCenter | Qt.AlignLeft,
                             painter.fontMetrics().elidedText(label, Qt.ElideRight, int(room.width())))
        if layer.roto and layer.kind == "video":
            self._draw_masks(painter, layer, rect)
        if layer.ramp:
            painter.setPen(Qt.NoPen)
            painter.setBrush(theme["graph"])
            for key in layer.keys:
                if layer.first - 1e-6 <= key.time <= layer.last + 1e-6:
                    x, y = self.x_at(layer.time_of(key.time)), rect.bottom() - 5
                    painter.drawPolygon(QPolygonF([QPointF(x, y - 3.5), QPointF(x + 3.5, y), QPointF(x, y + 3.5),
                                                   QPointF(x - 3.5, y)]))
        if chosen and not self.keys.rows(layer):  # all other keyframes, along the top
            painter.setPen(Qt.NoPen)
            painter.setBrush(theme["keyframe"])
            for time in {key.time for one in channels(layer) if one.id != SPEED for key in keys_of(layer, one.id)}:
                if layer.first - 1e-6 <= time <= layer.last + 1e-6:
                    x, y = self.x_at(layer.time_of(time)), rect.top() + 4.5
                    painter.drawPolygon(QPolygonF([QPointF(x, y - 3), QPointF(x + 3, y), QPointF(x, y + 3),
                                                   QPointF(x - 3, y)]))
        painter.restore()
        painter.setPen(QPen(theme["text"] if chosen else mix(body, theme["text"], 0.25), 1.4 if chosen else 1))
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(path)
        if (chosen or hovered) and rect.width() > 24:
            painter.setPen(QPen(mix(color, theme["text"], 0.6), 2))
            for x in (rect.left() + 3, rect.right() - 3):
                painter.drawLine(QPointF(x, rect.top() + 7), QPointF(x, rect.bottom() - 7))

    def _draw_masks(self, painter: QPainter, layer: Layer, rect: QRectF):
        """A line where the Roto Brush has masks, with marks at the frames that were corrected."""
        masks = self.masks_of(layer)
        if not masks.times:
            return
        times, frame = np.array(masks.times), 1 / layer.rate if layer.rate > 0 else 1 / 30
        if layer.remap:  # the footage can go any way, so look at every place
            places = np.arange(max(rect.left(), HEADER), min(rect.right(), self.width()), 2.0)
            moments = layer.footage_at(self.view.start + (places - self.view.left) / max(self.view.scale(self.width()), 1e-9))
            near = np.clip(np.searchsorted(times, moments + frame * 0.3) - 1, 0, None)
            for x in places[np.abs(moments - times[near]) < 2 * frame].tolist():
                painter.fillRect(QRectF(x, rect.bottom() - 3, 2, 3), MASKS if layer.roto.on else mix(theme["timeline"], MASKS, 0.4))
            return
        breaks = np.flatnonzero(np.diff(times) > max(2.5 * frame, 0.12)) + 1
        color = MASKS if layer.roto.on else mix(theme["timeline"], MASKS, 0.4)
        for piece in np.split(times, breaks):
            left, right = (self.x_at(layer.time_of(time)) for time in (piece[0], piece[-1] + frame))
            painter.fillRect(QRectF(left, rect.bottom() - 3, max(right - left, 2.0), 3), color)
        for time, mark in zip(masks.times, masks.marks):
            if mark == BY_HAND:
                painter.fillRect(QRectF(self.x_at(layer.time_of(time)) - 1, rect.bottom() - 8, 2.5, 8), color)

    def _draw_wave(self, painter: QPainter, layer: Layer, rect: QRectF, color: QColor):
        peaks = self._sounds.peaks(layer.path)
        if peaks is None or not len(peaks):
            return
        low, high = max(rect.left(), HEADER), min(rect.right(), self.width())
        places = np.arange(math.floor(low), math.ceil(high) + 1, 2.0)
        if len(places) < 2:
            return
        seconds = self.view.start + (places - self.view.left) / max(self.view.scale(self.width()), 1e-9)
        numbers = np.clip((layer.footage_at(seconds) * PEAKS).astype(int), 0, len(peaks) - 1)
        # The loudest moment between two places, so that peaks don't flicker.
        edges = np.maximum.reduceat(peaks, numbers[:-1]) if np.all(np.diff(numbers) > 0) else peaks[numbers[:-1]]
        size = np.sqrt(np.clip(edges * np.minimum(layer.over("volume", seconds[:-1]), 200) / 100, 0, 1)) * (rect.height() / 2 - 2)
        middle = rect.center().y()
        painter.setPen(QPen(color, 1.3))
        painter.drawLines([line for x, s in zip(places.tolist(), size.tolist())
                           for line in (QPointF(x, middle - s), QPointF(x, middle + s))])


TIMELINE_LEFT = HEADER + MARGIN
