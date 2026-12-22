"""Sound: reading it, changing its speed, and mixing all layers together.

The sound of every file is unpacked once into the cache, so that any moment can
be played at once. Clips with another speed get a second, stretched file, made
in the background; until it is ready they play with a changed pitch.
"""
import json
import logging
import os
import subprocess
import threading
from collections import OrderedDict
from pathlib import Path

import numpy as np
from PySide6.QtCore import QObject, Signal

from app.cache.store import DiskCache, source_key
from app.common.dependencies import find_ffmpeg_tool
from app.interpolation.client import FlowError, FlowWorker
from app.project.comps import nested
from app.project.model import Layer, Project

log = logging.getLogger("sound")

RATE = 48000
FADE = 144  # samples (3 ms) at both ends of a clip, against clicks
PEAKS = 100  # per second, for the drawn sound wave
NORMAL = 1e-6
VERSION = 1


def _open(path: str | Path) -> np.ndarray:
    samples = os.path.getsize(path) // 4
    return np.memmap(path, np.int16, "r", shape=(samples, 2)) if samples else np.zeros((0, 2), np.int16)


def _ffmpeg(*args: str) -> list[str]:
    return [str(find_ffmpeg_tool("ffmpeg")), "-hide_banner", "-nostdin", "-loglevel", "error", "-y", *args]


def is_normal(layer: Layer) -> bool:
    return layer.curve.is_normal and not layer.remap


