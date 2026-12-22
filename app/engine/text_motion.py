"""Text that comes and goes piece by piece: letters, words or lines."""
import unicodedata
from functools import lru_cache
from typing import NamedTuple

import cv2
import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, QTextBoundaryFinder
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QPainter, QPainterPath, QPainterPathStroker, QPen, QTransform

from app.effects.model import chance
from app.project.model import Layer, TextStyle

_SLIDES = {"up": (0, 1), "down": (0, -1), "left": (1, 0), "right": (-1, 0)}  # where a piece comes from


class Piece(NamedTuple):
    path: QPainterPath
    middle: QPointF
    shadow: QPainterPath | None


class Moment(NamedTuple):
    """Seconds since a text began to come, and until it is gone."""
    into: float
    left: float


def moment_of(layer: Layer, seconds: float | None) -> Moment | None:
    """Nothing while the whole text simply stands there."""
    style = layer.text
    if seconds is None or not (style.appear or style.vanish):
        return None
    into, left = seconds - layer.start, layer.end - seconds
    if style.appear and into < style.appear_s or style.vanish and left < style.vanish_s:
        return Moment(round(into, 4), round(left, 4))
    return None


def reach(style: TextStyle) -> float:
    """Room that moving pieces need around the text, in parts of its size."""
    names = {style.appear, style.vanish} - {"", "fade", "type"}
    if not names:
        return 0.0
    return max(style.travel / 100 if names & set(_SLIDES) else 0.0, 0.45 if names - set(_SLIDES) else 0.0)


def _parts(line: str, piece: str) -> list[tuple[int, int]]:
    """Beginning and end of the pieces of a line."""
    if piece == "line":
        return [(0, len(line))] if line.strip() else []
    joined = any(unicodedata.bidirectional(sign) in ("R", "AL") or 0x900 <= ord(sign) <= 0x109F for sign in line)
    if piece == "word" or joined:  # such letters change their shape beside others
        if any(unicodedata.bidirectional(sign) in ("R", "AL") for sign in line):
            return [(0, len(line))]  # and here words also change their order
        parts, start = [], None
        for index, sign in enumerate(line + " "):
            if sign.isspace():
                if start is not None:
                    parts.append((start, index))
                start = None
            elif start is None:
                start = index
        return parts
    finder = QTextBoundaryFinder(QTextBoundaryFinder.Grapheme, line)
    places = [0]
    while (place := finder.toNextBoundary()) >= 0:
        places.append(place)
    # Qt counts in UTF-16, Python in characters.
    raw = line.encode("utf-16-le")
    texts = [len(raw[:place * 2].decode("utf-16-le", "ignore")) for place in places]
    return [(a, b) for a, b in zip(texts, texts[1:]) if line[a:b].strip()]


