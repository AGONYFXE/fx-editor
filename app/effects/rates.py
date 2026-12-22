"""Speeds and frequencies with keyframes.

Something that turns twice as fast from now on goes on from where it is. So it
isn't "time x speed" that counts, or everything would race while the speed
changes, but how far it has come: the sum of the speed over time."""
from functools import lru_cache

import numpy as np

from app.effects.model import Key, value_at, values_over
from app.project.model import Layer

KEYS = ("speed", "band_speed", "drift_x", "drift_y", "walk", "grain_speed", "wave_speed", "grad_speed", "tex_speed")  # numbers that are something per second
_STEPS = 240  # per second
_MOST = 400_000


@lru_cache(64)
def _line(keys: tuple[Key, ...], source: tuple[float, ...], output: tuple[float, ...]) -> tuple[np.ndarray, np.ndarray]:
    """Moments, in seconds on the timeline since the file began, and how far it has come there."""
    def moment(time: float) -> float:
        return float(np.interp(time, source, output)) - output[0] if source else time
    first, last = min(0.0, moment(keys[0].time)), max(0.0, moment(keys[-1].time))
    times = np.linspace(first, last, min(_MOST, int((last - first) * _STEPS) + 2))
    values = values_over(keys, np.interp(times + output[0], output, source) if source else times)
    way = np.concatenate([[0.0], np.cumsum((values[1:] + values[:-1]) / 2 * np.diff(times))])
    return times, way - np.interp(0.0, times, way)


def extra(keys: tuple[Key, ...], layer: Layer, seconds: float, time: float) -> float:
    """What has to be added to "time x speed". `time` is in the original file."""
    if layer.endless:
        source = output = ()
    else:
        source, output = layer.time_table
    since = seconds - layer.time_of(0.0)
    times, way = _line(keys, source, output)
    come = float(np.interp(since, times, way))
    if since > times[-1]:
        come += (since - times[-1]) * keys[-1].value
    elif since < times[0]:
        come += (since - times[0]) * keys[0].value
    return come - since * value_at(keys, time)
