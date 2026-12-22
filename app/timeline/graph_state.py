"""What the Graph Editor shows of the selected layer, which keyframes are
selected in it, and everything that can be done with them."""
import dataclasses

from PySide6.QtCore import QObject, Signal

from app.effects.model import Key, put_key, shaped, value_at
from app.project.channels import SPEED, Channel, Id, channels, keys_of, with_keys
from app.project.document import Document
from app.project.model import Layer
from app.timeline.curves import MOST
from app.timeline.speed_state import SpeedState

Picked = tuple[Id, int]  # a channel and the number of its keyframe


def _slope(key: Key, after: Key, side: str) -> float | None:
    """Change per second at a handle: "out" of the first or "in" to the second."""
    x1, y1, x2, y2 = key.handles
    wide, high = (x1, y1) if side == "out" else (1 - x2, 1 - y2)
    return high * (after.value - key.value) / (wide * (after.time - key.time)) if wide > 1e-6 else None


class GraphState(QObject):
    changed = Signal()

    def __init__(self, document: Document, speed: SpeedState, parent=None):
        super().__init__(parent)
        self._document, self.speed = document, speed
        self.channels: list[Channel] = []
        self._shown: dict[int, list[Id]] = {}  # by layer; the last one is the active one
        self._before: tuple[int, set[Id]] = (0, set())
        self.selected: set[Picked] = set()
        self._busy = False
        document.changed.connect(self._refresh)
        document.selection_changed.connect(self._refresh)
        speed.selection_changed.connect(self._follow_speed)

    @property
    def layer(self) -> Layer | None:
        return self._document.layer

    def channel(self, channel: Id) -> Channel | None:
        return next((one for one in self.channels if one.id == channel), None)

    @property
    def curves(self) -> list[Channel]:
        """Those that can be drawn: numbers, but no shapes."""
        return [one for one in self.channels if not one.shape]

    def _is_shape(self, channel: Id) -> bool:
        found = self.channel(channel)
        return bool(found and found.shape)

    @property
    def shown(self) -> list[Channel]:
        ids = self._shown.get(self.layer.id, []) if self.layer else []
        return [one for one in map(self.channel, ids) if one and not one.shape]

    @property
    def active(self) -> Channel | None:
        return self.shown[-1] if self.shown else None

    def keys(self, channel: Id) -> tuple[Key, ...]:
        return keys_of(self.layer, channel) if self.layer else ()

    def visible(self, channel: Id) -> list[int]:
        """Numbers of the keyframes inside the clip; the rest belongs to cut parts."""
        layer = self.layer
        return [i for i, key in enumerate(self.keys(channel)) if layer.first - 1e-6 <= key.time <= layer.last + 1e-6]

    def show(self, channel: Id, more: bool = False) -> None:
        if self._is_shape(channel):
            return
        ids = self._shown.setdefault(self.layer.id, [])
        if not more:
            ids[:] = [channel]
        elif channel in ids and len(ids) > 1:
            ids.remove(channel)
        elif channel not in ids:
            ids.append(channel)
        self.select({one for one in self.selected if one[0] in ids})
        self.changed.emit()

    def _refresh(self) -> None:
        layer = self.layer
        self.channels = channels(layer)
        ids = [one.id for one in self.channels]
        curves = [one.id for one in self.curves]
        number, before = self._before
        self._before = (layer.id if layer else 0, set(ids))
        if layer:
            shown = [one for one in self._shown.get(layer.id, []) if one in curves]
            if number == layer.id:  # what was just animated comes into sight
                shown = [one for one in curves if one not in before and one != SPEED] or shown
            self._shown[layer.id] = shown or curves[:1]
        if not layer or number != layer.id:
            self.selected = set()
        self.selected = {(one, i) for one, i in self.selected if one in ids and i < len(self.keys(one))}
        self.changed.emit()

    # --- selecting; the speed controls always show the selected speed keyframe ---

    def select(self, picked) -> None:
        self.selected = set(picked)
        only = next(iter(self.selected)) if len(self.selected) == 1 else None
        self._busy = True
        self.speed.select(only[1] if only and only[0] == SPEED else -1)
        self._busy = False
        self.changed.emit()

    def _follow_speed(self) -> None:
        if self._busy:
            return
        speeds = {one for one in self.selected if one[0] == SPEED}
        if self.speed.selected >= 0:
            self.selected = {(SPEED, self.speed.selected)}
        elif len(self.selected) == 1:
            self.selected -= speeds
        self._refresh()  # the project may have changed just before

    @property
    def only(self) -> tuple[Channel, int, Key] | None:
        """The selected keyframe, if it is a single one."""
        if len(self.selected) != 1:
            return None
        channel, index = next(iter(self.selected))
        keys = self.keys(channel)
        return (self.channel(channel), index, keys[index]) if self.channel(channel) and index < len(keys) else None

    # --- editing ---

    def write(self, label: str, new: dict[Id, tuple[Key, ...]], selected=None, merge: str = "") -> None:
        layer = self.layer
        for channel, keys in new.items():
            layer = with_keys(layer, channel, keys)
        if selected is not None:
            self.selected = set(selected)
        self._document.change_layers(label, lambda _: layer, merge, [self.layer])
        if selected is not None:
            self.select(selected)

    def add(self, seconds: float, channel: Id | None = None) -> bool:
        """A keyframe on a curve, normally the active one, at a moment of the project."""
        layer, active = self.layer, self.channel(channel) if channel else self.active
        if not layer or not active or not layer.active(seconds):
            return False
        time, reach = layer.moment(seconds, self._document.project.frame)
        if active.id == SPEED:
            if not layer.ramp:
                self.speed.set_ramp(True)
                layer = self.layer
            before = [key for key in layer.keys if key.time <= time]
            if not before or not (before[-1].bend or before[-1].hold):
                self.speed.add(time, self._document.project.frame)
                return True
        keys = self.keys(active.id)
        new = put_key(keys, time, value_at(keys, time), reach)
        index = min(range(len(new)), key=lambda i: abs(new[i].time - time))
        self.write("Add keyframe", {active.id: new}, {(active.id, index)})
        return True

    def delete(self) -> None:
        new = {channel: tuple(key for i, key in enumerate(self.keys(channel)) if (channel, i) not in self.selected)
               for channel in {channel for channel, _ in self.selected}}
        if new:
            self.write("Delete keyframe", new, set())

    def place(self, seconds: float, value: float, merge: str = "") -> None:
        """Puts the only selected keyframe at a moment of the project."""
        found, layer = self.only, self.layer
        if not found:
            return
        channel, index, key = found
        if channel.id == SPEED:
            self.speed.place_selected(seconds, value, merge)
            return
        keys, frame = self.keys(channel.id), self._document.project.frame
        seconds = min(max(seconds, layer.start), max(layer.start, layer.end - frame))
        time, gap = layer.source_at(seconds), layer.moment(seconds, frame)[1]
        low = keys[index - 1].time + gap if index else float("-inf")
        high = keys[index + 1].time - gap if index + 1 < len(keys) else float("inf")
        time = min(max(time, low), high) if low <= high else key.time
        value = key.value if channel.shape else float(round(min(max(value, channel.low), channel.high), channel.decimals))
        new = dataclasses.replace(key, time=time, value=value)
        self.write("Change keyframe", {channel.id: (*keys[:index], new, *keys[index + 1:])}, merge=merge)

    def moved(self, base: Layer, picked: set[Picked], seconds: float, value, merge: str) -> None:
        """Moves several keyframes of `base` together. value(channel, old) gives
        the new value. They stop before the ones that stay."""
        frame = self._document.project.frame
        groups = {channel: [i for one, i in picked if one == channel] for channel, _ in picked}
        for channel, numbers in groups.items():
            times = [base.time_of(key.time) for key in keys_of(base, channel)]
            for i in numbers:
                low = max([base.start, *(times[j] + frame for j in range(i) if j not in numbers)])
                high = min([max(base.start, base.end - frame), *(times[j] - frame for j in range(i + 1, len(times))
                                                                 if j not in numbers)])
                seconds = max(min(seconds, max(high - times[i], 0.0)), min(low - times[i], 0.0))
        new = {}
        for channel, numbers in groups.items():
            about, keys = self.channel(channel), list(keys_of(base, channel))
            for i in numbers:
                key = keys[i]
                time = base.source_at(base.time_of(key.time) + seconds) if seconds else key.time
                wanted = key.value if about.shape else float(
                    round(min(max(value(channel, key.value), about.low), about.high), about.decimals))
                keys[i] = dataclasses.replace(key, time=time, value=wanted)
            if all(a.time < b.time for a, b in zip(keys, keys[1:])):
                new[channel] = tuple(keys)
        self.write("Move keyframes", new, picked, merge)

    # --- curves ---

    def ways(self) -> list[Picked]:
        """The stretches that a preset goes to: between selected keyframes, or
        else the ones around the playhead."""
        picked = self.selected
        if picked:
            between = [(channel, i) for channel, i in picked if (channel, i + 1) in picked]
            if between:
                return sorted(between, key=str)
            result = []
            for channel, i in picked:  # single ones: the way to the next keyframe
                last = len(self.keys(channel)) - 1
                if last > 0:
                    result.append((channel, min(i, last - 1)))
            return sorted(result, key=str)
        layer = self.layer
        if not layer:
            return []
        time, _ = layer.moment(self._document.now(), self._document.project.frame)
        return [(one.id, i) for one in self.shown for i, (a, b) in enumerate(
            zip(self.keys(one.id), self.keys(one.id)[1:])) if a.time - 1e-6 <= time < b.time - 1e-6]

    def shape(self, name: str) -> bool:
        new: dict[Id, list[Key]] = {}
        for channel, i in self.ways():
            keys = new.setdefault(channel, list(self.keys(channel)))
            keys[i] = shaped(keys[i], name)
        if new:
            self.write("Curve", {channel: tuple(keys) for channel, keys in new.items()})
        return bool(new)

    def smooth(self) -> None:
        """Takes the corner out of the selected keyframes."""
        new: dict[Id, list[Key]] = {}
        for channel, i in self.selected:
            if self._is_shape(channel):
                continue
            keys = new.setdefault(channel, list(self.keys(channel)))
            if 0 < i < len(keys) - 1:
                slope = (keys[i + 1].value - keys[i - 1].value) / (keys[i + 1].time - keys[i - 1].time)
                keys[i] = _turned(keys[i], keys[i + 1], "out", slope)
                keys[i - 1] = _turned(keys[i - 1], keys[i], "in", slope)
        if new:
            self.write("Smooth keyframe", {channel: tuple(keys) for channel, keys in new.items()})

    def joined(self, channel: Id, index: int, keys=None) -> bool:
        """Is it a smooth curve here, without a corner?"""
        keys = keys or self.keys(channel)
        if not 0 < index < len(keys) - 1 or "hold" in (keys[index].ease, keys[index - 1].ease):
            return False
        one, two = _slope(keys[index - 1], keys[index], "in"), _slope(keys[index], keys[index + 1], "out")
        return one is not None and two is not None and abs(one - two) <= 1e-3 * (abs(one) + abs(two)) + 1e-9

    def bend(self, base: Layer, channel: Id, index: int, side: str, x: float, y: float, alone: bool, merge: str) -> None:
        """Puts a handle of a keyframe somewhere, from 0 to 1 on its stretch.
        The other one turns along unless it is `alone`."""
        keys = list(keys_of(base, channel))
        together = not alone and self.joined(channel, index, keys)
        first = index if side == "out" else index - 1
        if not 0 <= first < len(keys) - 1:
            return
        x, y = min(max(x, 0.0), 1.0), min(max(y, -MOST), MOST)
        bend = list(keys[first].handles)
        bend[0 if side == "out" else 2], bend[1 if side == "out" else 3] = x, y
        keys[first] = dataclasses.replace(keys[first], ease="linear", bend=tuple(map(float, bend)))
        if together:
            slope = _slope(keys[first], keys[first + 1], side)
            if slope is not None and side == "out":
                keys[index - 1] = _turned(keys[index - 1], keys[index], "in", slope)
            elif slope is not None:
                keys[index] = _turned(keys[index], keys[index + 1], "out", slope)
        self.write("Change curve", {channel: tuple(keys)}, merge=merge)


def _turned(key: Key, after: Key, side: str, slope: float) -> Key:
    """With a handle that points in a direction; its length in time stays."""
    high = after.value - key.value
    if abs(high) < 1e-9 or key.ease == "hold":
        return key
    bend = list(key.handles)
    part = slope * (after.time - key.time) / high
    if side == "out":
        bend[1] = min(max(part * bend[0], -MOST), MOST)
    else:
        bend[3] = min(max(1 - part * (1 - bend[2]), -MOST), MOST)
    return dataclasses.replace(key, ease="linear", bend=tuple(map(float, bend)))
