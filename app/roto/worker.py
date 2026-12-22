"""The thread that the AI of the Roto Brush works on. One thing at a time:
completing a stroke, or following the subject through a clip."""
import logging
import queue
import threading
import time
from dataclasses import dataclass

import numpy as np
from PySide6.QtCore import QObject, Signal

from app.engine.decoder import Picture, VideoReader
from app.engine.stills import picture_from, read_image
from app.project.model import Layer
from app.roto.brain import Brain
from app.roto.model import BY_HAND, FOLLOWED, TOUCHED, Masks, mask_size
from app.roto.select import Follower, Stroke, rgb_of, select, touched
from app.roto.store import MaskStore

log = logging.getLogger("roto")

_MEMORY = 400 * 1024 ** 2  # for pictures, when going backward
_STRETCH_S = 2.0


@dataclass
class StrokeTask:
    layer: Layer
    time: float  # source time
    picture: Picture | None  # the one on the screen, if it is an untouched one of the file
    strokes: list[Stroke]
    old: str  # the mask before, if any
    touch: str = ""  # painted as it is, without the AI: the mark it gets


class FollowTask:
    """`masks` holds what there is so far, also when it was stopped."""

    def __init__(self, layer: Layer, time: float, ways: tuple[int, ...]):
        self.layer, self.time, self.ways = layer, time, ways
        self.frame = frame_of(layer)
        self.done = 0.0  # 0 to 1
        self.place: float | None = None  # source time of the newest mask
        self.lost: float | None = None  # where the subject first went out of sight
        self.began = 0.0  # by the clock, after the AI was loaded
        self.stopped = threading.Event()
        self.lock = threading.Lock()
        self.found: list[tuple[float, str, str]] = []

    @property
    def masks(self) -> Masks:
        with self.lock:
            entries = sorted(self.found)
        return Masks(tuple(time for time, _, _ in entries), tuple(name for _, name, _ in entries),
                     "".join(mark for _, _, mark in entries))

    @property
    def left_s(self) -> float | None:
        spent = time.monotonic() - self.began
        return spent * (1 - self.done) / self.done if self.began and self.done > 0.01 and spent > 1.5 else None


def frame_of(layer: Layer) -> float:
    return 1 / layer.rate if layer.rate > 0 else 1 / 30


class _Stopped(Exception):
    pass


