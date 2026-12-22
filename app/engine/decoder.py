"""Turns video files into pictures, ahead of when they are needed."""
import logging
import threading
from collections import deque
from dataclasses import dataclass
from typing import Callable, NamedTuple

import av
from av.codec.hwaccel import HWAccel

log = logging.getLogger("decoder")

AHEAD, BEHIND = 6, 6  # pictures kept on both sides of the playhead
KEPT, KEPT_BYTES = 48, 400_000_000  # the same while going backward, as videos only play forward
JUMP_S = 1.5  # further ahead than this, look for a closer keyframe
SMALL = 1280 * 720  # the processor is quick enough for these, and starts sooner
_PLANES = {"nv12": "nv12", "yuv420p": "yuv", "yuvj420p": "yuv"}
_ALPHA = ("rgba", "bgra", "argb", "abgr", "yuva", "pal8", "ya8", "gbrap", "ayuv")


class Picture(NamedTuple):
    time: float
    kind: str  # nv12, yuv or rgba
    planes: tuple  # (data, bytes in a row, rows), top row first
    width: int
    height: int
    matrix: str = "bt709"
    full: bool = False  # brightness uses all values from 0 to 255
    turn: int = 0  # quarter turns to the left that the file asks for


class Segment(NamedTuple):
    """A stretch of source time and the file its pictures come from."""
    path: str
    offset: float  # source time of the file's beginning
    begin: float
    end: float
    rate: float = 0.0  # frames per second, if the app made the file


def make_picture(frame: av.VideoFrame, time: float) -> Picture:
    name = frame.format.name
    if name not in _PLANES:
        name = "rgba" if name.startswith(_ALPHA) else "yuv420p"
        frame = frame.reformat(format=name)
    kind = _PLANES.get(name, "rgba")
    planes = tuple((plane, plane.line_size, plane.height) for plane in frame.planes)
    space = int(getattr(frame.colorspace, "value", frame.colorspace) or 0)
    matrix = {1: "bt709", 5: "bt601", 6: "bt601", 9: "bt2020", 10: "bt2020"}.get(
        space, "bt709" if max(frame.width, frame.height) >= 1280 else "bt601")
    full = name == "yuvj420p" or int(getattr(frame.color_range, "value", frame.color_range) or 0) == 2
    return Picture(time, kind, planes, frame.width, frame.height, matrix, full, round(frame.rotation / 90) % 4)


class VideoReader:
    """Reads one file from any moment on. Not for use by several threads."""

    def __init__(self, path: str, hardware: bool = True):
        self._container = av.open(path)
        try:
            self._stream = self._pick(self._container)
            size = self._stream.codec_context.width * self._stream.codec_context.height
            if hardware and size > SMALL:
                self._use_hardware(path)
            if not self._stream.codec_context.is_hwaccel:
                self._stream.codec_context.thread_type = "AUTO"
        except Exception:
            self._container.close()
            raise
        self._origin = (self._container.start_time or 0) / av.time_base
        self.frame = float(1 / self._stream.average_rate) if self._stream.average_rate else 1 / 30
        self._next_time = 0.0
        self._frames = self._decode()

    def _use_hardware(self, path: str) -> None:
        # With FFmpeg's own fallback, some formats never use the graphics card.
        container = None
        try:
            container = av.open(path, hwaccel=HWAccel("d3d11va", allow_software_fallback=False))
            stream = self._pick(container)
            next(container.decode(stream))  # only now it is certain
        except (av.error.FFmpegError, RuntimeError, NotImplementedError, StopIteration) as error:
            log.info("The processor decodes %s: %s", path, error)
            if container:
                container.close()
            return
        self._container.close()
        self._container, self._stream = container, stream
        container.seek(container.start_time or 0)

    @property
    def hardware(self) -> bool:
        return self._stream.codec_context.is_hwaccel

    @staticmethod
    def _pick(container):
        stream = next((s for s in container.streams.video if not int(s.disposition) & 0x400), None)  # no cover art
        if stream is None:
            raise ValueError("No video in this file")
        return stream

    def _decode(self):
        for packet in self._container.demux(self._stream):
            try:
                yield from packet.decode()
            except av.error.InvalidDataError as error:  # a damaged spot; go on after it
                log.debug("Skipped a damaged packet: %s", error)

    def seek(self, seconds: float, back: float = 0.0) -> None:
        """Continues at the last keyframe before that moment, or before an
        even earlier one: that many seconds back."""
        target = int((max(seconds, 0.0) - back + self._origin) / self._stream.time_base)
        try:
            self._container.seek(target, stream=self._stream, backward=True)
        except av.error.FFmpegError:
            self._container.seek(int(self._origin * av.time_base))
        self._frames = self._decode()
        self._next_time = max(seconds, 0.0)

    def read(self) -> Picture | None:
        """The next picture, or None at the end."""
        frame = next(self._frames, None)
        if frame is None:
            return None
        time = frame.time - self._origin if frame.time is not None else self._next_time
        self._next_time = time + self.frame
        return make_picture(frame, time)

    def land(self, place: float, tolerance: float) -> Picture | None:
        """Goes to a moment and returns the first picture from there. Some files
        (.ts above all) land after the wanted moment, or after the keyframe so
        that nothing can be decoded; then look further and further back."""
        self.seek(place)
        picture = self.read()
        for back in (1.0, 4.0, 13.0, 40.0, place + 10.0):
            if picture and (picture.time <= place + tolerance or place < 0.1 and picture.time < 0.1):
                break
            self.seek(place, back)
            picture = self.read()
            if picture and back > place + 1:
                break  # that was the beginning of the file
        return picture

    def close(self) -> None:
        self._frames = None
        self._container.close()


