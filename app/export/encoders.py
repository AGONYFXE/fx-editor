"""Finds out which encoders of the graphics card (NVIDIA NVENC, AMD AMF) really work on this PC."""
import logging
import re
import subprocess
import threading

from PySide6.QtCore import QObject, Signal

from app.common.dependencies import find_ffmpeg_tool
from app.export.formats import HARDWARE, SOFTWARE

log = logging.getLogger("encoders")

_known: set[str] | None = None  # those that work, once that is certain


def order(codec: str) -> list[str]:
    """Encoders to try, best first. Before the check has ended: all there are."""
    return [encoder for encoder in HARDWARE.get(codec, ()) if _known is None or encoder in _known] + [SOFTWARE[codec]]


def old_driver(text: str) -> str:
    """The NVIDIA driver that FFmpeg asks for, if the one of this PC is too old."""
    found = re.search(r"minimum required Nvidia driver for nvenc is ([\d.]+)", text, re.I)
    return found[1] if found else ""


def _works(encoder: str, problems: list[str] | None = None) -> bool:
    # Being listed by FFmpeg isn't enough; the driver has to accept it too.
    tool = find_ffmpeg_tool("ffmpeg")
    if tool is None:
        return False
    try:
        result = subprocess.run(
            [str(tool), "-nostdin", "-loglevel", "error", "-f", "lavfi",
             "-i", "color=black:s=640x360:r=30:d=0.1", "-pix_fmt", "yuv420p",
             "-c:v", encoder, "-f", "null", "-"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
            timeout=20, creationflags=subprocess.CREATE_NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        return False
    if result.returncode and problems is not None:
        problems.append(result.stderr.decode("utf-8", "replace"))
    return result.returncode == 0


class Encoders(QObject):
    ready = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._hardware: set[str] = set()
        self.driver_needed = ""  # version of the NVIDIA driver, if it has to be newer
        self._done = threading.Event()

    def start_check(self) -> None:
        threading.Thread(target=self._check, name="encoder-check", daemon=True).start()

    def _check(self) -> None:
        global _known
        problems = []
        self._hardware = _known = {encoder for pair in HARDWARE.values() for encoder in pair if _works(encoder, problems)}
        self.driver_needed = next(filter(None, map(old_driver, problems)), "")
        log.info("Working encoders of the graphics card: %s", sorted(self._hardware) or "none")
        if self.driver_needed:
            log.warning("The NVIDIA driver is too old for its encoder, %s or newer is needed", self.driver_needed)
        self._done.set()
        try:
            self.ready.emit()
        except RuntimeError:
            pass  # the app was closed meanwhile

    @property
    def checked(self) -> bool:
        return self._done.is_set()

    def choices(self, codec: str) -> list[str]:
        """Encoders to try, best first."""
        return [encoder for encoder in HARDWARE.get(codec, ()) if encoder in self._hardware] + [SOFTWARE[codec]]


def describe(encoder: str) -> str:
    if encoder == "copy":
        return "none needed (the video is copied)"
    if encoder.endswith("_amf"):
        return f"AMD graphics card ({encoder})"
    if encoder.endswith("_nvenc"):
        return f"NVIDIA graphics card ({encoder})"
    return f"processor ({encoder})"
