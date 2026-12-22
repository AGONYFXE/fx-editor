"""Speed control: one speed, or a ramp made of keyframes.

Keyframes sit at moments of the original video, so trimming doesn't move them.
Everything else follows from one question: which moment of the original belongs
to a moment of the result? `SpeedCurve.table` answers it.
"""
import bisect
from dataclasses import dataclass, replace as changed

import numpy as np

from app.timeline.curves import EASE, LINEAR, bent

MIN_SPEED, MAX_SPEED = 0.05, 10.0
PRESETS = (0.1, 0.25, 0.5, 1, 1.5, 2, 4)
STEPS = 400  # table rows per transition; keeps errors far below one frame


def clamp_speed(speed: float) -> float:
    return min(max(speed, MIN_SPEED), MAX_SPEED)


@dataclass(frozen=True)
class Keyframe:
    time: float
    speed: float
    ease: bool = True  # the way to the next keyframe: ease in/out, or a straight line
    bend: tuple[float, ...] = ()  # the handles on that way; they replace both
    hold: bool = False  # no way at all: it jumps when the next one comes

    @property
    def handles(self) -> tuple[float, float, float, float]:
        return self.bend or (EASE if self.ease else LINEAR)


@dataclass(frozen=True)
class SpeedCurve:
    """Without keyframes, `speed` is used everywhere. With them, the first and
    last one also count for everything before and after."""
    speed: float = 1.0
    keys: tuple[Keyframe, ...] = ()

    @property
    def is_normal(self) -> bool:
        return all(abs(speed - 1) < 1e-6 for speed in self._speeds())

    @property
    def is_constant(self) -> bool:
        speeds = self._speeds()
        return max(speeds) - min(speeds) < 1e-6

    @property
    def fastest(self) -> float:
        return max(self._speeds())

    @property
    def slowest(self) -> float:
        return min(self._speeds())

    def _speeds(self) -> list[float]:
        return [key.speed for key in self.keys] or [self.speed]

    def speed_at(self, seconds: float) -> float:
        keys = self.keys
        if not keys:
            return self.speed
        after = bisect.bisect_right(keys, seconds, key=lambda key: key.time)
        if after == 0:
            return keys[0].speed
        if after == len(keys):
            return keys[-1].speed
        left, right = keys[after - 1], keys[after]
        return float(_between(left, right, (seconds - left.time) / (right.time - left.time)))

    def table(self, start: float, end: float) -> tuple[np.ndarray, np.ndarray]:
        """Matching moments: of the original, and of the result (from 0)."""
        edges = [start, *(key.time for key in self.keys if start < key.time < end), end]
        source, output = [np.array([start])], [np.array([0.0])]
        for left, right in zip(edges, edges[1:]):
            steps = 1 if abs(self.speed_at(left) - self.speed_at((left + right) / 2)) < 1e-9 \
                and abs(self.speed_at(left) - self.speed_at(right)) < 1e-9 else STEPS
            times = np.linspace(left, right, steps + 1)
            middles = (times[1:] + times[:-1]) / 2
            # Up to the next keyframe, but without it: a held speed jumps there.
            slow, slow_middle = 1 / self.speeds(np.minimum(times, np.nextafter(right, left))), 1 / self.speeds(middles)
            lengths = np.diff(times) * (slow[1:] + 4 * slow_middle + slow[:-1]) / 6  # Simpson's rule
            source.append(times[1:])
            output.append(output[-1][-1] + np.cumsum(lengths))
        return np.concatenate(source), np.concatenate(output)

    def speeds(self, times: np.ndarray) -> np.ndarray:
        """speed_at for many moments."""
        keys = self.keys
        if not keys:
            return np.full(len(times), float(self.speed))
        result = np.full(len(times), float(keys[-1].speed))
        result[times < keys[0].time] = keys[0].speed
        for left, right in zip(keys, keys[1:]):
            inside = (times >= left.time) & (times < right.time)
            result[inside] = _between(left, right, (times[inside] - left.time) / (right.time - left.time))
        return result

    def output_length(self, start: float, end: float) -> float:
        return float(self.table(start, end)[1][-1]) if end > start else 0.0

    # --- editing; each returns a new curve ---

    def with_key(self, key: Keyframe, replace: int | None = None, gap: float = 0.001) -> tuple["SpeedCurve", int]:
        """Adds a keyframe or replaces one, and says where it ended up. A moved
        keyframe stops before its neighbours."""
        key = changed(key, speed=clamp_speed(key.speed))
        keys = list(self.keys)
        if replace is None:
            for index, old in enumerate(keys):
                if abs(old.time - key.time) < gap:
                    keys[index] = changed(key, time=old.time)
                    return SpeedCurve(self.speed, tuple(keys)), index
            index = bisect.bisect(keys, key.time, key=lambda old: old.time)
            keys.insert(index, key)
        else:
            index = replace
            low = keys[index - 1].time + gap if index > 0 else 0.0
            high = keys[index + 1].time - gap if index + 1 < len(keys) else float("inf")
            keys[index] = changed(key, time=max(low, min(key.time, high)))
        return SpeedCurve(self.speed, tuple(keys)), index

    def without_key(self, index: int) -> "SpeedCurve":
        keys = self.keys[:index] + self.keys[index + 1:]
        return SpeedCurve(self.speed if keys else self.keys[index].speed, keys)


def _between(left: Keyframe, right: Keyframe, part):
    if left.hold:
        part = part * 0.0
    elif left.bend:  # may go too far on purpose, but not beyond what is possible
        return np.clip(left.speed + (right.speed - left.speed) * bent(left.bend, part), MIN_SPEED, MAX_SPEED)
    elif left.ease:
        part = part * part * (3 - 2 * part)
    return left.speed + (right.speed - left.speed) * part


@dataclass(frozen=True)
class Remap:
    """Speed changes as an export needs them."""
    curve: SpeedCurve
    blend: bool = False  # slowed parts without AI: mix neighbouring frames instead of repeating them
    mute_below: float = 0.25  # no sound where the video is slower than this; 0 = always sound
