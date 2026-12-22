"""Keeps finished pictures of the project in memory, effects and all, so that
everything plays smoothly. They are made in the background while nothing else
goes on: from the playhead to the end, then what comes before it.

A picture is found by what is seen in it: the layers at that moment and their
settings. So a change only takes away the pictures it can be seen in, all other
parts of the timeline stay ready, and undo brings the old ones back."""
import ctypes
import itertools
import logging
import math
import threading
import time
from bisect import bisect_right
from collections import OrderedDict
from typing import Callable

import moderngl
import numpy as np
from PySide6.QtCore import QObject, Signal

from app.engine.compositor import Below, Compositor
from app.engine.deep import tied
from app.engine.frames import Frames
from app.engine.motion_blur import Shutter
from app.project.model import TINY, Layer, Project
from app.roto.shown import ShownMasks

log = logging.getLogger("frames")

GB = 1024 ** 3
_QUIET_S = 0.6  # a slider may still be moving
_TELL_S = 0.2
_SPARE = 2 * GB  # of the PC's memory, always left for everything else
_MOST_KNOWN = 20000


class _Memory(ctypes.Structure):
    _fields_ = [("size", ctypes.c_ulong), ("load", ctypes.c_ulong), *(
        (name, ctypes.c_ulonglong) for name in ("total", "free", "a", "b", "c", "d", "e"))]


def memory() -> tuple[int, int]:
    """Bytes of memory in this PC, and how many are free."""
    state = _Memory(size=ctypes.sizeof(_Memory))
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(state)):
        return 8 * GB, 4 * GB
    return state.total, state.free


