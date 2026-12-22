"""Tracks the targets of one clip on a background thread."""
import logging
import threading
from dataclasses import dataclass, field

import numpy as np
from PySide6.QtCore import QObject, Signal

from app.engine.decoder import Picture, VideoReader
from app.project.model import Layer, Target, Track
from app.project.motion import shown_time
from app.tracking.tracker import PLAIN, PatternTracker, gray_of

log = logging.getLogger("tracking")

MEMORY = 400 * 1024 ** 2  # for pictures, when going backward
STRETCH_S = 2.0


class _Stopped(Exception):
    pass


@dataclass
class _Run:
    """One target on its way in one direction."""
    target: Target
    begin: float  # source time
    tracker: PatternTracker | None = None
    places: list[tuple[float, float, float]] = field(default_factory=list)
    lost: bool = False


class TrackJob(QObject):
    """`found` holds the new places per target, also when it was stopped."""
    finished = Signal()

    def __init__(self, layer: Layer, targets: list[Target], seconds: float, ways: tuple[int, ...], parent=None):
        """`seconds`: the playhead, in project time. `ways`: 1 forward, -1 backward."""
        super().__init__(parent)
        self.layer = layer
        self.ways = ways
        self.frame = 1 / layer.rate if layer.rate > 0 else 1 / 30
        self.found: dict[int, Track] = {}
        self.lost: dict[int, float] = {}  # target and source time
        self.plain: set[int] = set()  # targets without anything to hold on to
        self.problem = ""
        self.done = 0.0  # 0 to 1
        self.place: float | None = None  # source time of the newest picture
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._runs = {way: [_Run(target, self._begin(target, seconds)) for target in targets] for way in ways}
        self._thread = threading.Thread(target=self._work, name="tracking", daemon=True)

    def _begin(self, target: Target, seconds: float) -> float:
        times = target.track.arrays[0]
        place = min(max(shown_time(self.layer, seconds, times), self.layer.footage[0]), self.layer.footage[1])
        # Outside of what is tracked already, its place isn't known.
        return float(min(max(place, times[0]), times[-1]))

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def join(self, seconds: float = 5.0) -> None:
        self._thread.join(seconds)

    def tracks(self) -> dict[int, Track]:
        """What there is so far."""
        with self._lock:
            result = {}
            for way, runs in self._runs.items():
                for run in runs:
                    result.setdefault(run.target.id, {}).update({time: (x, y) for time, x, y in run.places})
        return {number: Track(*map(tuple, zip(*((time, *places[time]) for time in sorted(places)))))
                for number, places in result.items() if places}

    # --- background thread ---

    def _work(self) -> None:
        reader = None
        try:
            reader = VideoReader(self.layer.path)
            for number, way in enumerate(self.ways):
                (self._forward if way > 0 else self._backward)(reader, self._runs[way], number / len(self.ways))
        except _Stopped:
            pass
        except Exception as error:
            log.exception("Tracking stopped")
            self.problem = str(error) or type(error).__name__
        finally:
            if reader:
                reader.close()
        self.found = self.tracks()
        try:
            self.finished.emit()
        except RuntimeError:
            pass  # the app was closed meanwhile

    def _forward(self, reader: VideoReader, runs: list[_Run], done: float) -> None:
        begin = min(run.begin for run in runs)
        picture = reader.land(begin, self.frame / 4)
        while picture and picture.time < self.layer.footage[1] + self.frame / 4 and not all(run.lost for run in runs):
            if picture.time >= begin - self.frame * 0.75:
                following = reader.read()
                # A clip can begin between two frames: take the frame that is shown then.
                if not (following and following.time <= begin + self.frame / 4):
                    self._look(picture, runs, 1)
                    self._report(picture.time, done, (picture.time - begin) / max(self.layer.footage[1] - begin, self.frame))
                picture = following
            else:
                picture = reader.read()
            self._check()

    def _backward(self, reader: VideoReader, runs: list[_Run], done: float) -> None:
        """Videos only play forward, so this goes back in small stretches."""
        begin = end = max(run.begin for run in runs)
        first = self.layer.footage[0]
        size = max(self.layer.width * self.layer.height, 1) * 1.5
        stretch = max(4, min(STRETCH_S / self.frame, MEMORY / size)) * self.frame
        limit = end + self.frame / 4
        while end > first - self.frame / 4 and not all(run.lost for run in runs):
            low = end - stretch
            picture = reader.land(max(low, 0.0), self.frame / 4)
            kept: list[Picture] = []
            while picture and picture.time <= limit:
                if picture.time > low:
                    kept.append(picture)
                picture = reader.read()
                self._check()
            for picture in reversed(kept):
                if picture.time <= first - self.frame * 0.98 or all(run.lost for run in runs):
                    break  # the frame that is shown at the cut still counts
                self._look(picture, runs, -1)
                self._report(picture.time, done, (begin - picture.time) / max(begin - first, self.frame))
                self._check()
            limit = (kept[0].time if kept else low) - self.frame / 4
            end = min(low, limit)

    def _look(self, picture: Picture, runs: list[_Run], way: int) -> None:
        gray = gray_of(picture)
        height, width = gray.shape
        # From pixels of the file to those of the layer, which are always square
        across, down = self.layer.width / width, self.layer.height / height
        for run in runs:
            if run.lost:
                continue
            if run.tracker is None:
                ready = picture.time >= run.begin - self.frame / 2 if way > 0 else \
                    picture.time <= run.begin + self.frame / 2
                if not ready:
                    continue
                times, x, y = run.target.track.arrays
                x, y = float(np.interp(run.begin, times, x)), float(np.interp(run.begin, times, y))
                run.tracker = PatternTracker(
                    gray, (x / self.layer.width + 0.5) * width - 0.5, (y / self.layer.height + 0.5) * height - 0.5,
                    run.target.half / max(across, down), run.target.search / max(across, down))
                if run.tracker.contrast < PLAIN:
                    self.plain.add(run.target.id)
            else:
                found = run.tracker.step(gray)
                if not found:
                    run.lost = True
                    self.lost[run.target.id] = picture.time
                    continue
                x = ((found.x + 0.5) / width - 0.5) * self.layer.width
                y = ((found.y + 0.5) / height - 0.5) * self.layer.height
            with self._lock:
                run.places.append((picture.time, round(x, 3), round(y, 3)))

    def _report(self, time: float, done: float, part: float) -> None:
        self.done = done + min(max(part, 0.0), 1.0) / len(self.ways)
        self.place = time

    def _check(self) -> None:
        if self._stop.is_set():
            raise _Stopped
