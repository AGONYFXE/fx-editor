"""Small drawn icons that follow the colors of the app."""
import math

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QToolButton

from app.timeline.curves import PRESETS
from app.ui.theme import mix, theme

SIZE = 16


def _draw(p: QPainter, name: str, color: QColor) -> None:
    def fill(*points):
        p.setPen(Qt.NoPen)
        p.setBrush(color)
        p.drawPolygon(QPolygonF([QPointF(x, y) for x, y in points]))

    def line(*points, width=1.6):
        p.setPen(QPen(color, width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(Qt.NoBrush)
        p.drawPolyline(QPolygonF([QPointF(x, y) for x, y in points]))

    def bar(x, y, w, h):
        p.fillRect(QRectF(x, y, w, h), color)

    if name == "play":
        fill((4, 2), (14, 8), (4, 14))
    elif name == "pause":
        bar(3.5, 2.5, 3.2, 11), bar(9.3, 2.5, 3.2, 11)
    elif name == "back":
        bar(11, 3, 2, 10), fill((9.5, 3), (9.5, 13), (3, 8))
    elif name == "forward":
        bar(3, 3, 2, 10), fill((6.5, 3), (6.5, 13), (13, 8))
    elif name == "first":
        bar(2, 3, 2, 10), fill((9, 3), (9, 13), (4, 8)), fill((14, 3), (14, 13), (9, 8))
    elif name == "last":
        bar(12, 3, 2, 10), fill((7, 3), (7, 13), (12, 8)), fill((2, 3), (2, 13), (7, 8))
    elif name == "loop":
        line((4, 10), (2.5, 8), (2.5, 4.5), (12, 4.5)), line((10, 2.3), (12.4, 4.5), (10, 6.7))
        line((12, 6), (13.5, 8), (13.5, 11.5), (4, 11.5)), line((6, 9.3), (3.6, 11.5), (6, 13.7))
    elif name in ("sound", "muted"):
        fill((2, 6), (5, 6), (9, 2.5), (9, 13.5), (5, 10), (2, 10))
        if name == "muted":
            line((11, 6), (14.5, 10)), line((14.5, 6), (11, 10))
        else:
            p.setPen(QPen(color, 1.5, Qt.SolidLine, Qt.RoundCap))
            p.drawArc(QRectF(7.5, 5, 5, 6), -60 * 16, 120 * 16)
            p.drawArc(QRectF(7, 2.5, 8, 11), -60 * 16, 120 * 16)
    elif name == "fullscreen":
        for x, y in ((2.5, 2.5), (13.5, 2.5), (13.5, 13.5), (2.5, 13.5)):
            dx, dy = (3.5 if x < 8 else -3.5), (3.5 if y < 8 else -3.5)
            line((x + dx, y), (x, y), (x, y + dy))
    elif name == "popout":
        line((7, 4), (3, 4), (3, 13), (12, 13), (12, 9)), line((9, 2.5), (13.5, 2.5), (13.5, 7)), line((13, 3), (7.5, 8.5))
    elif name == "dock":
        line((7, 4), (3, 4), (3, 13), (12, 13), (12, 9)), line((8, 4), (8, 8), (12, 8)), line((8.5, 7.5), (13.5, 2.5))
    elif name == "link":
        p.setPen(QPen(color, 1.5, Qt.SolidLine, Qt.RoundCap))
        p.setBrush(Qt.NoBrush)
        p.save()
        p.translate(8, 8)
        p.rotate(-45)
        p.drawRoundedRect(QRectF(-7, -2.4, 7.4, 4.8), 2.4, 2.4)
        p.drawRoundedRect(QRectF(-0.4, -2.4, 7.4, 4.8), 2.4, 2.4)
        p.restore()
    elif name == "flow":  # a picture flowing on
        for y in (4.5, 8, 11.5):
            wave = QPainterPath(QPointF(2, y))
            wave.cubicTo(5, y - 3.6, 7.5, y + 3.6, 10.5 if y != 8 else 13, y)
            p.setPen(QPen(color, 1.4, Qt.SolidLine, Qt.RoundCap))
            p.setBrush(Qt.NoBrush)
            p.drawPath(wave)
        line((11.3, 5.8), (13.7, 8), (11.3, 10.2), width=1.4)
    elif name == "close":
        line((4, 4), (12, 12)), line((12, 4), (4, 12))
    elif name in ("zoom_in", "zoom_out"):
        p.setPen(QPen(color, 1.6))
        p.drawEllipse(QRectF(2, 2, 9, 9))
        line((10, 10), (14, 14), width=2), line((4.5, 6.5), (8.5, 6.5), width=1.3)
        if name == "zoom_in":
            line((6.5, 4.5), (6.5, 8.5), width=1.3)
    elif name == "fit":
        line((2, 3), (2, 13)), line((14, 3), (14, 13)), line((4.5, 8), (11.5, 8))
        line((6.5, 5.8), (4.3, 8), (6.5, 10.2)), line((9.5, 5.8), (11.7, 8), (9.5, 10.2))
    elif name in ("key", "key_add"):
        fill((7, 2.5), (12, 7.5), (7, 12.5), (2, 7.5))
        if name == "key_add":
            line((13, 10), (13, 15), width=1.5), line((10.5, 12.5), (15.5, 12.5), width=1.5)
    elif name == "trash":
        line((3, 4.5), (13, 4.5)), line((6, 4), (6, 2.5), (10, 2.5), (10, 4)), line((4.2, 5), (5, 13.5), (11, 13.5), (11.8, 5))
    elif name in ("eye", "eye_off"):
        path = QPainterPath(QPointF(1.5, 8))
        path.quadTo(8, 0.5, 14.5, 8)
        path.quadTo(8, 15.5, 1.5, 8)
        p.setPen(QPen(color, 1.4))
        p.drawPath(path)
        p.setBrush(color)
        p.drawEllipse(QRectF(6, 6, 4, 4))
        if name == "eye_off":
            line((3, 13.5), (13, 2.5))
    elif name == "split":
        line((8, 1.5), (8, 14.5), width=1.4), bar(1, 5, 5, 6), bar(10, 5, 5, 6)
    elif name in ("trim_start", "trim_end"):
        x, way = (3, 1) if name == "trim_start" else (13, -1)
        line((x + 2.5 * way, 2.5), (x, 2.5), (x, 13.5), (x + 2.5 * way, 13.5), width=1.8)
        bar(min(x + 4 * way, x + 10 * way), 5.5, 6, 5)
    elif name == "text":
        line((3, 3), (13, 3), width=2), line((8, 3), (8, 13.5), width=2), line((6, 13.5), (10, 13.5), width=1.4)
    elif name == "adjust":
        p.setPen(QPen(color, 1.5))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QRectF(2.5, 2.5, 11, 11))
        p.setPen(Qt.NoPen)
        p.setBrush(color)
        p.drawPie(QRectF(2.5, 2.5, 11, 11), 90 * 16, 180 * 16)
    elif name == "eyedropper":
        line((2.5, 13.5), (4, 10), (8.5, 5.5), width=1.5), line((2.5, 13.5), (6, 12), (10.5, 7.5), width=1.5)
        line((7.2, 4.2), (11.8, 8.8), width=1.8), line((10.5, 5.5), (12.8, 3.2), width=3.6)
    elif name == "comp":
        p.setPen(QPen(color, 1.4))
        p.setBrush(Qt.NoBrush)
        p.drawRect(QRectF(2, 2.5, 12, 11))
        bar(4.5, 5, 5, 2), bar(6.5, 9, 5, 2)
    elif name == "comp_back":
        line((13, 13), (13, 8), (3.5, 8), width=1.8), line((7, 4.2), (3, 8), (7, 11.8), width=1.8)
    elif name in ("cube", "cube_on"):
        top, left, right = ((8, 1.5), (14, 4.7), (8, 8), (2, 4.7)), ((2, 4.7), (8, 8), (8, 14.8), (2, 11.4)), ((14, 4.7), (8, 8), (8, 14.8), (14, 11.4))
        if name == "cube_on":
            fill(*top)
        for side in (top, left, right):
            line(*side, side[0], width=1.3)
    elif name == "sphere":
        p.setPen(QPen(color, 1.4))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QRectF(2, 2, 12, 12))
        p.drawArc(QRectF(2, 5.4, 12, 5.2), 180 * 16, 180 * 16)
        p.setPen(Qt.NoPen)
        p.setBrush(color)
        p.drawEllipse(QRectF(5, 4, 2.6, 2))
    elif name == "cylinder":
        p.setPen(QPen(color, 1.4))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QRectF(3, 1.8, 10, 4.2))
        p.drawArc(QRectF(3, 10, 10, 4.2), 180 * 16, 180 * 16)
        line((3, 4), (3, 12), width=1.4), line((13, 4), (13, 12), width=1.4)
    elif name == "plane":
        line((5, 5), (11, 5), (15, 12), (1, 12), (5, 5), width=1.4)
        line((8, 5), (8, 12), width=0.9), line((3.2, 8.2), (12.8, 8.2), width=0.9)
    elif name == "light":
        p.setPen(QPen(color, 1.4))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QRectF(4.5, 4, 7, 7))
        line((6.4, 13), (9.6, 13), width=1.5), line((7, 15), (9, 15), width=1.2)
        for x, y, a, b in ((8, 0.7, 8, 2), (1.4, 7.5, 2.8, 7.5), (14.6, 7.5, 13.2, 7.5), (3.2, 2.7, 4.2, 3.7), (12.8, 2.7, 11.8, 3.7)):
            line((x, y), (a, b), width=1.2)
    elif name == "camera":
        p.setPen(QPen(color, 1.4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(QRectF(1.5, 4.5, 8.5, 7.5), 1.5, 1.5)
        line((10.5, 7.2), (14.5, 4.8), (14.5, 11.7), (10.5, 9.3), width=1.4)
    elif name == "file":
        line((3.5, 1.8), (9.5, 1.8), (13, 5.3), (13, 14.2), (3.5, 14.2), (3.5, 1.8), width=1.4), line((9.5, 1.8), (9.5, 5.3), (13, 5.3), width=1.2)
    elif name == "import":
        line((2.5, 9.5), (2.5, 13.5), (13.5, 13.5), (13.5, 9.5), width=1.6)
        line((8, 1.8), (8, 10), width=1.6), line((4.8, 7), (8, 10.2), (11.2, 7), width=1.6)
    elif name.startswith("mask_"):
        p.setPen(QPen(color, 1.5, Qt.CustomDashLine))
        pen = p.pen()
        pen.setDashPattern([2.0, 1.4])
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        if name == "mask_circle":
            p.drawEllipse(QRectF(2, 2, 12, 12))
            corners = ((8, 2), (14, 8), (8, 14), (2, 8))
        else:
            box = QRectF(2.5, 2.5, 11, 11) if name == "mask_square" else QRectF(1.5, 4, 13, 8)
            p.drawRect(box)
            corners = ((box.left(), box.top()), (box.right(), box.top()), (box.right(), box.bottom()), (box.left(), box.bottom()))
        for x, y in corners:
            bar(x - 1.4, y - 1.4, 2.8, 2.8)
    elif name == "pen":
        line((8, 1.5), (12, 8), (10, 12), (6, 12), (4, 8), (8, 1.5), width=1.4), line((8, 2), (8, 7.5), width=1.2)
        bar(5.5, 13, 5, 2)
        p.setPen(Qt.NoPen)
        p.setBrush(color)
        p.drawEllipse(QRectF(6.8, 7.2, 2.4, 2.4))
    elif name.startswith("liquify_"):
        _draw_liquify(p, name[8:], color, line, fill, bar)
    elif name.startswith("solid_"):
        _draw_solid(p, name[6:], color)
    elif name == "copy":
        line((5, 4), (5, 2), (14, 2), (14, 11), (12, 11), width=1.4)
        line((2, 5), (11, 5), (11, 14), (2, 14), (2, 5), width=1.4)
    elif name == "target":
        p.setPen(QPen(color, 1.5))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QRectF(3, 3, 10, 10))
        for x, y in ((0, -1), (1, 0), (0, 1), (-1, 0)):
            line((8 + 3 * x, 8 + 3 * y), (8 + 7.3 * x, 8 + 7.3 * y), width=1.5)
    elif name == "magnet":
        p.setPen(QPen(color, 3, Qt.SolidLine, Qt.FlatCap))
        p.setBrush(Qt.NoBrush)
        p.drawArc(QRectF(3.5, 5, 9, 9), 180 * 16, 180 * 16)
        line((3.5, 9.5), (3.5, 5.5), width=3), line((12.5, 9.5), (12.5, 5.5), width=3)
        bar(2, 1.5, 3, 1.8), bar(11, 1.5, 3, 1.8)
    elif name == "stopwatch":
        p.setPen(QPen(color, 1.4))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QRectF(3, 4, 10, 10))
        line((8, 9), (8, 6.2), width=1.4), line((6.5, 1.8), (9.5, 1.8), width=1.6), line((8, 2), (8, 4), width=1.4)
    elif name == "key_back":
        fill((11, 3.5), (11, 12.5), (4.5, 8))
    elif name == "key_next":
        fill((5, 3.5), (5, 12.5), (11.5, 8))
    elif name == "open":
        fill((3.5, 5.5), (12.5, 5.5), (8, 11))
    elif name == "closed":
        fill((5.5, 3.5), (11, 8), (5.5, 12.5))
    elif name in ("up", "down"):
        end, way = (3, 1) if name == "up" else (13, -1)
        line((8, end), (8, end + 10 * way)), line((4, end + 4 * way), (8, end), (12, end + 4 * way))
    elif name == "reset":
        p.setPen(QPen(color, 1.5, Qt.SolidLine, Qt.RoundCap))
        p.setBrush(Qt.NoBrush)
        p.drawArc(QRectF(3, 3, 10, 10), -150 * 16, 290 * 16)
        fill((1.2, 4.2), (6.6, 3.8), (4.2, 8.6))
    elif name.startswith("curve_"):
        a, b, c, d = next(bend for key, _, _, bend in PRESETS if key == name[6:])
        path = QPainterPath(QPointF(2, 13.5))
        size, high = 12, 11 if d <= 1 and b <= 1 else 8.5
        path.cubicTo(2 + a * size, 13.5 - b * high, 2 + c * size, 13.5 - d * high, 2 + size, 13.5 - high)
        p.setPen(QPen(color, 1.8, Qt.SolidLine, Qt.RoundCap))
        p.setBrush(Qt.NoBrush)
        p.drawPath(path)
    elif name == "hold":
        line((2, 13), (9, 13), (9, 3), (14, 3), width=1.8)
    elif name in ("ease", "linear"):
        path = QPainterPath(QPointF(2.5, 13))
        path.cubicTo(8.5, 13, 7.5, 3, 13.5, 3) if name == "ease" else path.lineTo(13.5, 3)
        p.setPen(QPen(color, 1.8, Qt.SolidLine, Qt.RoundCap))
        p.drawPath(path)


