"""Plays the project: keeps time, plays the mixed sound and has the pictures
of all layers ready for the preview."""
import logging
import threading
import time
from typing import Callable

import numpy as np
import sounddevice
from PySide6.QtCore import QObject, QTimer, Signal

from app.engine.compositor import Item
from app.engine.deep import deep_of, is_seen
from app.engine.decoder import LayerSource, Picture, Segment
from app.engine.sound import RATE, Sounds, mix
from app.engine.motion_blur import Shutter, trail
from app.engine.models import MODELS
from app.engine.stills import Stills
from app.project.comps import nested
from app.project.model import TINY, Layer, Project
from app.project.motion import pose_of, shown
from app.roto.shown import ShownMasks

log = logging.getLogger("player")

BLOCK = 1024
SOON_S = 1.0  # clips that start this soon are opened already
MOST_OPEN = 12


def whole_file(layer: Layer) -> Segment:
    return Segment(layer.path, 0.0, 0.0, float("inf"))


class _Speaker:
    """Plays from a moment on until stopped, and tells how far it is. Without
    a working sound device it only keeps the time."""

    def __init__(self, block: Callable[[int], np.ndarray]):
        self._block = block  # gives the samples from a position on
        self._stop = threading.Event()
        self._offset: float | None = None  # playing time minus the PC's clock
        self._begin = time.perf_counter()
        self._last = 0.0
        self._silent = False
        self._thread = threading.Thread(target=self._run, name="sound", daemon=True)
        self._thread.start()

    @property
    def seconds(self) -> float:
        """Time since the start, as heard. Never runs backwards."""
        now = time.perf_counter()
        if self._silent:
            current = now - self._begin
        else:
            current = now + self._offset if self._offset is not None else 0.0
        self._last = max(self._last, current)
        return self._last

    def stop(self) -> None:
        self._stop.set()

    def join(self) -> None:
        self._thread.join(2)

    def _run(self) -> None:
        try:
            stream = sounddevice.OutputStream(RATE, BLOCK, channels=2, dtype="float32", latency=0.09)
            with stream:
                written = 0
                while not self._stop.is_set():
                    stream.write(self._block(written))
                    written += BLOCK
                    # write() returns as soon as there is room, so the buffer is full now.
                    heard = written / RATE - stream.latency - time.perf_counter()
                    if self._offset is None:
                        if written / RATE >= stream.latency:
                            self._offset = heard
                    else:
                        self._offset += (heard - self._offset) * 0.03
                stream.abort()
        except Exception as error:
            if not self._stop.is_set():
                log.warning("No sound: %s", error)
                self._begin = time.perf_counter() - self._last
                self._silent = True


