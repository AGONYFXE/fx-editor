"""What the editor tests share: videos that say which frame they show, and the
real window."""
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

DATA = tempfile.mkdtemp(prefix="videoplayer_test_")
os.environ["VIDEOPLAYER_DATA"] = DATA

import numpy as np
from PySide6.QtCore import QCoreApplication, QEventLoop, QPointF, Qt, QTimer
from PySide6.QtGui import QColor, QImage, QPainter, QShortcut, QSurfaceFormat
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

if not QApplication.instance():
    from app.ui.video_area import gl_format
    QCoreApplication.setAttribute(Qt.AA_ShareOpenGLContexts)
    QSurfaceFormat.setDefaultFormat(gl_format())
    QApplication([])

from app.common.dependencies import find_ffmpeg_tool

FOLDER = Path(DATA)
FFMPEG = str(find_ffmpeg_tool("ffmpeg"))
BITS = 10


def ffmpeg(*args, data: bytes | None = None) -> bytes:
    result = subprocess.run([FFMPEG, "-y", "-loglevel", "error", *map(str, args)], input=data, capture_output=True,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        raise RuntimeError(result.stderr.decode("utf-8", "replace"))
    return result.stdout


def counter(name: str, frames: int = 180, rate: int = 30, size=(640, 360), color=(60, 60, 60), tone: int = 440,
            sound: bool = True) -> str:
    """Every frame shows its number as a row of black and white boxes."""
    path = FOLDER / name
    if path.exists():
        return str(path)
    width, height = size
    box = width // BITS
    data = bytearray()
    for number in range(frames):
        frame = np.empty((height, width, 3), np.uint8)
        frame[:] = color
        for bit in range(BITS):
            frame[:height // 3, bit * box:(bit + 1) * box] = 235 if number >> bit & 1 else 16
        data += frame.tobytes()
    audio = ["-f", "lavfi", "-i", f"sine={tone}:r=48000:d={frames / rate}"] if sound else []
    ffmpeg("-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{width}x{height}", "-r", rate, "-i", "pipe:0", *audio,
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "12", "-g", "60", "-pix_fmt", "yuv420p", "-vf",
           "scale=out_color_matrix=bt709:out_range=tv", "-colorspace", "bt709", "-color_range", "tv", path,
           data=bytes(data))
    return str(path)


def number_in(picture: np.ndarray) -> int:
    """The number in a picture of rows, columns and brightness or RGB."""
    if picture.ndim == 3:
        picture = picture[..., :3].mean(-1)
    height, width = picture.shape
    row = picture[round(height / 6)]
    return sum((row[round((bit + 0.5) * width / BITS)] > 125) << bit for bit in range(BITS))


def picture_file(name: str = "logo.png", size: int = 200, color: str = "#e04060") -> str:
    path = FOLDER / name
    image = QImage(size, size, QImage.Format_ARGB32)
    image.fill(0)
    painter = QPainter(image)
    painter.fillRect(size // 4, size // 4, size // 2, size // 2, QColor(color))
    painter.end()
    image.save(str(path))
    return str(path)


def song(name: str = "song.mp3", tone: int = 880, seconds: float = 4) -> str:
    path = FOLDER / name
    if not path.exists():
        ffmpeg("-f", "lavfi", "-i", f"sine={tone}:r=48000:d={seconds}", path)
    return str(path)


def frames_of(path: str, width: int, height: int) -> np.ndarray:
    data = ffmpeg("-i", path, "-map", "0:v:0", "-fps_mode", "passthrough", "-vf",
                  f"scale={width}:{height}:in_color_matrix=bt709,format=rgb24", "-f", "rawvideo", "pipe:1")
    return np.frombuffer(data, np.uint8).reshape(-1, height, width, 3)


def sound_of(path: str) -> np.ndarray:
    data = ffmpeg("-i", path, "-map", "0:a:0", "-ac", "1", "-ar", "48000", "-f", "s16le", "pipe:1")
    return np.frombuffer(data, np.int16).astype(np.float32) / 32768


def loudness(sound: np.ndarray, tone: float, start: float, end: float) -> float:
    """How strong one tone is in a stretch of sound."""
    part = sound[int(start * 48000):int(end * 48000)]
    wave = np.exp(-2j * np.pi * tone * np.arange(len(part)) / 48000)
    return float(abs((part * wave).mean()) * 2)


def wait(ms: int) -> None:
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def until(test, what: str, seconds: float = 20) -> None:
    end = time.monotonic() + seconds
    while not test():
        if time.monotonic() > end:
            raise AssertionError(f"Did not happen in {seconds} s: {what}")
        wait(15)


def press(window, key: str) -> None:
    """Uses the shortcut with this key. There has to be exactly one."""
    from PySide6.QtGui import QAction, QKeySequence
    wanted = QKeySequence(key)
    found = [s.activated for s in window.findChildren(QShortcut) if s.key() == wanted and s.isEnabled()]
    found += [a.triggered for a in window.findChildren(QAction) if a.shortcut() == wanted and a.isEnabled()]
    assert len(found) == 1, f"{key}: {len(found)}"
    found[0].emit()


def drag(widget, start: QPointF, end: QPointF, modifiers=Qt.NoModifier, steps: int = 6, release: bool = True) -> None:
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QMouseEvent

    def send(kind, place, button, buttons):
        place = QPointF(place)
        event = QMouseEvent(kind, place, QPointF(widget.mapToGlobal(place)), button, buttons, modifiers)
        QApplication.sendEvent(widget, event)

    send(QEvent.MouseMove, start, Qt.NoButton, Qt.NoButton)
    send(QEvent.MouseButtonPress, start, Qt.LeftButton, Qt.LeftButton)
    for step in range(1, steps + 1):
        send(QEvent.MouseMove, start + (end - start) * step / steps, Qt.NoButton, Qt.LeftButton)
    if release:
        send(QEvent.MouseButtonRelease, end, Qt.LeftButton, Qt.NoButton)


def click(widget, place: QPointF, modifiers=Qt.NoModifier) -> None:
    QTest.mouseClick(widget, Qt.LeftButton, modifiers, QPointF(place).toPoint())


def clean_up() -> None:
    for _ in range(20):
        shutil.rmtree(DATA, ignore_errors=True)
        if not os.path.exists(DATA):
            return
        time.sleep(0.1)