@lru_cache(8)
def _pieces(style: TextStyle, unit: float, font_key: str, lines: tuple) -> tuple[Piece, ...]:
    """`lines`: where each line begins, and its text."""
    font = QFont()
    font.fromString(font_key)
    font.setHintingPreference(QFont.PreferNoHinting)
    metrics, result = QFontMetricsF(font), []
    edge = QPen(Qt.black, style.outline * unit * 2 + style.size * unit * 0.02, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    for x, y, line in lines:
        for begin, end in _parts(line, style.piece):
            part, path = line[begin:end], QPainterPath()
            path.setFillRule(Qt.WindingFill)
            wide = metrics.horizontalAdvance(part)
            place = x + metrics.horizontalAdvance(line[:end]) - wide  # with the spacing that the pair has
            path.addText(QPointF(place, y), font, part)
            shadow = path.united(QPainterPathStroker(edge).createStroke(path)) if style.shadow else None
            result.append(Piece(path, QPointF(place + wide / 2, y - metrics.capHeight() / 2), shadow))
    return tuple(result)


@lru_cache(32)
def _ranks(count: int, order: str) -> tuple[int, ...]:
    """Whose turn it is, for every piece."""
    keys = {"backward": lambda i: -i, "middle": lambda i: abs(i - (count - 1) / 2),
            "random": lambda i: chance(7, i)}.get(order, lambda i: i)
    ranks = [0] * count
    for rank, index in enumerate(sorted(range(count), key=keys)):
        ranks[index] = rank
    return tuple(ranks)


def _part(rank: int, count: int, time: float, whole: float, overlap: float, sudden: bool) -> float:
    """How far a piece is, 0 to 1."""
    step = 1 - overlap / 100
    each = whole / (1 + (count - 1) * step) if not sudden else whole / count
    begin = rank * each * (1.0 if sudden else step)
    if sudden:
        return float(time >= begin - 1e-6)
    part = min(max((time - begin) / each, 0.0), 1.0)
    return 1 - (1 - part) ** 3


def _draw_blurred(painter: QPainter, piece: Piece, style: TextStyle, unit: float, sigma: float) -> None:
    edge = sigma * 3 + style.outline * unit + 2
    box = piece.path.boundingRect().adjusted(-edge, -edge, edge, edge)
    image = QImage(max(1, int(box.width()) + 1), max(1, int(box.height()) + 1), QImage.Format_ARGB32_Premultiplied)
    image.fill(Qt.transparent)
    inner = QPainter(image)
    inner.setRenderHint(QPainter.Antialiasing)
    inner.translate(-box.topLeft())
    _ink(inner, piece.path, style, unit)
    inner.end()
    data = np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.bytesPerLine() // 4, 4)
    data = cv2.GaussianBlur(data, (0, 0), sigma)
    soft = QImage(data.data, image.width(), image.height(), data.strides[0], QImage.Format_ARGB32_Premultiplied)
    painter.drawImage(QRectF(box.topLeft(), soft.size()), soft)


def _ink(painter: QPainter, path: QPainterPath, style: TextStyle, unit: float) -> None:
    if style.outline > 0:
        painter.strokePath(path, QPen(QColor(style.outline_color), style.outline * unit * 2, Qt.SolidLine, Qt.RoundCap,
                                      Qt.RoundJoin))
    painter.fillPath(path, QColor(style.color))


def draw_pieces(painter: QPainter, style: TextStyle, font: QFont, lines, unit: float, moment: Moment) -> None:
    """Instead of the whole text. `unit`: pixels here per pixel of the project."""
    pieces = _pieces(style, unit, font.toString(), tuple(lines))
    if not pieces:
        return
    ranks, size, shadow = _ranks(len(pieces), style.order), style.size * unit, style.size * unit * 0.05
    ways = []
    for piece, rank in zip(pieces, ranks):
        turn, alpha, blur, gone = QTransform(), 1.0, 0.0, False
        for leaves, name, time, whole in ((False, style.appear, moment.into, style.appear_s),
                                          (True, style.vanish, moment.left, style.vanish_s)):
            if not name or time >= whole:
                continue
            if leaves:
                part = 1 - _part(rank, len(pieces), whole - time, whole, style.overlap, name == "type")
            else:
                part = _part(rank, len(pieces), time, whole, style.overlap, name == "type")
            rest = 1 - part
            alpha *= part
            gone = gone or part <= 0
            middle = piece.middle
            if name in _SLIDES:
                x, y = _SLIDES[name]
                way = -rest if leaves else rest  # goes on in the same direction
                turn *= QTransform.fromTranslate(x * way * size * style.travel / 100, y * way * size * style.travel / 100)
            elif name in ("grow", "shrink", "spin"):
                scale = 1 - rest if name != "shrink" else 1 + rest * 0.9
                around = QTransform.fromTranslate(middle.x(), middle.y())
                around.rotate(rest * (90 if leaves else -90) if name == "spin" else 0.0)
                around.scale(max(scale, 1e-3), max(scale, 1e-3))
                around.translate(-middle.x(), -middle.y())
                turn *= around
            elif name == "blur":
                blur = max(blur, rest * size * 0.14)
        ways.append((turn, alpha, blur, gone))
    if style.shadow:
        for piece, (turn, alpha, _, gone) in zip(pieces, ways):
            if not gone:
                painter.save()
                painter.setOpacity(alpha)
                painter.translate(shadow, shadow)
                painter.setTransform(turn, True)
                painter.fillPath(piece.shadow, QColor(0, 0, 0, 120))
                painter.restore()
    for piece, (turn, alpha, blur, gone) in zip(pieces, ways):
        if gone:
            continue
        painter.save()
        painter.setOpacity(alpha)
        painter.setTransform(turn, True)
        if blur > 0.4:
            _draw_blurred(painter, piece, style, unit, blur)
        else:
            _ink(painter, piece.path, style, unit)
        painter.restore()