class Player(QObject):
    position_changed = Signal(float)
    paused_changed = Signal(bool)
    repaint = Signal()  # the picture may look different now

    def __init__(self, sounds: Sounds, parent=None):
        super().__init__(parent)
        self._sounds = sounds
        self.project = Project()
        self.segment_for: Callable[[Layer, float], Segment] = lambda layer, _: whole_file(layer)
        # By the numbers of the layer and the comps around it, as a comp can be shown more than once.
        self._sources: dict[tuple[int, ...], tuple[str, LayerSource]] = {}
        self._closed: list[LayerSource] = []
        self._layers: dict[int, Layer] = {}
        self.stills = Stills(self.repaint.emit)
        self.masks: ShownMasks | None = None  # of the Roto Brush
        self._cut: dict[tuple[int, ...], tuple] = {}  # like the sources: its file, the last picture that had its mask, that mask, and what waits for one
        self.covered: Callable[[float, float], bool] = lambda begin, end: False  # is the frame cache ready there?
        self.shutter = Shutter()  # for motion blur
        self.roto_view = 0, 0  # a layer, and how it is shown while working on it: see Item.view
        self._position = 0.0
        self._speaker: _Speaker | None = None
        self._began_at = 0.0
        self._scrubbing = False
        self._resume = False
        self.loop = False
        self._volume, self._muted = 1.0, False
        self.mute_below = 0.25
        self._timer = QTimer(self, interval=5)
        self._timer.timeout.connect(self._tick)

    # --- the project ---

    def set_project(self, project: Project) -> None:
        self.project = project
        layers = nested(project)
        self._layers = {layer.id: layer for layer in layers}
        for key in [key for key, (path, _) in self._sources.items()
                    if key[-1] not in self._layers or self._layers[key[-1]].path != path]:
            self._close_source(key)
        MODELS.keep_only(layers)
        self.stills.keep_only([layer for layer in layers if layer.kind in ("image", "text")])
        if self.paused and self._position > project.last_frame:
            self._set_position(project.last_frame)
        self._prefetch()
        self.repaint.emit()

    def refresh_sources(self) -> None:
        """Optical Flow has made more, or has been switched."""
        for _, source in self._sources.values():
            source.refresh()
        self.repaint.emit()

    def drop_sources(self) -> None:
        """Lets go of all files."""
        for key in list(self._sources):
            self._close_source(key)
        self.repaint.emit()

    # --- playing ---

    @property
    def paused(self) -> bool:
        return self._speaker is None

    @property
    def position(self) -> float:
        return self._position

    @property
    def scrubbing(self) -> bool:
        return self._scrubbing

    def set_volume(self, percent: int) -> None:
        self._volume = (percent / 100) ** 2  # sounds more even than a straight line

    def set_muted(self, muted: bool) -> None:
        self._muted = muted

    def play(self) -> None:
        if self._speaker or self._scrubbing or self.project.duration <= 0:
            return
        if self._position >= self.project.last_frame - TINY:
            self._set_position(0.0)
        self._began_at = self._position
        self._speaker = _Speaker(self._block)
        self._timer.start()
        self.paused_changed.emit(False)

    def pause(self) -> None:
        speaker, self._speaker = self._speaker, None
        if speaker:
            speaker.stop()
            self._timer.stop()
            self._set_position(self.project.snap(self._position))
            self._prefetch()  # while playing from the frame cache nothing was read
            self.paused_changed.emit(True)

    def toggle(self) -> None:
        self.play() if self.paused else self.pause()

    def seek(self, seconds: float) -> None:
        """Goes there; goes on playing if it was."""
        playing = not self.paused
        if playing:
            self._speaker.stop()
            self._speaker = None
        self._set_position(seconds)
        if playing:
            self._began_at = self._position
            self._speaker = _Speaker(self._block)

    def show_frame(self, seconds: float) -> None:
        self.pause()
        self._set_position(seconds)

    def step(self, frames: int) -> None:
        self.show_frame(self._position + frames * self.project.frame)

    def begin_scrub(self) -> None:
        self._resume = not self.paused
        self.pause()
        self._scrubbing = True

    def scrub_to(self, seconds: float) -> None:
        self._set_position(seconds)

    def end_scrub(self) -> None:
        self._scrubbing = False
        if self._resume:
            self._resume = False
            self.play()

    def _block(self, written: int) -> np.ndarray:
        """Runs in the sound thread."""
        project, loop = self.project, self.loop
        result = np.zeros((BLOCK, 2), np.float32)
        length = round(project.duration * RATE)
        if length <= 0 or self._muted:
            return result
        place, done = round(self._began_at * RATE) + written, 0
        if loop:
            place %= length
        while done < BLOCK and place < length:
            count = min(BLOCK - done, length - place)
            result[done:done + count] = mix(project, self._sounds, place / RATE, count, self.mute_below)
            done += count
            if not loop:
                break
            place = 0
        return result * self._volume

    def _tick(self) -> None:
        seconds = self._began_at + self._speaker.seconds
        duration = self.project.duration
        if duration <= 0:
            self.pause()
            return
        if seconds >= duration:
            if self.loop:
                seconds %= duration
            else:
                self.pause()
                self._set_position(self.project.last_frame)
                return
        # Show whole frames: the one that has begun.
        self._set_position(int(seconds * self.project.rate + 0.001) / self.project.rate)

    def _set_position(self, seconds: float) -> None:
        seconds = min(max(self.project.snap(seconds), 0.0), self.project.last_frame)
        if seconds != self._position:
            self._position = seconds
            self._prefetch()
            self.position_changed.emit(seconds)
            self.repaint.emit()

    # --- pictures ---

    def _close_source(self, key: tuple[int, ...]) -> None:
        source = self._sources.pop(key)[1]
        self._cut.pop(key, None)
        source.close()
        self._closed = [old for old in self._closed if old._thread.is_alive()] + [source]

    def _prefetch(self) -> None:
        """Tells the decoders what is needed now and soon."""
        now, playing = self._position, not self.paused
        if playing and self.covered(now, now + SOON_S):
            return
        wanted: list[tuple[float, tuple[int, ...], Layer, float]] = []
        self._look_ahead(self.project, now, 0.0, (), wanted)
        wanted.sort(key=lambda entry: entry[0])
        for _, key, layer, seconds in wanted[:MOST_OPEN]:
            if key not in self._sources:
                self._sources[key] = layer.path, LayerSource(
                    lambda time, layer_id=layer.id: self._segment(layer_id, time), self.repaint.emit)
            self._sources[key][1].want(seconds, playing)
        used = {key for _, key, _, _ in wanted}
        for key in [i for i in self._sources if i not in used][:max(0, len(self._sources) - MOST_OPEN // 2)]:
            self._close_source(key)

    def _look_ahead(self, project: Project, now: float, later: float, inside: tuple[int, ...], wanted: list) -> None:
        """What a timeline needs at one of its moments and soon after. It is seen in `later` seconds."""
        for layer in project.layers:
            if not layer.visible:
                continue
            if layer.kind == "image" and layer.start - SOON_S * 3 < now < layer.end:
                self.stills.get(layer)
            wait, key, here = layer.start - now, (*inside, layer.id), layer.active(now)
            if layer.kind not in ("video", "comp") or not (here or 0 < wait < SOON_S - later):
                continue
            place, after = (layer.footage_at(now), later) if here else (layer.footage_of(layer.first), later + wait)
            if layer.kind == "comp":
                self._look_ahead(project.opened(layer.comp), place, after, key, wanted)
                continue
            wanted.append((after, key, layer, place))
            if self.masks and layer.cut_out and here and key in self._sources:  # also when paused, so that playing starts smoothly
                for step in range(1, 9):
                    soon = now + step * project.frame
                    # The mask belongs to the picture's own time, which can differ a little.
                    picture = self._sources[key][1].soon(layer.footage_at(soon)) if layer.active(soon) else None
                    if picture:
                        self.masks.prepare(layer.at(soon), picture.time)

    def _segment(self, layer_id: int, seconds: float) -> Segment:
        """Called from the decoder threads."""
        layer = self._layers.get(layer_id)
        if layer is None:
            raise RuntimeError("This clip is gone")
        return self.segment_for(layer, seconds)

    def items(self) -> list[Item]:
        """What to draw now, from the bottom up."""
        return self._items(self.project, self._position, ())

    def _items(self, project: Project, now: float, inside: tuple[int, ...]) -> list[Item]:
        result, view_now = [], []
        brushed, view = self.roto_view
        # While its outline is shown, nothing else may cover the layer.
        alone = view and any(layer.id == brushed and layer.visible and layer.active(now) for layer in project.layers)
        for layer in reversed(project.layers):
            if not is_seen(layer, now):
                continue
            if alone and layer.id != brushed:
                continue
            look = shown(project, layer, now, real=True) if layer.link else layer
            key, pose, picture = (*inside, layer.id), pose_of(project, layer, now), None
            rest = {"trail": () if layer.in_space else trail(project, layer, now, self.shutter), "samples": self.shutter.samples,
                    "deep": deep_of(project, layer, now, self.shutter, view_now)}
            if layer.kind == "comp":
                comp = project.opened(layer.comp)
                result.append(Item(look, None, pose, now, inside=self._items(comp, layer.footage_at(now), key),
                                   area=(comp.width, comp.height), **rest))
                continue
            if layer.kind in ("solid", "light", "model"):
                model = MODELS.get(layer, self.repaint.emit) if layer.kind == "model" else None
                if model or layer.kind != "model":
                    result.append(Item(look, None, pose, now, model=model, **rest))
                continue
            if layer.kind == "video":
                source = self._sources.get(key)
                picture = source[1].get(layer.footage_at(now)) if source else None
            elif layer.kind != "adjust":
                picture = self.stills.get(look, now)
            if picture or layer.kind == "adjust":
                picture, mask = self._with_mask(key, layer, picture, now) if self._masked(layer) and picture else (picture, None)
                result.append(Item(look, picture, pose, now, mask, view if layer.id == brushed else 0, **rest))
        return result

    def _with_mask(self, key: tuple[int, ...], layer: Layer, picture: Picture, now: float) -> tuple:
        """A picture is only ever shown with its own mask. While that is being
        made, the frame before stays a moment longer."""
        ready, mask = self.masks.get(layer.at(now), picture.time)
        if not ready:
            path, *before, waiting = self._cut.get(key) or ("", None, None, [])
            if path == layer.path:
                # The newest one that is finished by now, so that the picture keeps moving.
                for number in range(len(waiting) - 1, -1, -1):
                    done, late = self.masks.get(waiting[number][1], waiting[number][0].time, False)
                    if done:
                        before, waiting = [waiting[number][0], late], waiting[number + 1:]
                        break
                if not waiting or waiting[-1][0] is not picture:
                    waiting = [*waiting[-11:], (picture, layer.at(now))]
                self._cut[key] = path, *before, waiting
                return tuple(before)
            mask = self.masks.load(layer.at(now), picture.time)
        self._cut[key] = layer.path, picture, mask, []
        return picture, mask

    def _masked(self, layer: Layer) -> bool:
        """Also with the cut-out off: whoever paints has to see what is selected."""
        brushed, view = self.roto_view
        return bool(self.masks and (layer.cut_out or layer.roto and view and layer.id == brushed))

    @property
    def as_finished(self) -> bool:
        """Does the preview show what an export would?"""
        return not self.roto_view[1] and not (self.masks and self.masks.live)

    def picture_of(self, layer: Layer) -> Picture | None:
        """The one on the screen, if it is an untouched one from the layer's file."""
        if layer.kind == "image":
            return self.stills.get(layer)
        source, place = self._sources.get((layer.id,)), layer.footage_at(self._position)
        if not source or not source[1].ready(place) or self.segment_for(layer, place).path != layer.path:
            return None
        return source[1].get(place)

    def ready(self) -> bool:
        """Are the exact pictures for this moment there?"""
        return self._ready(self.project, self._position, ())

    def _ready(self, project: Project, now: float, inside: tuple[int, ...]) -> bool:
        for layer in project.layers:
            if layer.visible and layer.active(now):
                key, place = (*inside, layer.id), layer.footage_at(now)
                if layer.kind == "model" and not MODELS.settled(layer):
                    return False
                if layer.kind == "comp" and not self._ready(project.opened(layer.comp), place, key):
                    return False
                if layer.kind == "video":
                    source = self._sources.get(key)
                    if not source or not (source[1].problem or source[1].ready(place)):
                        return False
                    picture = source[1].get(place)
                    if picture and self._masked(layer) and not self.masks.ready(layer.at(now), picture.time):
                        return False
        return True

    def close(self) -> None:
        speaker, self._speaker = self._speaker, None
        self._timer.stop()
        if speaker:
            speaker.stop()
            speaker.join()
        sources = [source for _, source in self._sources.values()] + self._closed
        for source in sources:
            source.close()
        for source in sources:
            source.join(2)
        self._sources = {}