def _draw_liquify(p: QPainter, tool: str, color: QColor, line, fill, bar) -> None:
    if tool == "warp":  # a line that is pushed
        path = QPainterPath(QPointF(2, 13))
        path.cubicTo(6, 13, 5, 5, 8, 5)
        path.cubicTo(11, 5, 10, 13, 14, 13)
        p.setPen(QPen(color, 1.6, Qt.SolidLine, Qt.RoundCap))
        p.setBrush(Qt.NoBrush)
        p.drawPath(path)
        fill((8, 0.5), (10.8, 3.6), (5.2, 3.6))
    elif tool == "turbulence":
        p.setPen(QPen(color, 1.5, Qt.SolidLine, Qt.RoundCap))
        p.setBrush(Qt.NoBrush)
        for y, way in ((4, 1), (8, -1), (12, 1)):
            path = QPainterPath(QPointF(1.5, y))
            path.cubicTo(5, y - 4 * way, 6, y + 4 * way, 8.5, y)
            path.cubicTo(11, y - 3 * way, 12, y + 2 * way, 14.5, y - way)
            p.drawPath(path)
    elif tool in ("twirl", "twirl_back"):
        p.save()
        if tool == "twirl_back":
            p.translate(16, 0)
            p.scale(-1, 1)
        turns = [i / 40 * 1.7 * math.pi * 2 for i in range(41)]
        line(*((8 + math.cos(turn - 2.2) * (0.6 + turn * 0.54), 8 + math.sin(turn - 2.2) * (0.6 + turn * 0.54)) for turn in turns), width=1.5)
        end = turns[-1]
        x, y, way = 8 + math.cos(end - 2.2) * (0.6 + end * 0.54), 8 + math.sin(end - 2.2) * (0.6 + end * 0.54), end - 2.2 + math.pi / 2
        fill(*((x + math.cos(way + turn) * size, y + math.sin(way + turn) * size) for turn, size in ((0, 3.4), (2.2, 2.8), (-2.2, 2.8))))
        p.restore()
    elif tool in ("pucker", "bloat"):
        for x, y in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
            tip, tail = (2, 6.5) if tool == "pucker" else (6.5, 2)
            back = 3 if tool == "pucker" else -3
            line((8 + tail * x, 8 + tail * y), (8 + tip * x, 8 + tip * y), width=1.4)
            line((8 + (tip + back) * x, 8 + tip * y), (8 + tip * x, 8 + tip * y), (8 + tip * x, 8 + (tip + back) * y), width=1.4)
    elif tool == "shift":
        line((3, 14), (3, 2), width=1.5), line((1, 4.2), (3, 2), (5, 4.2), width=1.4)
        line((14, 8), (7.5, 8), width=1.8), line((10, 5.4), (7.3, 8), (10, 10.6), width=1.8)
    elif tool == "reflect":
        line((8, 1.5), (8, 14.5), width=1.1), fill((6.3, 4), (6.3, 12), (1.2, 12)), line((9.7, 4), (9.7, 12), (14.8, 12), (9.7, 4), width=1.2)
    elif tool == "clone":
        p.setPen(QPen(color, 1.4))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QRectF(1.5, 5.5, 8.5, 8.5))
        p.setBrush(color)
        p.drawEllipse(QRectF(6.5, 2, 8, 8))
    else:  # back to straight lines
        for at in (3, 8, 13):
            line((at, 2), (at, 14), width=1.1), line((2, at), (14, at), width=1.1)


