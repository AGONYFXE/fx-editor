"""What an effect on a layer consists of: its settings, and keyframes for the
ones that move. Like the project, nothing here ever changes in place."""
import dataclasses
import math
from dataclasses import dataclass
from functools import lru_cache
from typing import NamedTuple

import numpy as np

from app.effects.shapes import SHAPES as DRAWN, is_shape
from app.timeline.curves import EASE, LINEAR, PRESETS, bent, cut

EASES = (("linear", "Linear"), ("ease", "Ease"), ("hold", "Hold"))
EASE_KEYS = tuple(key for key, _ in EASES)
# The same with the other presets, for choosing. "ease" is Easy Ease.
SHAPES = (("linear", "Linear"), ("ease", "Easy Ease"), ("hold", "Hold"),
          *((key, name) for key, name, _, _ in PRESETS[1:]))
_BENDS = {key: bend for key, _, _, bend in PRESETS[1:]}
MAX_EFFECTS = 40


class Param(NamedTuple):
    """One setting. Numbers and shapes can have keyframes."""
    key: str
    name: str
    kind: str  # number, choice, check, color, or a shape: path or mesh
    default: object
    low: float = 0.0
    high: float = 100.0
    slider: tuple[float, float] = (0.0, 100.0)  # typing may go further than the slider
    suffix: str = ""
    decimals: int = 1
    options: tuple[tuple[str, str], ...] = ()
    group: str = ""
    tip: str = ""

    def accepts(self, value) -> bool:
        if self.kind == "number":
            return type(value) is float and self.low <= value <= self.high
        if self.kind == "check":
            return type(value) is bool
        if self.kind == "choice":
            return value in [key for key, _ in self.options]
        if self.kind in DRAWN:
            return isinstance(value, DRAWN[self.kind]) and value.fine
        return (isinstance(value, str) and len(value) == 7 and value[0] == "#"
                and all(letter in "0123456789abcdefABCDEF" for letter in value[1:]))


class Kind(NamedTuple):
    """One effect of the library."""
    key: str
    name: str
    group: str
    tip: str
    params: tuple[Param, ...]
    point: tuple[str, str] | None = None  # settings that are a place, to drag in the preview
    hint: str = ""

    def param(self, key: str) -> Param | None:
        return next((param for param in self.params if param.key == key), None)


@dataclass(frozen=True)
class Key:
    time: float  # in the original file, like the keyframes of a speed ramp
    value: float  # or a shape
    ease: str = "linear"  # how it goes on to the next one
    bend: tuple[float, ...] = ()  # the handles on the way to the next one; they replace linear and ease

    def way(self, part):
        """How far it is at a part of the way to the next one, 0 to 1."""
        if self.ease == "hold":
            return part * 0.0
        if self.bend:
            return bent(self.bend, part)
        return part * part * (3 - 2 * part) if self.ease == "ease" else part

    @property
    def handles(self) -> tuple[float, float, float, float]:
        return self.bend or (EASE if self.ease == "ease" else LINEAR)


def shape_of(key: Key) -> str:
    """Its name in SHAPES, or nothing for a curve made by hand."""
    if key.ease == "hold" or not key.bend:
        return key.ease
    return next((name for name, bend in _BENDS.items() if max(abs(a - b) for a, b in zip(bend, key.bend)) < 1e-6), "")


def shaped(key: Key, shape: str) -> Key:
    if shape in _BENDS:
        return dataclasses.replace(key, ease="linear", bend=_BENDS[shape])
    return dataclasses.replace(key, ease=shape, bend=())


def toggled(keys: tuple[Key, ...], time: float, reach: float) -> tuple[Key, ...]:
    """Adds a keyframe on the curve, or removes the one that is there."""
    left = tuple(key for key in keys if abs(key.time - time) >= reach)
    return left if len(left) < len(keys) else put_key(keys, time, value_at(keys, time), reach)