class RotoWorker(QObject):
    stroke_done = Signal(object, float, str)  # the task, the frame's own time, the new mask
    follow_done = Signal(object)
    failed = Signal(object, str)
    loading = Signal(bool)

    def __init__(self, store: MaskStore, parent=None):
        super().__init__(parent)
        self._store = store
        self._tasks: queue.Queue = queue.Queue()
        self._thread: threading.Thread | None = None
        self._brain: Brain | None = None
        self._reader: tuple[str, VideoReader] | None = None
        self._closing = False

    @property
    def loaded(self) -> bool:
        return self._brain is not None

    def add(self, task) -> None:
        self._tasks.put(task)
        if not self._thread:
            self._thread = threading.Thread(target=self._run, name="roto", daemon=True)
            self._thread.start()

    def release(self) -> None:
        """Frees the memory of the graphics card, after what is still to do."""
        if self._thread:
            self._tasks.put("release")

    def close(self, seconds: float = 5.0) -> None:
        self._closing = True
        if self._thread:
            self._tasks.put(None)
            self._thread.join(seconds)

    # --- background thread ---

    def _tell(self, signal, *values) -> None:
        try:
            signal.emit(*values)
        except RuntimeError:
            pass  # the app was closed meanwhile

    def _run(self) -> None:
        while True:
            task = self._tasks.get()
            if task is None or self._closing:
                break
            if task == "release":
                self._brain = None
                self._forget_reader()
                continue
            try:
                if not self._brain:
                    self._tell(self.loading, True)
                    try:
                        self._brain = Brain()
                    finally:
                        self._tell(self.loading, False)
                if isinstance(task, StrokeTask):
                    self._stroke(task)
                else:
                    self._follow(task)
            except Exception as error:
                log.exception("The Roto Brush stopped")
                self._tell(self.failed, task, str(error) or type(error).__name__)
        self._forget_reader()
        self._brain = None

    def _forget_reader(self) -> None:
        reader, self._reader = self._reader, None
        if reader:
            reader[1].close()

    def _open(self, path: str) -> VideoReader:
        if not self._reader or self._reader[0] != path:
            self._forget_reader()
            self._reader = path, VideoReader(path)
        return self._reader[1]

    def _frame_at(self, layer: Layer, moment: float) -> Picture:
        """The picture that is shown at a moment."""
        if layer.kind == "image":
            return picture_from(read_image(layer.path))._replace(time=0.0)
        frame = frame_of(layer)
        reader = self._open(layer.path)
        picture = following = reader.land(moment, frame / 4)
        while following and following.time <= moment + frame * 0.3:
            picture, following = following, reader.read()
        if not picture:
            raise RuntimeError("This frame could not be read")
        return picture

    def _stroke(self, task: StrokeTask) -> None:
        picture = task.picture or self._frame_at(task.layer, task.time)
        old = self._store.load(task.old) if task.old else None
        if task.touch:
            mask = touched(empty_mask(task.layer) if old is None else old, task.strokes[-1])
            self._tell(self.stroke_done, task, float(picture.time), self._store.add(mask))
            return
        mask = select(self._brain, rgb_of(picture), mask_size(task.layer.width, task.layer.height), task.strokes, old)
        self._tell(self.stroke_done, task, float(picture.time), self._store.add(mask))

    def _follow(self, task: FollowTask) -> None:
        task.began = time.monotonic()
        try:
            masks, layer = task.layer.roto.masks, task.layer
            begin = masks.times[masks.here(task.time, task.frame)]
            lengths = [max(layer.footage[1] - begin if way > 0 else begin - layer.footage[0], task.frame) for way in task.ways]
            done = 0.0
            for way, length in zip(task.ways, lengths):
                share = length / sum(lengths)
                self._one_way(task, way, begin, done, share)
                done += share
        except _Stopped:
            pass
        self._tell(self.follow_done, task)

    def _one_way(self, task: FollowTask, way: int, begin: float, done: float, share: float) -> None:
        layer, frame, known = task.layer, task.frame, task.layer.roto.masks
        follower = Follower(self._brain, mask_size(layer.width, layer.height))
        goal = layer.footage[1] if way > 0 else layer.footage[0]
        started = False
        for picture in self._pictures(task, begin, way):
            if task.stopped.is_set() or self._closing:
                raise _Stopped
            index = known.pair(picture.time, frame)
            index = index[0] if index and index[2] == 0 and abs(known.times[index[0]] - picture.time) < frame * 0.3 else -1
            mark = known.marks[index] if index >= 0 else FOLLOWED
            rgb = rgb_of(picture)
            if not started or mark == BY_HAND:
                mask = self._store.load(known.ids[index]) if index >= 0 else None
                if mask is None:
                    if not started:
                        raise RuntimeError("The mask of this frame is missing")
                elif started and self._reaches(known, index, way, frame):
                    break  # from here on it was already followed from that correction
                else:
                    follower.begin(rgb, mask)
                    started = True
                    self._report(task, picture.time, done, share, begin, goal)
                    continue
            mask, seen = follower.step(rgb)
            if not seen and task.lost is None:
                task.lost = picture.time
            if mark != TOUCHED:
                name = self._store.add(mask)
                with task.lock:
                    task.found.append((float(picture.time), name, FOLLOWED))
            self._report(task, picture.time, done, share, begin, goal)

    @staticmethod
    def _reaches(known: Masks, index: int, way: int, frame: float) -> bool:
        """Has the frame beyond a correction been followed from it already?"""
        return 0 <= index + way < len(known.times) and abs(known.times[index + way] - known.times[index]) < 4 * frame

    @staticmethod
    def _report(task: FollowTask, moment: float, done: float, share: float, begin: float, goal: float) -> None:
        task.done = done + min(abs(moment - begin) / max(abs(goal - begin), task.frame), 1.0) * share
        task.place = moment

    def _pictures(self, task: FollowTask, begin: float, way: int):
        """From a frame on to the end of the clip. Videos only play forward, so
        the way back goes in small stretches."""
        layer, frame = task.layer, task.frame
        reader = self._open(layer.path)
        if way > 0:
            picture = reader.land(begin, frame / 4)
            while picture and picture.time < layer.footage[1] - frame / 4:
                if picture.time >= begin - frame * 0.3:
                    yield picture
                elif task.stopped.is_set():
                    raise _Stopped
                picture = reader.read()
            return
        size = max(layer.width * layer.height, 1) * 1.5
        stretch = max(4, min(_STRETCH_S / frame, _MEMORY / size)) * frame
        end, limit = begin, begin + frame * 0.3
        while end > layer.footage[0] - frame / 4:
            low = end - stretch
            picture = reader.land(max(low, 0.0), frame / 4)
            kept: list[Picture] = []
            while picture and picture.time <= limit:
                if picture.time > low:
                    kept.append(picture)
                picture = reader.read()
                if task.stopped.is_set() or self._closing:
                    raise _Stopped
            for picture in reversed(kept):
                if picture.time <= layer.footage[0] - frame * 0.98:
                    return  # the frame that is shown at the cut still counts
                yield picture
            limit = (kept[0].time if kept else low) - frame / 4
            end = min(low, limit)


def empty_mask(layer: Layer) -> np.ndarray:
    width, height = mask_size(layer.width, layer.height)
    return np.zeros((height, width), np.uint8)