def limit_for(wanted_gb: int) -> int:
    """0: chosen by the app."""
    total = memory()[0]
    return min(wanted_gb * GB, total * 3 // 4) if wanted_gb else min(8 * GB, total // 4)


class Plan:
    """What is seen when. Two frames with the same key look the same."""

    def __init__(self, project: Project, spans: list[int], names: list[int], flow: list, lower=frozenset(), under=()):
        self.project, self._spans, self._names = project, spans, names
        self.lower, self._under = lower, under  # the layers under the one that changes, and the looks of these alone
        self._flow = flow  # first and last frame, which files are used, and where better ones are still being made
        self.count = project.frames

    def same(self, other: "Plan") -> bool:
        return ((self.count, self._spans, self._names) == (other.count, other._spans, other._names)
                and len(self._flow) == len(other._flow)
                and all(a[:2] == b[:2] and np.array_equal(a[2], b[2]) and np.array_equal(a[3], b[3])
                        for a, b in zip(self._flow, other._flow)))

    def key(self, number: int) -> tuple | None:
        """None: this frame is going to look different soon."""
        if not 0 <= number < self.count:
            return None
        files = []
        for first, last, names, waiting in self._flow:
            if first <= number < last:
                if waiting[number - first]:
                    return None
                files.append(int(names[number - first]))
        return number, self._names[bisect_right(self._spans, number) - 1], *files


    def under(self, key: tuple) -> tuple | None:
        """The name of what the lower layers show in a frame. None: it isn't worth keeping."""
        span = bisect_right(self._spans, key[0]) - 1
        return (key[0], self._under[span], *key[2:]) if self._under and self._under[span] is not None else None


def lowest_change(old: Project, new: Project, before: int) -> int:
    """The layer that is being worked on: the lowest one that is different now."""
    known = {layer.id: layer for layer in old.layers}
    if old.open == new.open:
        if any(layer.kind in ("camera", "light") and known.get(layer.id) != layer for layer in new.layers):
            return next((layer.id for layer in reversed(new.layers) if layer.in_space), 0)  # all of them look different
        for layer in reversed(new.layers):
            if known.get(layer.id) is not layer and known.get(layer.id) != layer:
                return layer.id
    if new.layer(before):
        return before
    return next((layer.id for layer in reversed(new.layers) if layer.kind == "adjust" and layer.effects), 0)


class Planner:
    """Gives every different look of a layer a number."""

    def __init__(self, flow: Callable[[Project, Layer, np.ndarray], tuple[np.ndarray, np.ndarray]] | None):
        self._flow = flow
        self._seen: dict[int, tuple[Layer, int]] = {}  # layers never change, so the same object has the same look
        self._known: dict = {}
        self._numbers = itertools.count()

    def _number(self, thing) -> int:
        if len(self._known) > _MOST_KNOWN:
            self._known.clear()
        return self._known.setdefault(thing, next(self._numbers))

    def _look(self, project: Project, layer: Layer, seen: dict):
        entry = self._seen.get(id(layer))
        if not entry or entry[0] is not layer:
            plain = layer.change(name="", volume=100.0, audible=True, has_sound=False,
                                 moves=tuple(move for move in layer.moves if move[0] != "volume"))
            entry = layer, self._number(plain)
        seen[id(layer)] = entry
        if layer.kind != "comp":
            return entry[1]
        view = project.opened(layer.comp)
        return entry[1], self._picture(view, [one for one in view.layers if one.visible and one.has_picture], seen)

    def _picture(self, project: Project, layers: list[Layer], seen: dict) -> int:
        """The number of everything these layers show together, with those they are tied to."""
        if any(layer.in_space for layer in layers):  # the top camera that is visible counts, so all of them may
            layers = [*layers, *(one for one in project.layers if one.kind == "camera" and one.visible and one not in layers)]
        ties, waiting = {}, list(layers)
        while waiting:
            layer = waiting.pop()
            for tie in (layer.link, layer.follow):
                other = project.layer(tie.layer) if tie else None
                if other and other.id not in ties:
                    ties[other.id] = other
                    waiting.append(other)
        return self._number((project.width, project.height, project.rate,
                             tuple(self._look(project, one, seen) for one in layers),
                             tuple(self._look(project, ties[i], seen) for i in sorted(ties))))

    def plan(self, project: Project, changing: int = 0) -> Plan:
        """`changing`: the layer that is being worked on."""
        seen, places, flow = {}, [], []
        index = next((i for i, layer in enumerate(project.layers) if layer.id == changing), len(project.layers))
        # What lies in space can't be drawn in parts, as it hides and lights the rest of it.
        in_space = [i for i, layer in enumerate(project.layers) if tied(layer) and layer.visible]
        if in_space and in_space[0] <= index < in_space[-1]:
            index = in_space[-1]
        lower = frozenset(layer.id for layer in project.layers[index + 1:])
        for layer in project.layers:
            if layer.visible and layer.has_picture:
                first, last = (max(0, math.ceil((edge - TINY) * project.rate)) for edge in (layer.start, layer.end))
                if last > first:
                    places.append((layer, first, last))
                    if self._flow and (layer.flow or layer.kind == "comp"):
                        flow.append((first, last, *self._flow(project, layer, np.arange(first, last) * project.frame)))
        spans = sorted({0, *(edge for _, first, last in places for edge in (first, last))})
        names = [self._picture(project, [layer for layer, first, last in places if first <= begin < last], seen)
                 for begin in spans]
        under = []
        for begin in spans if lower else ():
            here = [layer for layer, first, last in places if first <= begin < last]
            beneath = [layer for layer in here if layer.id in lower]
            under.append(self._picture(project, beneath, seen) if beneath and len(beneath) < len(here) else None)
        self._seen = seen
        return Plan(project, spans, names, flow, lower, under)


class FrameCache(QObject):
    changed = Signal()  # more or less is ready

    def __init__(self, masks: ShownMasks | None, segment_for, flow=None, limit: int = 0, parent=None):
        super().__init__(parent)
        self._masks, self._segment_for = masks, segment_for
        self._planner = Planner(flow)
        self._limit = limit or limit_for(0)
        self._shutter = Shutter()
        self._wake = threading.Condition()
        self._plan = self._planner.plan(Project())
        self._size = (0, 0)
        self._done: OrderedDict[tuple, np.ndarray] = OrderedDict()  # the one shown longest ago first
        self._room = 0  # bytes used by these
        self._changing = 0  # the layer that is being worked on
        # What lies under it, so that a change only has to draw this layer and those above it.
        self._below: OrderedDict[tuple, Below] = OrderedDict()
        self._below_room = 0
        self._bad: set[tuple] = set()  # can't be made, or had no room
        self._focus = 0
        self._holds: set[str] = set()  # who wants it to wait
        self._round = 0
        self._begin = 0.0  # by the clock
        self._idle = False
        self._files_open = False
        self._frames: Frames | None = None
        self._told = 0.0
        self._closing = False
        self._thread = threading.Thread(target=self._run, name="frame-cache", daemon=True)
        self._thread.start()

    # --- called by the window ---

    def update(self, project: Project) -> None:
        """After every change, also of what Optical Flow has ready."""
        if project is not self._plan.project:
            self._changing = lowest_change(self._plan.project, project, self._changing)
        plan = self._planner.plan(project, self._changing)
        with self._wake:
            same, self._plan = plan.same(self._plan), plan
            if same:
                return
            self._again()
        self.changed.emit()

    def set_size(self, size: tuple[int, int]) -> None:
        """Of the preview, in pixels."""
        if size != self._size:
            with self._wake:
                self._size = size
                self._again()
            self.changed.emit()

    def set_focus(self, seconds: float) -> None:
        number = round(seconds * self._plan.project.rate)
        if number != self._focus:
            with self._wake:
                self._focus = number
                self._again()

    def set_limit(self, limit: int) -> None:
        with self._wake:
            self._limit = limit
            while self._room > limit and self._done:
                self._room -= self._done.popitem(last=False)[1].nbytes
            self._trim_below()
            self._again()
        self.changed.emit()

    def set_shutter(self, shutter: Shutter) -> None:
        """For motion blur. The pictures so far have another one."""
        if shutter != self._shutter:
            with self._wake:
                self._shutter = shutter
                if self._frames:
                    self._frames.set_shutter(shutter)
            self.clear()

    def hold(self, who: str, on: bool) -> None:
        """While it would be in the way."""
        with self._wake:
            if on != (who in self._holds):
                (self._holds.add if on else self._holds.discard)(who)
                self._again()

    def clear(self) -> None:
        with self._wake:
            self._done.clear()
            self._below.clear()
            self._room = self._below_room = 0
            self._again()
        self.changed.emit()

    def _again(self) -> None:
        """From the start, with the lock held. What is ready stays."""
        self._round += 1
        self._bad.clear()
        self._begin = time.monotonic() + _QUIET_S
        self._idle = False
        self._wake.notify_all()

    def find(self, project: Project, seconds: float, size: tuple[int, int]) -> np.ndarray | None:
        """The finished picture of a moment, if there is one."""
        with self._wake:
            if project is not self._plan.project:
                return None
            name = size, self._plan.key(round(seconds * project.rate))
            found = self._done.get(name)
            if found is not None:
                self._done.move_to_end(name)
            return found

    def covers(self, begin: float, end: float) -> bool:
        """Is everything between two moments ready?"""
        with self._wake:
            rate = self._plan.project.rate
            first, last = round(begin * rate), min(round(end * rate), self._plan.count - 1)
            return last >= first and all(
                (self._size, self._plan.key(number)) in self._done for number in range(last, first - 1, -1))

    def ranges(self) -> list[tuple[float, float]]:
        """What is ready, in seconds."""
        result: list[tuple[int, int]] = []
        with self._wake:
            plan, frame = self._plan, self._plan.project.frame
            numbers = sorted(key[0] for size, key in self._done if size == self._size and plan.key(key[0]) == key)
        for number in numbers:
            if result and result[-1][1] == number:
                result[-1] = result[-1][0], number + 1
            else:
                result.append((number, number + 1))
        return [(first * frame, last * frame) for first, last in result]

    @property
    def working(self) -> bool:
        """Is it busy, or about to be? The other caches wait for it then."""
        return not self._idle and not self._holds and self._size[0] > 0 and self._thread.is_alive()

    @property
    def idle(self) -> bool:
        """Is everything made that can be?"""
        return self._idle

    def let_go(self, seconds: float = 2.0) -> None:
        """Waits until no file is in use. Only useful while it is on hold."""
        with self._wake:
            if self._frames:
                self._frames.stop()
            self._wake.wait_for(lambda: not self._files_open, seconds)

    def close(self) -> None:
        with self._wake:
            self._closing = True
            if self._frames:
                self._frames.stop()
            self._wake.notify_all()
        self._thread.join(5)

    # --- background thread ---

    def _order(self) -> list[tuple]:
        """The frames wanted most, as many as there is room for. With the lock held."""
        plan, size = self._plan, self._size
        most = self._limit // max(size[0] * size[1] * 4, 1)
        focus = min(max(self._focus, 0), max(plan.count - 1, 0))
        numbers = itertools.islice(itertools.chain(range(focus, plan.count), range(focus)), most)
        return [(size, key) for number in numbers if (key := plan.key(number))]

    def _run(self) -> None:
        context = compositor = None
        try:  # everything else comes first
            kernel = ctypes.windll.kernel32
            kernel.SetThreadPriority(ctypes.c_void_p(kernel.GetCurrentThread()), -1)
        except (AttributeError, OSError):
            pass
        number, wanted, todo = -1, set(), iter(())
        try:
            while True:
                with self._wake:
                    task = None
                    while not self._closing:
                        rest = self._begin - time.monotonic()
                        free = not self._holds and self._size[0] > 0
                        if free and rest <= 0:
                            if number != self._round:
                                number, order = self._round, self._order()
                                wanted, todo = set(order), iter(order)
                            task = next((one for one in todo if one not in self._done and one not in self._bad), None)
                            if task:
                                break
                            if not self._idle:
                                self._idle = True
                                break  # to say so
                        if self._frames and (self._idle or self._holds):
                            break  # the files aren't needed for now
                        self._wake.wait(rest if free and rest > 0 else None)
                    if self._closing:
                        return
                    project, lower = self._plan.project, self._plan.lower
                    under = task and self._plan.under(task[1])
                    below = self._below.get((task[0], under)) if under else None
                    if task and not self._frames:
                        self._frames, self._files_open = Frames(
                            self._masks, segment_for=self._segment_for, shutter=self._shutter), True
                    frames = self._frames
                if not task:
                    self._close_files()
                    self._tell(True)
                    continue
                size, key = task
                try:
                    if context is None:
                        context = moderngl.create_context(standalone=True, require=330)
                        compositor = Compositor(context)
                    area, seconds, made = (project.width, project.height), key[0] * project.frame, False
                    if below:
                        made = compositor.compose(size, area, frames.items(project, seconds, lower), lower=lower, below=below)
                    if made is False:
                        made = compositor.compose(size, area, frames.items(project, seconds), lower=lower if under else frozenset())
                    picture = np.empty(size[0] * size[1] * 4, np.uint8)
                    compositor.read_into(picture)
                except Exception as error:
                    if compositor is None:
                        log.warning("No frame cache, the graphics card can't be used: %s", error)
                        return
                    with self._wake:
                        if number == self._round and not self._closing:  # a file is missing, for example
                            log.warning("A part of the preview can't be cached: %s: %s", type(error).__name__, error)
                            self._bad.update(one for one in wanted if one[1][1] == key[1])
                    self._close_files()
                    continue
                with self._wake:
                    if number == self._round:
                        self._store(task, picture, wanted)
                    if made:
                        self._store_below((size, under), made)
                self._tell(False)
        finally:
            self._close_files()
            if compositor:
                compositor.release()
            if context:
                context.release()

    def _store(self, name: tuple, picture: np.ndarray, wanted: set) -> None:
        """Something that isn't wanted now goes if it is full. With the lock held."""
        while self._room + picture.nbytes > self._limit or memory()[1] < _SPARE:
            old = next((one for one in self._done if one not in wanted), None)
            if old is None:
                break
            self._room -= self._done.pop(old).nbytes
        if self._room + picture.nbytes <= self._limit and memory()[1] >= _SPARE:
            self._done[name] = picture
            self._room += picture.nbytes
        else:
            self._bad.update(wanted)  # there is no point in going on

    def _store_below(self, name: tuple, below: Below) -> None:
        """It may take a third of the room. With the lock held."""
        old = self._below.pop(name, None)
        self._below_room += below.nbytes - (old.nbytes if old else 0)
        self._below[name] = below
        self._trim_below()

    def _trim_below(self) -> None:
        while self._below and (self._below_room > self._limit // 3 or memory()[1] < _SPARE):
            self._below_room -= self._below.popitem(last=False)[1].nbytes

    def _close_files(self) -> None:
        if self._frames:
            self._frames.close(2.0)
        with self._wake:
            self._frames, self._files_open = None, False
            self._wake.notify_all()

    def _tell(self, now: bool) -> None:
        if now or time.monotonic() - self._told > _TELL_S:
            self._told = time.monotonic()
            try:
                self.changed.emit()
            except RuntimeError:
                pass  # the app was closed meanwhile