@dataclass(frozen=True)
class Effect:
    id: int  # used once per layer
    kind: str
    on: bool = True
    values: tuple[tuple[str, object], ...] = ()  # a number, or a tuple of keyframes

    def raw(self, key: str):
        return next((value for name, value in self.values if name == key), None)

    def keys(self, key: str) -> tuple[Key, ...]:
        value = self.raw(key)
        return value if isinstance(value, tuple) else ()

    @property
    def animated(self) -> bool:
        return any(isinstance(value, tuple) for _, value in self.values)

    def change(self, **values) -> "Effect":
        return dataclasses.replace(self, **values)

    def with_value(self, key: str, value) -> "Effect":
        if is_shape(value):
            value = value.kept()
        elif isinstance(value, tuple) and value and is_shape(value[0].value):
            value = tuple(dataclasses.replace(one, value=one.value.kept()) for one in value)
        return self.change(values=tuple((name, value if name == key else old) for name, old in self.values))

    def at(self, key: str, time: float):
        """A setting at a moment of the original."""
        value = self.raw(key)
        return value_at(value, time) if isinstance(value, tuple) else value

    def put(self, key: str, time: float, value: float, near: float) -> "Effect":
        """Sets a number: in its keyframe at this moment, if it has keyframes."""
        keys = self.keys(key)
        if not keys:
            return self.with_value(key, value)
        return self.with_value(key, put_key(keys, time, value, near))

    def moved(self, seconds: float) -> "Effect":
        """All keyframes earlier or later."""
        return self.change(values=tuple(
            (name, tuple(dataclasses.replace(k, time=k.time + seconds) for k in value)
             if isinstance(value, tuple) else value) for name, value in self.values))


def _between(one, two, part: float):
    return one.mixed(two, part) if is_shape(one) else one + (two - one) * part


def value_at(keys: tuple[Key, ...], time: float) -> float:
    if time <= keys[0].time:
        return keys[0].value
    for one, two in zip(keys, keys[1:]):
        if time < two.time:
            return _between(one.value, two.value, float(one.way((time - one.time) / (two.time - one.time))))
    return keys[-1].value


def values_over(keys: tuple[Key, ...], times: np.ndarray) -> np.ndarray:
    """value_at for many moments."""
    result = np.full(len(times), float(keys[-1].value))
    result[times <= keys[0].time] = keys[0].value
    for one, two in zip(keys, keys[1:]):
        inside = (times > one.time if one is keys[0] else times >= one.time) & (times < two.time)
        result[inside] = one.value + (two.value - one.value) * one.way((times[inside] - one.time) / (two.time - one.time))
    return result


def put_key(keys: tuple[Key, ...], time: float, value: float, near: float) -> tuple[Key, ...]:
    """Changes the keyframe at this moment, or adds one. A new one that lies on
    the curve leaves its shape alone."""
    old = next((key for key in keys if abs(key.time - time) < near), None)
    if old:
        return tuple(dataclasses.replace(key, value=value) if key is old else key for key in keys)
    new, result = Key(time, value, keys[0].ease), list(keys)
    for index, (one, two) in enumerate(zip(keys, keys[1:])):
        if one.time < time < two.time:
            new = dataclasses.replace(new, ease=one.ease)
            if one.ease != "hold" and (one.bend or one.ease == "ease"):
                first, second = cut(one.handles, (time - one.time) / (two.time - one.time))
                old_value = value_at(keys, time)
                if value != old_value if is_shape(value) else abs(value - old_value) > 1e-3 * max(1.0, abs(two.value - one.value)):
                    first = second = one.bend  # it goes somewhere else now; only the kind of curve stays
                result[index] = dataclasses.replace(one, bend=first)
                new = dataclasses.replace(new, bend=second)
    if time > keys[-1].time:
        new = dataclasses.replace(new, ease=keys[-1].ease, bend=keys[-1].bend)
    return tuple(sorted((*result, new), key=lambda key: key.time))


# --- chance that is the same every time, so that an export looks like the preview ---

@lru_cache(4096)
def chance(seed: int, number: int) -> float:
    """-1 to 1."""
    x = (number * 374761393 + seed * 668265263 + 1013904223) & 0xFFFFFFFF
    x = ((x ^ x >> 13) * 1274126177) & 0xFFFFFFFF
    x = ((x ^ x >> 15) * 2246822519) & 0xFFFFFFFF
    return (x ^ x >> 16) / 0xFFFFFFFF * 2 - 1


def wobble(seed: int, place: float) -> float:
    """Smooth chance: goes through a new value at every whole number."""
    whole = math.floor(place)
    part = place - whole
    a, b, c, d = (chance(seed, whole + i) for i in (-1, 0, 1, 2))
    return b + part * ((c - a) / 2 + part * (a - 2.5 * b + 2 * c - d / 2 + part * (1.5 * (b - c) + (d - a) / 2)))
