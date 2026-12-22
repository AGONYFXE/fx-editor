"""Pictures that don't move: image files and text."""
import logging
import threading
from functools import lru_cache
from typing import Callable

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import (
    QColor, QFont, QFontDatabase, QFontMetricsF, QImage, QImageReader, QPainter, QPainterPath, QPen)

from app.common.paths import app_root
from app.engine.decoder import Picture
from app.engine.text_motion import Moment, draw_pieces, moment_of, reach
from app.project.model import Layer, TextStyle

log = logging.getLogger("stills")

LARGEST = 8192  # pixels on the longest side
MAX_LINES = 200


def picture_from(image: QImage) -> Picture:
    image = image.convertToFormat(QImage.Format_RGBA8888)
    data = bytes(image.constBits())
    return Picture(0.0, "rgba", ((data, image.bytesPerLine(), image.height()),), image.width(), image.height())


def read_image(path: str) -> QImage:
    QImageReader.setAllocationLimit(1024)  # MB
    reader = QImageReader(path)
    reader.setDecideFormatFromContent(True)
    reader.setAutoTransform(True)  # photos taken on their side
    size = reader.size()
    if max(size.width(), size.height()) > LARGEST:
        reader.setScaledSize(size.scaled(LARGEST, LARGEST, Qt.KeepAspectRatio))
    image = reader.read()
    if image.isNull():
        raise ValueError(reader.errorString())
    return image


# --- text ---

@lru_cache(1)
def load_fonts() -> tuple[str, ...]:
    """Registers the fonts that come with the app and returns their names."""
    names = set()
    for file in sorted((app_root() / "assets" / "fonts").glob("*.ttf")):
        number = QFontDatabase.addApplicationFont(str(file))
        if number < 0:
            log.warning("Font could not be loaded: %s", file.name)
        names.update(QFontDatabase.applicationFontFamilies(number)[:1])
    return tuple(sorted(names, key=str.lower))


def make_font(style: TextStyle, size: float) -> QFont:
    font = QFont(style.font)
    font.setPixelSize(max(1, round(size)))
    font.setWeight(QFont.Bold if style.bold else QFont.Normal)
    font.setItalic(style.italic)
    font.setLetterSpacing(QFont.PercentageSpacing, 100 + style.spacing)
    font.setHintingPreference(QFont.PreferNoHinting)
    return font


def _layout(style: TextStyle, detail: float):
    """The outline of the text, and the size of the picture it needs. Also
    its font and where its lines begin, for text that moves in pieces."""
    size = min(style.size * detail, 2000)
    detail = size / style.size
    font = make_font(style, size)
    metrics = QFontMetricsF(font)
    lines = (style.text or " ").split("\n")[:MAX_LINES]
    widths = [metrics.horizontalAdvance(line) for line in lines]
    widest = max(widths)
    path = QPainterPath()
    path.setFillRule(Qt.WindingFill)
    places = []
    for number, (line, width) in enumerate(zip(lines, widths)):
        x = {"left": 0.0, "right": widest - width}.get(style.align, (widest - width) / 2)
        places.append((x, metrics.ascent() + number * metrics.height() * style.leading, line))
        path.addText(QPointF(*places[-1][:2]), font, line)
    # The same box for every text of as many lines, so typing doesn't make it
    # jump; larger only if letters stick out.
    edge = style.outline * detail + (size * 0.12 if style.shadow else 0) + size * (0.08 + reach(style))
    height = metrics.height() * (1 + (len(lines) - 1) * style.leading)
    box = path.boundingRect()
    left, top = min(0.0, box.left()) - edge, min(0.0, box.top()) - edge
    right, bottom = max(widest, box.right()) + edge, max(height, box.bottom()) + edge
    # Equal on both sides, so that the text's middle stays the layer's middle.
    side, over = max(-left, right - widest), max(-top, bottom - height)
    return path, detail, QPointF(side, over), widest + 2 * side, height + 2 * over, font, places


