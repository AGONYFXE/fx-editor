"""Gives the preview and the export the finished mask for every picture. The
preview asks for what comes next ahead of time, so that playing stays smooth."""
import logging
import threading
from collections import OrderedDict
from concurrent.futures import CancelledError, Future, ThreadPoolExecutor
from pathlib import Path
from typing import Callable, NamedTuple

import cv2
import numpy as np

from app.cache.store import DiskCache
from app.project.model import Layer
from app.roto.edges import Finish, Shape, at_half, half_of, halved, shape_of, softened, steadied
from app.roto.model import Masks
from app.roto.store import MaskStore

log = logging.getLogger("roto")

_KEEP = 800 * 1024 ** 2  # for finished masks
_VERSION = 1  # raise this when the edges change for the same settings
_STEPS = 32  # places between two frames
_SHAPES = 200 * 1024 ** 2  # for the shapes of the frames around


class _Wish(NamedTuple):
    """Everything that a finished mask depends on."""
    first: str
    second: str
    part: float
    around: tuple[str, ...]  # the neighbors of the first one, for calmer edges
    beyond: tuple[str, ...]  # those of the second one
    finish: Finish


class ShownMasks:
    def __init__(self, store: MaskStore, on_ready: Callable[[], None] = lambda: None, cache: DiskCache | None = None):
        self._store, self._on_ready, self._cache = store, on_ready, cache
        self._lock = threading.Lock()
        self._done: OrderedDict[_Wish, np.ndarray | None] = OrderedDict()
        self._room = 0  # bytes used by these
        self._old: set[_Wish] = set()  # from before the last change; they go first
        self._busy: dict[_Wish, Future] = {}
        self._writing: set[Path] = set()
        self._shapes: OrderedDict[tuple, Shape] = OrderedDict()
        self._making = tuple([threading.Lock() for _ in range(31)] for _ in range(2))  # no shape is made twice at once
        self._pool = ThreadPoolExecutor(6, thread_name_prefix="masks")
        self.live: dict[int, Masks] = {}  # of a job that is still running, by layer

    def masks_of(self, layer: Layer) -> Masks:
        return self.live.get(layer.id) or (layer.roto.masks if layer.roto else Masks())

    def _wish(self, layer: Layer, time: float, between: bool) -> _Wish | None:
        """`layer` is as it is at that moment, see Layer.at."""
        masks = self.masks_of(layer)
        frame = 1 / layer.rate if layer.rate > 0 else 1 / 30
        if not masks.times:
            return None
        if layer.kind == "image":
            first = second = 0
            part = 0.0
        elif between:
            pair = masks.pair(time, frame)
            if pair is None:
                return None
            first, second, part = pair
            part = round(part * _STEPS) / _STEPS
        else:
            first = second = masks.here(time, frame)
            part = 0.0
            if first < 0:
                return None
        scale = min(1.0, 1920 / max(layer.width, layer.height, 1))
        finish = Finish(round(layer.mask_feather * scale, 2), round(layer.mask_smooth * scale, 2),
                        round(layer.mask_grow * scale, 2), round(layer.mask_steady / 100, 3))

        def around(middle: int) -> tuple[str, ...]:
            return tuple(masks.ids[i] for i in (middle - 2, middle - 1, middle + 1, middle + 2)
                         if finish.steady > 0 and 0 <= i < len(masks.ids)
                         and abs(masks.times[i] - masks.times[middle]) < 4 * frame)
        return _Wish(masks.ids[first], masks.ids[second] if part else "", part, around(first),
                     around(second) if part else (), finish)

    def _make(self, wish: _Wish) -> np.ndarray | None:
        mask = self._store.load(wish.first)
        if mask is None:
            return None
        if wish.finish.nothing and not wish.second:
            return mask
        finish, half = (half_of(wish.finish), True) if at_half(wish.finish) else (wish.finish, False)
        second = self._shape(wish.second, half, wish.beyond, finish.steady) if wish.second else None
        first = self._shape(wish.first, half, wish.around, finish.steady)
        if second and second.distance.shape != first.distance.shape:
            second = None
        return softened(first, finish, second, wish.part)

    def _shape(self, name: str, half: bool, around: tuple[str, ...] = (), steady: float = 0.0) -> Shape | None:
        """Several frames in a row need the same ones, so they are kept."""
        key = name, half, around, steady if around else 0.0
        locks = self._making[bool(around)]
        with locks[hash(key) % len(locks)]:
            with self._lock:
                known = self._shapes.get(key)
                if known:
                    self._shapes.move_to_end(key)
                    return known
            if around:
                shape = self._shape(name, half)
                others = [other for other in (self._shape(one, half) for one in around) if other]
                result = steadied(shape, others, steady) if shape else None
            else:
                mask = self._store.load(name)
                result = shape_of(halved(mask) if half else mask) if mask is not None else None
            if result:
                with self._lock:
                    self._shapes[key] = result
                    while len(self._shapes) * result.distance.nbytes > _SHAPES:
                        self._shapes.popitem(last=False)
            return result

    # --- for the preview ---

    def get(self, layer: Layer, time: float, order: bool = True) -> tuple[bool, np.ndarray | None]:
        """Whether it is ready, and the mask. None: there is none for this moment."""
        wish = self._wish(layer, time, True)
        if wish is None:
            return True, None
        with self._lock:
            if wish in self._done:
                self._done.move_to_end(wish)
                return True, self._done[wish]
        if order:
            self._order(wish, layer.path)
        return False, None

    def ready(self, layer: Layer, time: float) -> bool:
        wish = self._wish(layer, time, True)
        with self._lock:
            return wish is None or wish in self._done

    def prepare(self, layer: Layer, time: float) -> None:
        wish = self._wish(layer, time, True)
        if wish:
            with self._lock:
                known = wish in self._done
            if not known:
                self._order(wish, layer.path)

    def _order(self, wish: _Wish, path: str) -> None:
        with self._lock:
            if wish in self._busy:
                return
            while len(self._busy) > 36:  # the slider was faster; only the newest matters
                old = next(iter(self._busy))
                self._busy.pop(old).cancel()
            self._busy[wish] = self._pool.submit(self._work, wish, path)

    def _work(self, wish: _Wish, path: str) -> None:
        try:
            mask = self._cached(wish, path)
            if mask is None:
                mask = self._make(wish)
        except Exception:
            log.exception("A mask could not be finished")
            mask = None
        with self._lock:
            self._busy.pop(wish, None)
            self._remember(wish, mask, True)
        try:
            self._on_ready()
        except RuntimeError:
            pass  # the app was closed meanwhile

    # --- ahead of time, see EdgesAhead ---

    def new_round(self) -> None:
        with self._lock:
            self._old = set(self._done)

    def has_edges(self, layer: Layer) -> bool:
        """Is there anything to calculate? Plain masks are only read."""
        names = "mask_feather", "mask_smooth", "mask_grow", "mask_steady"
        return any(getattr(layer, name) for name in names) or any(layer.move_keys(name) for name in names)

    def finish(self, layer: Layer, time: float) -> None:
        """Makes sure that a mask is in memory, or on the disk if there is no more room."""
        wish = self._wish(layer, time, True)
        if wish is None:
            return
        with self._lock:
            if wish in self._done:
                self._old.discard(wish)
                return
        plain = wish.finish.nothing and not wish.second
        mask = None if plain else self._cached(wish, layer.path)
        if mask is None:
            mask = self._make(wish)
            if mask is not None and not plain:
                self._write(wish, layer.path, mask)
        with self._lock:
            self._remember(wish, mask, False)

    def _remember(self, wish: _Wish, mask: np.ndarray | None, push: bool) -> None:
        """With the lock held. `push`: needed now, so something else has to go if it is full."""
        size = mask.nbytes if mask is not None else 0
        if wish in self._done:
            return
        while self._room + size > _KEEP and (self._old or push and self._done):
            gone = self._old.pop() if self._old else next(iter(self._done))
            mask_gone = self._done.pop(gone, None)
            self._room -= mask_gone.nbytes if mask_gone is not None else 0
        if self._room + size <= _KEEP:
            self._done[wish] = mask
            self._room += size

    def _file(self, wish: _Wish, path: str) -> Path:
        return self._cache.path_for(path, ["mask", _VERSION, *wish], ".png")

    def _cached(self, wish: _Wish, path: str) -> np.ndarray | None:
        if not self._cache or wish.finish.nothing and not wish.second:
            return None
        file = self._file(wish, path)
        if not self._cache.find(file):
            return None
        try:
            return cv2.imdecode(np.frombuffer(file.read_bytes(), np.uint8), cv2.IMREAD_GRAYSCALE)
        except (OSError, cv2.error):
            return None

    def _write(self, wish: _Wish, path: str, mask: np.ndarray) -> None:
        if not self._cache or self._cache.over_limit or self._cache.disk_almost_full():
            return
        file = self._file(wish, path)
        with self._lock:  # copies of a clip need the same ones at the same time
            if file in self._writing or self._cache.find(file):
                return
            self._writing.add(file)
        try:
            partial = self._cache.partial(file)
            partial.write_bytes(cv2.imencode(".png", mask, [cv2.IMWRITE_PNG_COMPRESSION, 1])[1].tobytes())
            self._cache.keep(partial, file)
        except OSError as error:  # e.g. while the cache is being purged; the memory still has it
            log.info("An edge was not cached: %s", error)
        finally:
            with self._lock:
                self._writing.discard(file)

    # --- for exports ---

    def load(self, layer: Layer, time: float) -> np.ndarray | None:
        wish = self._wish(layer, time, True)
        if wish is None:
            return None
        with self._lock:
            if wish in self._done:
                return self._done[wish]
            busy = self._busy.get(wish)
        if busy:
            try:
                busy.result()
                with self._lock:
                    if wish in self._done:
                        return self._done[wish]
            except CancelledError:
                pass
        return self._make(wish)

    def close(self) -> None:
        self._pool.shutdown(wait=True, cancel_futures=True)