class Sounds(QObject):
    changed = Signal()  # more sound or a drawn wave is ready

    def __init__(self, cache: DiskCache, parent=None):
        super().__init__(parent)
        self._cache = cache
        self._lock = threading.Condition()
        self._plain: dict[str, np.ndarray | None] = {}
        self._peaks: dict[str, np.ndarray] = {}
        self._stretched: OrderedDict[str, np.ndarray] = OrderedDict()
        self._todo: list[tuple[str, object]] = []
        self._bad: set[str] = set()
        self._process: subprocess.Popen | None = None
        self._worker: FlowWorker | None = None
        self._closing = False
        self._thread = threading.Thread(target=self._run, name="sounds", daemon=True)
        self._thread.start()

    # --- asking ---

    def prepare(self, project: Project, mute_below: float) -> None:
        """Starts making what the project needs, and forgets the rest."""
        layers = [layer for layer in nested(project) if layer.has_sound and layer.kind != "comp"]
        keys = {self._key(layer, mute_below): layer for layer in layers if not is_normal(layer)}
        with self._lock:
            todo = [("plain", path) for path in dict.fromkeys(layer.path for layer in layers)
                    if path not in self._plain and path not in self._bad]
            todo += [("stretch", (layer, mute_below)) for key, layer in keys.items()
                     if not layer.remap and key not in self._stretched and key not in self._bad]
            self._todo = todo
            for path in self._plain.keys() - {layer.path for layer in layers}:
                self._plain.pop(path)
            while len(self._stretched) > 40:
                self._stretched.popitem(last=False)
            self._lock.notify()

    @staticmethod
    def _key(layer: Layer, mute_below: float) -> str:
        return json.dumps([layer.path, layer.first, layer.last, layer.speed, layer.ramp,
                           [(k.time, k.speed, k.ease, k.bend, k.hold) for k in layer.keys] if layer.ramp else [], mute_below])

    def plain(self, path: str) -> np.ndarray | None:
        return self._plain.get(path)

    def peaks(self, path: str) -> np.ndarray | None:
        """Loudness from 0 to 1, PEAKS for each second."""
        return self._peaks.get(path)

    def stretched(self, layer: Layer, mute_below: float) -> np.ndarray | None:
        key = self._key(layer, mute_below)
        with self._lock:
            found = self._stretched.get(key)
            if found is not None:
                self._stretched.move_to_end(key)
            return found

    def complete(self, project: Project, mute_below: float, cancelled) -> None:
        """For exports: waits until everything is there. Files without readable
        sound stay silent."""
        self.prepare(project, mute_below)
        with self._lock:
            while not self._closing and not cancelled():
                waiting = [layer for layer in nested(project) if layer.has_sound and layer.kind != "comp" and layer.path not in self._bad and (
                    layer.path not in self._plain or not is_normal(layer) and not layer.remap
                    and (key := self._key(layer, mute_below)) not in self._stretched and key not in self._bad)]
                if not waiting:
                    return
                self._lock.wait(0.2)

    def forget_files(self) -> None:
        """Lets go of all files, so that the cache can be emptied."""
        with self._lock:
            self._plain.clear()
            self._stretched.clear()

    def close(self) -> None:
        with self._lock:
            self._closing = True
            if self._process:
                self._process.kill()
            worker, self._worker = self._worker, None
            self._lock.notify_all()
        if worker:
            worker.kill()
        self._thread.join(3)

    # --- background thread ---

    def _run(self) -> None:
        while True:
            with self._lock:
                while not self._todo and not self._closing:
                    self._lock.wait()
                if self._closing:
                    return
                kind, what = self._todo.pop(0)
            key = what if kind == "plain" else self._key(*what)
            try:
                if kind == "plain":
                    sound = self._unpack(what)
                    peaks = self._measure(sound)
                    with self._lock:
                        self._plain[what] = sound
                        self._peaks[what] = peaks
                else:
                    sound = self._stretch(*what)
                    with self._lock:
                        self._stretched[key] = sound
            except Exception as error:
                if self._closing:
                    return
                log.warning("Sound could not be prepared: %s", error)
                with self._lock:
                    self._bad.add(key)
            with self._lock:
                self._lock.notify_all()
            self.changed.emit()

    def _unpack(self, path: str) -> np.ndarray:
        target = self._cache.path_for(path, ["sound", VERSION, *source_key(path)], ".pcm")
        if not self._cache.find(target):
            if self._cache.disk_almost_full():
                raise OSError("The disk with the cache is almost full")
            partial = self._cache.partial(target)
            command = _ffmpeg("-i", path, "-map", "0:a:0", "-vn", "-af", "aresample=async=1:first_pts=0", "-ac", "2",
                              "-ar", str(RATE), "-f", "s16le", str(partial))
            with self._lock:
                if self._closing:
                    raise OSError("closing")
                self._process = subprocess.Popen(
                    command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                    creationflags=subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS)
            errors = self._process.communicate()[1]
            code, self._process = self._process.returncode, None
            if code:
                partial.unlink(missing_ok=True)
                raise OSError(errors.decode("utf-8", "replace").strip()[-500:])
            self._cache.keep(partial, target)
        return _open(target)

    @staticmethod
    def _measure(sound: np.ndarray) -> np.ndarray:
        step = RATE // PEAKS
        count = len(sound) // step
        result = np.zeros(count, np.float32)
        for begin in range(0, count, 6000):  # a minute at a time
            end = min(begin + 6000, count)
            block = np.abs(sound[begin * step:end * step].astype(np.int32)).max(1)
            result[begin:end] = block.reshape(-1, step).max(1) / 32768
        return result

    def _stretch(self, layer: Layer, mute_below: float) -> np.ndarray:
        plain = self._plain.get(layer.path)
        if plain is None:
            plain = self._unpack(layer.path)
        source = self._cache.path_for(layer.path, ["sound", VERSION, *source_key(layer.path)], ".pcm")
        target = self._cache.path_for(
            layer.path, ["stretched", VERSION, *source_key(layer.path), self._key(layer, mute_below)], ".pcm")
        if not self._cache.find(target):
            partial = self._cache.partial(target)
            raw = partial.with_name(partial.name.replace(".partial", "0.partial"))
            first, last = layer.curve.table(layer.first, layer.last)
            job = {"type": "sound", "raw": str(raw), "output": str(partial), "channels": 2, "sample_rate": RATE,
                   "mute_below": mute_below, "source_times": first.tolist(), "output_times": last.tolist(),
                   "decode": _ffmpeg("-f", "s16le", "-ar", str(RATE), "-ac", "2", "-ss", f"{layer.first:.6f}",
                                     "-t", f"{layer.last - layer.first + 0.1:.6f}", "-i", str(source),
                                     "-f", "s16le", str(raw))}
            raw = Path(job["raw"])
            try:
                with self._lock:
                    if self._closing:
                        raise OSError("closing")
                    if self._worker is None:
                        self._worker = FlowWorker("", 0, 0)  # no AI needed
                    worker = self._worker
                worker.run(job)
                self._cache.keep(partial, target, {str(source)})
            except FlowError:
                with self._lock:
                    self._worker = None
                worker.kill()
                partial.unlink(missing_ok=True)
                raise
            finally:
                raw.unlink(missing_ok=True)
        return _open(target)