def text_size(style: TextStyle) -> tuple[int, int]:
    """How large the layer is in the project."""
    width, height = _layout(style, 1.0)[3:5]
    return max(1, round(width)), max(1, round(height))


def draw_text(style: TextStyle, detail: float = 1.0, moment: Moment | None = None) -> QImage:
    """detail 2 draws it with twice as many pixels. With a moment, its pieces are coming or going."""
    width, height = text_size(style)
    detail = min(detail, LARGEST / max(width, height))
    path, detail, corner, wide, high, font, places = _layout(style, detail)
    image = QImage(max(1, round(width * detail)), max(1, round(height * detail)), QImage.Format_ARGB32_Premultiplied)
    image.fill(Qt.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.scale(image.width() / wide, image.height() / high)
    painter.translate(corner)
    if moment:
        draw_pieces(painter, style, font, places, detail, moment)
        painter.end()
        return image
    size = style.size * detail
    if style.shadow:
        painter.save()
        painter.translate(size * 0.05, size * 0.05)
        painter.setPen(QPen(QColor(0, 0, 0, 120), style.outline * detail * 2 + size * 0.02, Qt.SolidLine,
                            Qt.RoundCap, Qt.RoundJoin))
        painter.setBrush(QColor(0, 0, 0, 120))
        painter.setCompositionMode(QPainter.CompositionMode_Source)  # or the edge and the inside would add up
        painter.drawPath(path)
        painter.restore()
    if style.outline > 0:
        pen = QPen(QColor(style.outline_color), style.outline * detail * 2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        painter.strokePath(path, pen)
    painter.fillPath(path, QColor(style.color))
    painter.end()
    return image


class Stills:
    """Keeps the pictures of image and text layers. Image files are read in
    the background; `on_ready` is then called from that thread."""

    def __init__(self, on_ready: Callable[[], None] = lambda: None):
        self._on_ready = on_ready
        self._lock = threading.Lock()
        self._images: dict[str, Picture | None] = {}
        self._texts: dict[int, tuple] = {}
        self._moving: dict[int, tuple] = {}  # the last picture of a text that comes or goes

    def get(self, layer: Layer, seconds: float | None = None) -> Picture | None:
        """`seconds`: the moment of the project. Without it, text is complete."""
        if layer.kind == "text":
            # Enlarged text is drawn with more detail, in steps.
            scale = max(layer.most("scale_x"), layer.most("scale_y")) / 100 * (2 if layer.deep else 1)
            detail = 1 if scale <= 1.05 else 2 if scale <= 2 else 4
            moment = moment_of(layer, seconds)
            kept, key = self._moving if moment else self._texts, (layer.text, detail, moment)
            if layer.id not in kept or kept[layer.id][0] != key:
                kept[layer.id] = key, picture_from(draw_text(*key))
            return kept[layer.id][1]
        with self._lock:
            if layer.path in self._images:
                return self._images[layer.path]
            self._images[layer.path] = None
        threading.Thread(target=self._read, args=(layer.path,), name="image", daemon=True).start()
        return None

    def load(self, layer: Layer, seconds: float | None = None) -> Picture:
        """For exports: at once, and failing loudly."""
        if layer.kind == "text":
            return self.get(layer, seconds)
        with self._lock:
            known = self._images.get(layer.path)
        if not known:
            known = picture_from(read_image(layer.path))
            with self._lock:
                self._images[layer.path] = known
        return known

    def _read(self, path: str) -> None:
        try:
            picture = picture_from(read_image(path))
        except Exception as error:
            log.warning("Could not read %s: %s", path, error)
            return
        with self._lock:
            self._images[path] = picture
        try:
            self._on_ready()
        except RuntimeError:
            pass  # the app was closed meanwhile

    def keep_only(self, layers) -> None:
        paths, ids = {layer.path for layer in layers}, {layer.id for layer in layers}
        with self._lock:
            for path in self._images.keys() - paths:
                del self._images[path]
        for kept in (self._texts, self._moving):
            for layer_id in kept.keys() - ids:
                del kept[layer_id]