def _draw_solid(p: QPainter, shape: str, color: QColor) -> None:
    box = QRectF(2, 2, 12, 12)
    p.setPen(Qt.NoPen)
    p.setBrush(color)
    if shape == "full":
        p.drawRect(QRectF(1, 3, 14, 10))
    elif shape == "gradient":
        fade, end = QLinearGradient(1, 0, 15, 0), QColor(color)
        end.setAlpha(25)
        fade.setColorAt(0, color)
        fade.setColorAt(1, end)
        p.setBrush(fade)
        p.drawRect(QRectF(1, 3, 14, 10))
    elif shape == "circle":
        p.drawEllipse(box)
    elif shape == "box":
        p.drawRect(QRectF(1.5, 4, 13, 8))
    elif shape == "rounded":
        p.drawRoundedRect(QRectF(1.5, 4, 13, 8), 3, 3)
    elif shape == "triangle":
        p.drawPolygon(QPolygonF([QPointF(8, 2), QPointF(15, 14), QPointF(1, 14)]))
    elif shape == "star":
        turns = [math.radians(36 * i - 90) for i in range(10)]
        p.drawPolygon(QPolygonF([QPointF(8 + math.cos(turn) * size, 8.6 + math.sin(turn) * size)
                                 for turn, size in zip(turns, (7.4, 3.2) * 5)]))
    elif shape == "ring":
        p.setPen(QPen(color, 2.6))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(box.adjusted(1, 1, -1, -1))
    elif shape == "line":
        p.setPen(QPen(color, 2.2, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(2, 13), QPointF(14, 3))


def draw_icon(painter: QPainter, name: str, place: QPointF, color: QColor) -> None:
    """16 by 16 pixels, from the top left."""
    painter.save()
    painter.translate(place)
    _draw(painter, name, color)
    painter.restore()


def make_icon(name: str, color: QColor | None = None) -> QIcon:
    color = color or theme["text"]
    result = QIcon()
    for mode, tint in ((QIcon.Normal, color), (QIcon.Disabled, mix(color, theme["panel"], 0.68))):
        for scale in (1, 2):
            picture = QPixmap(SIZE * scale, SIZE * scale)
            picture.fill(Qt.transparent)
            painter = QPainter(picture)
            painter.setRenderHint(QPainter.Antialiasing)
            painter.scale(scale, scale)
            _draw(painter, name, tint)
            painter.end()
            picture.setDevicePixelRatio(scale)
            result.addPixmap(picture, mode)
    return result


class IconButton(QToolButton):
    def __init__(self, name: str, tip: str = "", checkable: bool = False, parent=None):
        super().__init__(parent)
        self._name = name
        self.setCheckable(checkable)
        self.setToolTip(tip)
        self.setAccessibleName(tip)
        self.setIconSize(QSize(SIZE, SIZE))
        self.setFocusPolicy(Qt.NoFocus)  # or space would press it instead of playing
        theme.changed.connect(self._refresh)
        self._refresh()

    def set_icon(self, name: str):
        self._name = name
        self._refresh()

    def _refresh(self):
        self.setIcon(make_icon(self._name))
