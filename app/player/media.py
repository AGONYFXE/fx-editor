"""Facts and a small picture of every imported file, read in the background."""
import logging
import os
import queue
import subprocess
import threading
from dataclasses import dataclass, field
from fractions import Fraction

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QImage

from app.common.dependencies import find_ffmpeg_tool
from app.engine.model_picture import draw_model
from app.engine.models import BadModel, read_model
from app.engine.stills import read_image
from app.export.source import probe

log = logging.getLogger("media")

VIDEOS = (".mp4", ".mkv", ".mov", ".avi", ".webm", ".wmv", ".flv", ".m4v", ".mpg", ".mpeg", ".ts", ".mts", ".m2ts",
          ".3gp", ".gif")
IMAGES = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff", ".tga", ".jfif", ".ico", ".svg")
AUDIO = (".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg", ".opus", ".wma", ".aif", ".aiff")
MODELS = (".glb", ".gltf", ".obj")
MEDIA = VIDEOS + IMAGES + AUDIO + MODELS
STANDARD_RATES = (23.976, 24.0, 25.0, 29.97, 30.0, 48.0, 50.0, 59.94, 60.0, 100.0, 119.88, 120.0, 144.0, 240.0)
PICTURE = "scale=w='max(2,min(320,180*dar))':h='max(2,min(180,320/dar))',setsar=1"


@dataclass
class MediaInfo:
    path: str
    kind: str = "video"  # video, image, audio or model
    duration: float = 0.0
    width: int = 0
    height: int = 0
    rate: float = 0.0
    codec: str = ""
    audio: str = ""
    size: int = 0
    problem: str = ""
    sides: tuple[float, float, float] = (0.0, 0.0, 0.0)  # of a model
    corners: int = 0
    picture: QImage | None = field(default=None, compare=False)


def _number(text: str | None) -> float:
    try:
        return float(Fraction((text or "0").replace(":", "/")))
    except (ValueError, ZeroDivisionError):
        return 0.0


def usual_rate(rate: float) -> float:
    """Recordings often are a tiny bit off."""
    nearest = min(STANDARD_RATES, key=lambda usual: abs(usual - rate))
    if abs(nearest - rate) < 0.01:
        return nearest
    return float(round(rate)) if rate >= 1 else 30.0


def _read_image(path: str) -> MediaInfo:
    image = read_image(path)
    info = MediaInfo(path, "image", width=image.width(), height=image.height(), size=os.path.getsize(path))
    info.codec = os.path.splitext(path)[1][1:].upper()
    info.picture = image.scaled(320, 180, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    return info


def _read_model(path: str) -> MediaInfo:
    model = read_model(path)
    info = MediaInfo(path, "model", size=os.path.getsize(path), codec=os.path.splitext(path)[1][1:].upper(), sides=model.size,
                     corners=sum(len(part.faces) for part in model.parts))
    info.picture = draw_model(model)
    return info


def read_info(path: str) -> MediaInfo:
    if path.lower().endswith((*MODELS, ".fbx")):
        return _read_model(path)
    if path.lower().endswith(IMAGES):
        return _read_image(path)
    info = MediaInfo(path, size=os.path.getsize(path))
    data = probe("-show_entries", "stream=codec_type,codec_name,width,height,avg_frame_rate,r_frame_rate,channels"
                 ",sample_rate,sample_aspect_ratio"
                 ":stream_side_data=rotation:stream_disposition=attached_pic:format=duration", path)
    streams = data.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"
                  and not s.get("disposition", {}).get("attached_pic")), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    info.duration = float(data.get("format", {}).get("duration") or 0)
    if video is None and audio is None:
        raise RuntimeError("No video or sound in this file")
    if audio:
        channels = {1: "mono", 2: "stereo"}.get(audio.get("channels"), f"{audio.get('channels', '?')} channels")
        info.audio = f"{audio.get('codec_name', '').upper()}, {channels}, {int(audio.get('sample_rate') or 0) / 1000:g} kHz"
    if video is None:
        info.kind, info.codec = "audio", audio.get("codec_name", "").upper()
    else:
        info.width, info.height = video.get("width", 0), video.get("height", 0)
        info.width = round(info.width * (_number(video.get("sample_aspect_ratio")) or 1.0))
        turned = next((int(d["rotation"]) for d in video.get("side_data_list", []) if "rotation" in d), 0)
        if turned % 180:
            info.width, info.height = info.height, info.width
        info.rate = _number(video.get("avg_frame_rate")) or _number(video.get("r_frame_rate"))
        info.codec = video.get("codec_name", "").upper()
        if info.duration < 0.15 and not audio and path.lower().endswith(".gif"):
            return _read_image(path)
    if info.duration <= 0:
        raise RuntimeError("The length of this file is unknown")
    return info


def read_picture(path: str, duration: float) -> QImage | None:
    result = subprocess.run(
        [str(find_ffmpeg_tool("ffmpeg")), "-nostdin", "-loglevel", "error", "-ss", f"{duration * 0.1:.3f}", "-i", path,
         "-map", "0:v:0", "-frames:v", "1", "-vf", PICTURE, "-c:v", "bmp", "-f", "image2pipe", "-"],
        stdin=subprocess.DEVNULL, capture_output=True, timeout=20,
        creationflags=subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS)
    image = QImage.fromData(result.stdout) if result.stdout else QImage()
    return None if image.isNull() else image


class MediaReader(QObject):
    ready = Signal(object)  # MediaInfo

    def __init__(self, parent=None):
        super().__init__(parent)
        self._paths: queue.Queue[str | None] = queue.Queue()
        self._closing = False
        threading.Thread(target=self._run, name="media-info", daemon=True).start()

    def add(self, path: str) -> None:
        self._paths.put(path)

    def close(self) -> None:
        self._closing = True
        self._paths.put(None)

    def _run(self) -> None:
        while (path := self._paths.get()) is not None and not self._closing:
            try:
                info = read_info(path)
                if info.kind == "video":
                    info.picture = read_picture(path, info.duration)
            except BadModel as error:
                log.warning("Could not read %s: %s", path, error)
                info = MediaInfo(path, problem=str(error))
            except Exception as error:  # whatever is wrong with one file, the list goes on
                log.warning("Could not read %s: %s", path, error)
                info = MediaInfo(path, problem="This file could not be read")
            if self._closing:
                return
            self.ready.emit(info)