@dataclass
class _Wish:
    time: float = 0.0
    playing: bool = False


class LayerSource:
    """The pictures of one clip. A thread keeps the ones around the wanted
    moment ready. `segment_at(source_time)` says which file to use where, so
    that Optical Flow can step in for parts of the clip."""

    def __init__(self, segment_at: Callable[[float], Segment], on_ready: Callable[[], None] = lambda: None,
                 hardware: bool = True):
        self._segment_at = segment_at
        self._on_ready = on_ready
        self._hardware = hardware
        self._lock = threading.Condition()
        self._wish = _Wish()
        self._pictures: deque[Picture] = deque()
        self._shown: Picture | None = None
        self._back = False  # the wishes go backward
        self._ended = False  # nothing comes after the last picture
        self._stale = False  # segment_at may give other answers now
        self._closing = False
        self.problem = ""
        self._tolerance = 0.004
        self._thread = threading.Thread(target=self._run, name="decoder", daemon=True)
        self._thread.start()

    # --- for the player ---

    def want(self, seconds: float, playing: bool) -> None:
        with self._lock:
            if (seconds, playing) != (self._wish.time, self._wish.playing):
                if seconds != self._wish.time:
                    self._back = 0 < self._wish.time - seconds < JUMP_S
                self._wish = _Wish(seconds, playing)
                self._lock.notify_all()

    def get(self, seconds: float) -> Picture | None:
        """The picture for a moment, or the closest earlier one so far."""
        with self._lock:
            found = self._find(seconds)
            if found:
                self._shown = found
            return self._shown or (self._pictures[0] if self._pictures else None)

    def soon(self, seconds: float) -> Picture | None:
        """The picture for a later moment, if it is there already."""
        with self._lock:
            return self._find(seconds) if self._covers(seconds) else None

    def ready(self, seconds: float) -> bool:
        with self._lock:
            return self._covers(seconds)

    def wait(self, seconds: float, timeout: float = 30.0) -> Picture | None:
        """For exports: waits until the exact picture is there."""
        self.want(seconds, True)
        with self._lock:
            if not self._lock.wait_for(lambda: self._covers(seconds) or self.problem or self._closing, timeout):
                raise TimeoutError("The video could not be read in time")
            if self.problem:
                raise RuntimeError(self.problem)
            return self._find(seconds) or (self._pictures[0] if self._pictures else None)

    def refresh(self) -> None:
        with self._lock:
            self._stale = True
            self._lock.notify_all()

    def close(self) -> None:
        """Doesn't wait for the thread, which may be in the middle of a picture."""
        with self._lock:
            self._closing = True
            self._lock.notify_all()

    def join(self, seconds: float) -> None:
        self._thread.join(seconds)

    # --- with the lock held ---

    def _find(self, seconds: float) -> Picture | None:
        return next((p for p in reversed(self._pictures) if p.time <= seconds + self._tolerance), None)

    def _covers(self, seconds: float) -> bool:
        pictures = self._pictures
        if not pictures:
            return False
        if pictures[-1].time <= seconds + self._tolerance:
            return self._ended
        return pictures[0].time <= seconds + self._tolerance or pictures[0].time < 0.1

    def _busy(self) -> bool:
        """Is there something to decode?"""
        if self._stale or not self._pictures and not self._ended:
            return True
        wish = self._wish
        if not self._pictures:
            return False
        if wish.time < self._pictures[0].time - self._tolerance and self._pictures[0].time >= 0.1:
            return True
        if self._ended:
            return False
        after = sum(p.time > wish.time + self._tolerance for p in self._pictures)
        return after < (AHEAD if wish.playing else 1)

    # --- background thread ---

    def _run(self) -> None:
        reader: VideoReader | None = None
        segment: Segment | None = None
        position = 0.0
        sought = 0.0  # jumping again only helps when the wish is well past this
        try:
            while True:
                with self._lock:
                    while not self._closing and not self._busy():
                        self._lock.wait()
                    if self._closing:
                        return
                    wish = self._wish
                    stale, self._stale = self._stale, False
                    first = self._pictures[0].time if self._pictures else None
                    begin = reader is None or first is None and self._ended
                    if first is not None and (wish.time < first - self._tolerance and first >= 0.1
                                              or wish.time > max(position, sought) + JUMP_S):
                        begin = True
                if stale and segment:
                    place = position if wish.playing and not begin else wish.time
                    if self._segment_at(place).path != segment.path:
                        begin = True
                if begin:
                    segment, reader = self._open(self._segment_at(wish.time), segment, reader)
                    picture = reader.land(max(wish.time - segment.offset, 0.0), self._tolerance)
                    # Landed no further than before: decoding on is the only way.
                    useless = picture is None or picture.time + segment.offset <= position
                    sought = wish.time + (5 * JUMP_S if useless and wish.time > position else 0)
                    with self._lock:
                        self._pictures.clear()
                        self._ended = False
                        self._tolerance = min(reader.frame / 4, 0.01)
                else:
                    picture = reader.read()
                if picture:
                    picture = picture._replace(time=picture.time + segment.offset)
                if picture is None or picture.time >= segment.end - 0.001:
                    following = self._segment_at(segment.end + 0.001) if segment.end < float("inf") else None
                    if following and following.begin >= segment.end - 0.002 and following != segment:
                        segment, reader = self._open(following, segment, reader)
                        reader.seek(segment.begin - segment.offset)
                        position = segment.begin
                        continue
                    if picture is None:
                        with self._lock:
                            self._ended = True
                            self._lock.notify_all()
                        self._on_ready()
                        continue
                if picture.time < segment.begin - 0.001 and segment.begin > 0:
                    continue  # from before this piece took over
                position = picture.time
                with self._lock:
                    covered = self._covers(self._wish.time)
                    self._pictures.append(picture)
                    old = sum(p.time <= self._wish.time + self._tolerance for p in self._pictures) - 1
                    behind = BEHIND if not self._back else max(
                        BEHIND, min(KEPT, KEPT_BYTES // (picture.width * picture.height * (4 if picture.kind == "rgba" else 1.5) + 1)))
                    for _ in range(int(old - behind)):
                        self._pictures.popleft()
                    fresh = not covered and self._covers(self._wish.time)
                    self._lock.notify_all()
                if fresh:
                    self._on_ready()
        except Exception as error:
            log.warning("Reading pictures stopped: %s", error)
            with self._lock:
                self.problem = str(error) or type(error).__name__
                self._lock.notify_all()
        finally:
            if reader:
                reader.close()

    def _open(self, new: Segment, old: Segment | None, reader: VideoReader | None):
        if reader and old and old.path == new.path:
            return new, reader
        if reader:
            reader.close()
        return new, VideoReader(new.path, self._hardware)
