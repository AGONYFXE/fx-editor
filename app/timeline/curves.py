"""The way from one keyframe to the next, shaped by two handles.

A bend is (x1, y1, x2, y2): the places of both handles, where 0, 0 is the first
keyframe and 1, 1 the next one. The same numbers are used on websites and in
other editors. x stays between 0 and 1, or time would run backwards."""
from functools import lru_cache

import numpy as np

Bend = tuple[float, float, float, float]

LINEAR: Bend = (1 / 3, 1 / 3, 2 / 3, 2 / 3)
EASE: Bend = (1 / 3, 0.0, 2 / 3, 1.0)  # exactly the curve of "ease" without handles
PRESETS: tuple[tuple[str, str, str, Bend], ...] = (
    ("easy", "Easy Ease", "Slow start and slow end", EASE),
    ("in", "Ease In", "Slow start, fast end", (0.5, 0.0, 0.85, 0.7)),
    ("out", "Ease Out", "Fast start, slow end", (0.15, 0.3, 0.5, 1.0)),
    ("sharp", "Sharp", "Very slow start and end, very fast middle", (0.85, 0.0, 0.15, 1.0)),
    ("over", "Overshoot", "Goes a little too far, then settles", (0.34, 1.56, 0.64, 1.0)))
MOST = 20.0  # how far a handle may go up or down


def good(bend) -> bool:
    """Can this be used? An empty one means: no handles."""
    return bend == () or len(bend) == 4 and all(type(part) is float for part in bend) \
        and 0 <= bend[0] <= 1 and 0 <= bend[2] <= 1 and abs(bend[1]) <= MOST and abs(bend[3]) <= MOST


@lru_cache(1024)
def _line(bend: Bend) -> tuple[np.ndarray, np.ndarray]:
    t = np.linspace(0, 1, 2049)
    a, b, c = 3 * (1 - t) ** 2 * t, 3 * (1 - t) * t * t, t ** 3
    return np.maximum.accumulate(a * bend[0] + b * bend[2] + c), a * bend[1] + b * bend[3] + c


def bent(bend: Bend, part):
    """How far the value is, at a part of the time from 0 to 1. Also for arrays."""
    return np.interp(part, *_line(bend))


def cut(bend: Bend, part: float) -> tuple[Bend, Bend]:
    """Both halves of a curve that gets another keyframe in between."""
    x, _ = _line(bend)
    t = float(np.interp(part, x, np.linspace(0, 1, len(x))))
    points = [np.array(p, float) for p in ((0, 0), bend[:2], bend[2:], (1, 1))]
    left, right = [points[0]], [points[-1]]
    while len(points) > 1:
        points = [one + (two - one) * t for one, two in zip(points, points[1:])]
        left.append(points[0])
        right.insert(0, points[-1])

    def within(line) -> Bend:
        size = line[3] - line[0]
        size = np.where(abs(size) < 1e-9, 1e-9, size)
        values = [(point - line[0]) / size for point in line[1:3]]
        return tuple(float(np.clip(value, 0, 1) if i % 2 == 0 else np.clip(value, -MOST, MOST))
                     for i, value in enumerate(np.concatenate(values)))
    return within(left), within(right)