def mix(project: Project, sounds: Sounds, start: float, count: int, mute_below: float) -> np.ndarray:
    """`count` samples of all layers together, as numbers from -1 to 1."""
    return np.clip(_mixed(project, sounds, start, count, mute_below), -1, 1)


def _mixed(project: Project, sounds: Sounds, start: float, count: int, mute_below: float) -> np.ndarray:
    result = np.zeros((count, 2), np.float32)
    begin = round(start * RATE)
    for layer in project.layers:
        if not (layer.has_sound and layer.audible and layer.loud):
            continue
        first, last = round(layer.start * RATE), round(layer.end * RATE)
        low, high = max(begin, first), min(begin + count, last)
        if high <= low:
            continue
        part = (_comp_part(project, layer, sounds, low - first, high - low, mute_below) if layer.kind == "comp" else
                _part(layer, sounds, low - first, high - low, mute_below))
        if part is None:
            continue
        volume = layer.over("volume", (low + np.arange(len(part))) / RATE) if layer.move_keys("volume") else layer.volume
        gain = np.full(len(part), 1 / 100 / 32768, np.float32) * np.asarray(volume, np.float32)
        if low - first < FADE:
            gain *= np.clip((np.arange(len(part)) + low - first) / FADE, 0, 1)
        if last - high < FADE:
            gain *= np.clip((last - low - np.arange(len(part))) / FADE, 0, 1)
        result[low - begin:low - begin + len(part)] += part * gain[:, None]
    return result


def _comp_part(project: Project, layer: Layer, sounds: Sounds, offset: int, count: int, mute_below: float) -> np.ndarray:
    """What is heard in a comp. With another speed its pitch changes as well."""
    view = project.opened(layer.comp)
    if is_normal(layer):
        return _mixed(view, sounds, layer.first + offset / RATE, count, mute_below) * 32768
    times, speeds = _times(layer, offset, count)
    places = times * RATE
    begin = int(places.min())
    inner = _mixed(view, sounds, begin / RATE, int(places.max()) - begin + 2, mute_below) * 32768
    part = np.stack([np.interp(places - begin, np.arange(len(inner)), inner[:, side]) for side in (0, 1)], 1).astype(np.float32)
    part[speeds < mute_below * 0.999] = 0
    return part


def _times(layer: Layer, offset: int, count: int) -> tuple[np.ndarray, np.ndarray]:
    """The moment of the file for each sample, and how fast it goes by there."""
    seconds = layer.start + (offset + np.arange(count)) / RATE
    if not layer.remap:
        times = layer.source_at(seconds)
        return times, layer.curve.speeds(times)
    times = layer.footage_at(seconds)
    return times, np.abs(np.gradient(times)) * RATE if count > 1 else np.zeros(count)


def _part(layer: Layer, sounds: Sounds, offset: int, count: int, mute_below: float) -> np.ndarray | None:
    """Samples of one layer, counted from the clip's beginning."""
    if is_normal(layer):
        plain = sounds.plain(layer.path)
        place = round(layer.first * RATE) + offset
        return None if plain is None else np.asarray(plain[place:place + count], np.float32)
    ready = None if layer.remap else sounds.stretched(layer, mute_below)
    if ready is not None:
        return np.asarray(ready[offset:offset + count], np.float32)
    plain = sounds.plain(layer.path)
    if plain is None or not len(plain):
        return None
    times, speeds = _times(layer, offset, count)
    places = np.clip(times * RATE, 0, len(plain) - 1)
    part = np.asarray(plain[places.astype(np.int64)], np.float32)
    if layer.remap:  # backward and at any speed, so between two samples as well
        share = (places % 1)[:, None].astype(np.float32)
        part = part * (1 - share) + np.asarray(plain[np.minimum(places.astype(np.int64) + 1, len(plain) - 1)], np.float32) * share
    part[speeds < mute_below * 0.999] = 0
    return part
