"""Draws the logo: assets/logo.png and assets/icon.ico, with one picture per size.
Only needed after a change here: .venv\\Scripts\\python.exe scripts\\internal\\make_icon.py"""
import struct
from pathlib import Path

from PySide6.QtCore import QBuffer, QIODevice, QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor, QFont, QFontDatabase, QGuiApplication, QImage, QLinearGradient, QPainter, QPainterPath, QPen,
    QRadialGradient, QTransform)

ASSETS = Path(__file__).resolve().parents[2] / "assets"
SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)
TEXT = "FXE"


def letters(family: str) -> QPainterPath:
    """Around the point 0, 0, in any size."""
    font = QFont(family)
    font.setPixelSize(1000)
    font.setWeight(QFont.DemiBold)
    font.setLetterSpacing(QFont.AbsoluteSpacing, -18)
    path = QPainterPath()
    path.addText(0, 0, font, TEXT)
    box = path.boundingRect()
    return path.translated(-box.center())


def draw(size: int, family: str) -> QImage:
    image = QImage(size * 8, size * 8, QImage.Format_ARGB32_Premultiplied)
    image.fill(0)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.scale(8, 8)
    small = size <= 32
    square = QRectF(0, 0, size, size)
    shape = QPainterPath()
    shape.addRect(square)
    velvet = QLinearGradient(0, 0, 0, size)
    velvet.setColorAt(0, QColor("#4a0613"))
    velvet.setColorAt(1, QColor("#26020a"))
    painter.fillPath(shape, velvet)
    sheen = QRadialGradient(QPointF(size * 0.3, size * 0.1), size * 0.9)
    sheen.setColorAt(0, QColor(190, 25, 55, 70))
    sheen.setColorAt(1, QColor(190, 25, 55, 0))
    painter.fillPath(shape, sheen)
    line = max(1, round(size * 0.026))  # whole pixels stay sharp
    stroke = QPainterPath(shape)
    stroke.addRect(square.adjusted(line, line, -line, -line))
    painter.fillPath(stroke, QColor("#0f0104"))
    text = letters(family)
    box = text.boundingRect()
    across = size * (0.8 if small else 0.74) / box.width()
    down = across * (1.35 if size <= 24 else 1.15 if small else 1.0)  # taller, or it can't be read
    painter.translate(size / 2, size / 2)
    text = QTransform.fromScale(across, down).map(text)
    box = text.boundingRect()
    # Around the letters, with sharp corners. Half of the line is covered by them.
    painter.strokePath(text, QPen(QColor("#0f0104"), max(1.2, size * 0.028), Qt.SolidLine, Qt.FlatCap, Qt.MiterJoin))
    bright = QLinearGradient(0, box.top(), 0, box.bottom())
    bright.setColorAt(0, QColor("#ff6b78"))
    bright.setColorAt(1, QColor("#f5263f"))
    painter.fillPath(text, bright)
    painter.end()
    return image.scaled(size, size, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)


def png(image: QImage) -> bytes:
    buffer = QBuffer()
    buffer.open(QIODevice.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(buffer.data())


def main() -> None:
    app = QGuiApplication([])  # noqa: F841  fonts need it
    number = QFontDatabase.addApplicationFont(str(next((ASSETS / "fonts").glob("Montserrat*"))))
    family = QFontDatabase.applicationFontFamilies(number)[0]
    draw(1024, family).save(str(ASSETS / "logo.png"))
    pictures = [png(draw(size, family)) for size in SIZES]
    head, place = struct.pack("<HHH", 0, 1, len(SIZES)), 6 + 16 * len(SIZES)
    for size, data in zip(SIZES, pictures):
        head += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(data), place)
        place += len(data)
    (ASSETS / "icon.ico").write_bytes(head + b"".join(pictures))


if __name__ == "__main__":
    main()
