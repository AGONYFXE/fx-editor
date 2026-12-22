"""Gets the exact pictures of every layer for any moment, also inside of comps.
For exports and the frame cache, which wait for them; the player doesn't."""
from typing import Callable

import numpy as np

from app.engine.compositor import Item
from app.engine.deep import deep_of, is_seen
from app.engine.decoder import LayerSource, Picture, Segment
from app.engine.motion_blur import Shutter, trail
from app.engine.models import MODELS, NOTHING as NO_MODEL, BadModel
from app.engine.stills import Stills
from app.project.model import Layer, Project
from app.project.motion import pose_of, shown
from app.roto.shown import ShownMasks


NOTHING = Picture(0.0, "rgba", (), 1, 1)  # stands for one that isn't needed
NO_MASK = np.zeros((1, 1), np.uint8)


class Unreadable(Exception):
    """The message names the file and what is wrong with it."""


class Frames:
    """Used by one thread. `remade`: files with new frames, by layer."""

    def __init__(self, masks: ShownMasks | None = None, remade: dict[int, str] | None = None,
                 segment_for: Callable[[Layer, float], Segment] | None = None, shutter: Shutter = Shutter()):
        self._masks, self._remade, self._segment_for = masks, remade or {}, segment_for
        self._stills, self._shutter = Stills(), shutter
        # By the layer and the comps around it, as a comp can be shown more than once.
        self._sources: dict[tuple[int, ...], tuple[Layer, LayerSource]] = {}
        self._used: set[tuple[int, ...]] = set()
        self._empty: frozenset[int] = frozenset()

    def items(self, project: Project, seconds: float, empty: frozenset[int] = frozenset()) -> list[Item]:
        """What is visible at a moment, from the bottom up. `empty`: layers whose
        pictures aren't needed, because what they show together is there already."""
        self._used, waiting, self._empty = set(), [], empty
        result = self._gather(project, seconds, (), waiting)
        for key in self._sources.keys() - self._used:
            self._sources.pop(key)[1].close()
        for item, layer, now, source, place, frame in waiting:
            try:
                item.picture = source.wait(place)  # without one the clip has sound only here
            except RuntimeError as error:
                raise Unreadable(f"{layer.path}: {error}") from error
            if item.picture:
                # The frames of a remade file lie anywhere between those of the original.
                moment = layer.footage_at(now) if layer.id in self._remade else item.picture.time
                item.mask = self._mask(layer, now, moment, frame)
        return result

    def _gather(self, project: Project, seconds: float, inside: tuple[int, ...], waiting: list) -> list[Item]:
        result, view_now = [], []
        for layer in reversed(project.layers):
            if not is_seen(layer, seconds):
                continue
            look = shown(project, layer, seconds, real=True) if layer.link else layer
            item = Item(look, None, pose_of(project, layer, seconds), seconds,
                        trail=() if layer.in_space else trail(project, layer, seconds, self._shutter), samples=self._shutter.samples,
                        deep=deep_of(project, layer, seconds, self._shutter, view_now))
            key = (*inside, layer.id)
            result.append(item)
            if layer.kind == "comp":
                view = project.opened(layer.comp)
                item.inside, item.area = self._gather(view, layer.footage_at(seconds), key, waiting), (view.width, view.height)
            elif layer.kind in ("solid", "light"):
                continue
            elif layer.kind == "model":
                try:
                    item.model = NO_MODEL if key[0] in self._empty else MODELS.load(layer)
                except BadModel as error:
                    raise Unreadable(f"{layer.path}: {error}") from error
            elif key[0] in self._empty:
                item.picture = NOTHING if layer.kind != "adjust" else None
                item.mask = NO_MASK if layer.cut_out and layer.kind != "adjust" else None
            elif layer.kind == "video":
                source, place = self._source(key, layer), layer.footage_at(seconds)
                if layer.id in self._remade:
                    place = (seconds - layer.start) + project.frame / 4  # that file has exactly these frames
                    if layer.remap:  # or the footage once, slowed down
                        place = max(0.0, layer.footage_at(seconds) - layer.footage[0]) / layer.slowest + project.frame / 2
                source.want(place, True)  # all decoders work at the same time
                waiting.append((item, layer, seconds, source, place, project.frame))
            elif layer.kind != "adjust":
                item.picture = self._stills.load(look, seconds)
                item.mask = self._mask(layer, seconds, 0.0, project.frame)
        return result

    def _source(self, key: tuple[int, ...], layer: Layer) -> LayerSource:
        self._used.add(key)
        known = self._sources.get(key)
        if known and known[0] is not layer and known[0] != layer:
            known[1].close()
            known = None
        if not known:
            path = self._remade.get(layer.id)
            if self._segment_for and not path:
                source = LayerSource(lambda time: self._segment_for(layer, time))
            else:
                source = LayerSource(lambda _, path=path or layer.path: Segment(path, 0.0, 0.0, float("inf")))
            known = self._sources[key] = layer, source
        return known[1]

    def _mask(self, layer: Layer, seconds: float, moment: float, frame: float):
        if not layer.cut_out or not self._masks:
            return None
        for step in range(1, 5):  # these are made while this frame is drawn
            soon = seconds + step * frame
            if layer.kind == "video" and layer.active(soon):
                self._masks.prepare(layer.at(soon), layer.footage_at(soon))
        return self._masks.load(layer.at(seconds), moment)

    def set_shutter(self, shutter: Shutter) -> None:
        self._shutter = shutter

    def stop(self) -> None:
        """From any thread: whoever waits for a picture stops waiting."""
        for _, source in list(self._sources.values()):
            source.close()

    def close(self, seconds: float = 0.0) -> None:
        """Lets go of all files, and waits up to that long for each until it is done."""
        sources, self._sources = [source for _, source in self._sources.values()], {}
        for source in sources:
            source.close()
        if seconds:
            for source in sources:
                source.join(seconds)
