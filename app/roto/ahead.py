"""Finishes the edges of whole clips ahead of time, while nothing else needs
them: from the playhead on, then what comes before it. They stay in memory as
far as there is room, and in the disk cache."""
import ctypes
import logging
import threading
import time
from typing import Callable

from PySide6.QtCore import QObject, Signal

from app.engine.decoder import Segment
from app.project.comps import nested
from app.project.model import Layer, Project
from app.roto.shown import ShownMasks

log = logging.getLogger("roto")

_THREADS = 4
_QUIET_S = 0.35  # a slider may still be moving
_TELL_S = 0.2
_BELOW_NORMAL = -1


class EdgesAhead(QObject):
    changed = Signal()  # more is ready

    def __init__(self, shown: ShownMasks, segment_for: Callable[[Layer, float], Segment], parent=None):
        super().__init__(parent)
        self._shown, self._segment_for = shown, segment_for
        self._wake = threading.Condition()
        self._project = Project()
        self._layers: tuple[Layer, ...] = ()
        self._focus = 0.0
        self._begin = 0.0  # by the clock
        self._round = 0  # everything from an earlier one is out of date
        self._work = iter(())
        self._done: dict[int, set[int]] = {}  # frames of the project, by layer
        self._told = 0.0
        self._closing = False
        self._threads = [threading.Thread(target=self._run, name="edges-ahead", daemon=True) for _ in range(_THREADS)]
        for thread in self._threads:
            thread.start()

    # --- called by the window ---

    def update(self, project: Project, focus: float, again: bool = False) -> None:
        """`again`: the pictures or the cache changed, not the project."""
        layers = tuple(layer for layer in nested(project, True) if layer.cut_out and layer.kind == "video" and layer.visible)
        with self._wake:
            if layers == self._layers and project.rate == self._project.rate and not again:
                return
            self._layers, self._project, self._focus = layers, project, focus
            self._round += 1
            self._shown.new_round()
            self._done = {layer.id: set() for layer in layers}
            self._work = self._plan(self._round)
            self._begin = time.monotonic() + _QUIET_S
            self._wake.notify_all()
        self.changed.emit()

    def ranges(self) -> list[tuple[float, float]]:
        """What is ready, in project time. Clips with Optical Flow show the progress of that."""
        result: list[tuple[float, float]] = []
        with self._wake:
            frame = self._project.frame
            for layer in self._layers:
                if layer.flow or not self._project.layer(layer.id) or not self._shown.has_edges(layer):
                    continue
                before = None
                for number in sorted(self._done[layer.id]):
                    if before == number - 1:
                        result[-1] = result[-1][0], (number + 1) * frame
                    else:
                        result.append((number * frame, (number + 1) * frame))
                    before = number
        return result

    @property
    def busy(self) -> bool:
        """The other caches wait until it is done."""
        with self._wake:
            return bool(self._layers) and sum(map(len, self._done.values())) < self._count()

    def rest(self) -> None:
        """Someone is working. It goes on a moment later."""
        with self._wake:
            self._begin = time.monotonic() + _QUIET_S

    def close(self) -> None:
        with self._wake:
            self._closing = True
            self._wake.notify_all()
        for thread in self._threads:
            thread.join(2)

    # --- background threads ---

    def _plan(self, number: int):
        """Frames in the order they are wanted."""
        frame = self._project.frame
        for layer in self._layers:
            first, last = round(layer.start / frame), round(layer.end / frame)
            middle = min(max(round(self._focus / frame), first), last)
            for place in (*range(middle, last), *range(first, middle)):
                yield number, layer, place

    def _run(self) -> None:
        try:  # playing comes first
            kernel = ctypes.windll.kernel32
            kernel.SetThreadPriority(ctypes.c_void_p(kernel.GetCurrentThread()), _BELOW_NORMAL)
        except (AttributeError, OSError):
            pass
        while True:
            with self._wake:
                while True:
                    if self._closing:
                        return
                    rest = self._begin - time.monotonic()
                    task = next(self._work, None) if rest <= 0 else None
                    if task:
                        break
                    self._wake.wait(rest if rest > 0 else None)
            number, layer, place = task
            try:
                seconds = place * self._project.frame
                moment = self._picture_time(layer, layer.footage_at(seconds))
                self._shown.finish(layer.at(seconds), moment)
            except Exception:
                log.exception("An edge could not be finished ahead of time")
            with self._wake:
                if number != self._round or self._closing:
                    continue
                self._done[layer.id].add(place)
                now = time.monotonic()
                tell = now - self._told > _TELL_S or sum(map(len, self._done.values())) >= self._count()
                if tell:
                    self._told = now
            if tell:
                try:
                    self.changed.emit()
                except RuntimeError:
                    return  # the app was closed meanwhile

    def _count(self) -> int:
        frame = self._project.frame
        return sum(round(layer.end / frame) - round(layer.start / frame) for layer in self._layers)

    def _picture_time(self, layer: Layer, moment: float) -> float:
        """Of the picture that is going to be shown then."""
        segment = self._segment_for(layer, moment)
        if segment.rate <= 0:  # the file itself: its masks know the times of its frames
            masks = self._shown.masks_of(layer)
            index = masks.here(moment, 1 / layer.rate if layer.rate > 0 else 1 / 30)
            return masks.times[index] if index >= 0 else moment
        slack = min(0.25 / segment.rate, 0.01)
        return segment.offset + int((moment - segment.offset + slack) * segment.rate) / segment.rate
