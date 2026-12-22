"""From brush strokes to masks, and from one frame's mask to the next one's."""
from typing import NamedTuple

import cv2
import numpy as np

from app.engine.decoder import Picture
from app.roto.brain import SIZE, Answer, Brain, Look, Memory

_ROOM = 2.0  # how much larger than the subject the part is that the AI looks at
_SMALLEST = 448  # pixels of the picture
_POINTS = 5  # per stroke. With many the AI becomes unsure and the edges fray
_ALL_POINTS = 8
_SPECK = 0.004  # of the largest piece


class Stroke(NamedTuple):
    """Places from 0 to 1 in the picture; the radius as a part of its width."""
    add: bool
    points: tuple[tuple[float, float], ...]
    radius: float


class Part(NamedTuple):
    """Of the picture, in its pixels."""
    x: int
    y: int
    width: int
    height: int

    def cut(self, picture: np.ndarray) -> np.ndarray:
        return picture[self.y:self.y + self.height, self.x:self.x + self.width]


def rgb_of(picture: Picture) -> np.ndarray:
    """The way up it is shown."""
    planes = [np.frombuffer(data, np.uint8)[:row * rows].reshape(rows, row) for data, row, rows in picture.planes]
    width, height = picture.width, picture.height
    if picture.kind == "rgba":
        rgba = np.ascontiguousarray(planes[0][:, :width * 4]).reshape(height, width, 4)
        rgb = cv2.cvtColor(rgba, cv2.COLOR_RGBA2RGB)
    else:
        even_width, even_height = width // 2 * 2, height // 2 * 2
        light = np.ascontiguousarray(planes[0][:even_height, :even_width])
        if picture.kind == "nv12":
            color = planes[1][:even_height // 2, :even_width].reshape(even_height // 2, even_width // 2, 2)
        else:
            color = np.dstack([plane[:even_height // 2, :even_width // 2] for plane in planes[1:]])
        rgb = cv2.cvtColorTwoPlane(light, np.ascontiguousarray(color), cv2.COLOR_YUV2RGB_NV12)
    return np.ascontiguousarray(np.rot90(rgb, picture.turn)) if picture.turn else rgb


# --- painting without the AI ---

def painted(stroke: Stroke, size: tuple[int, int], soft: bool = True) -> np.ndarray:
    """How much of each pixel a stroke covers, 0 to 255."""
    width, height = size
    radius = max(stroke.radius * width, 0.5)
    result = np.zeros((height, width), np.uint8)
    places = np.round(np.float32(stroke.points) * (width, height) * 16 - 8).astype(np.int32)
    if len(places) > 1:
        cv2.polylines(result, [places.reshape(-1, 1, 2)], False, 255, max(1, round(radius * 2)), cv2.LINE_AA, 4)
    for place in (places[0], places[-1]):
        cv2.circle(result, tuple(int(n) for n in place), round(radius * 16), 255, -1, cv2.LINE_AA, 4)
    return cv2.GaussianBlur(result, (0, 0), min(radius * 0.12, 3.0)) if soft and radius > 4 else result


def touched(mask: np.ndarray, stroke: Stroke) -> np.ndarray:
    cover = painted(stroke, (mask.shape[1], mask.shape[0]))
    return np.maximum(mask, cover) if stroke.add else np.minimum(mask, 255 - cover)


# --- what the AI looks at ---

def part_around(mask: np.ndarray | None, picture: np.ndarray, old: Part | None = None) -> Part:
    """The subject with room around it: more detail than the whole picture. Its
    size changes rarely, because the AI compares with earlier frames."""
    height, width = picture.shape[:2]
    whole = Part(0, 0, width, height)
    box = cv2.boundingRect(mask) if mask is not None else (0, 0, 0, 0)
    if not box[2] or not box[3]:
        return whole
    across, down = width / mask.shape[1], height / mask.shape[0]
    size = max(box[2] * across, box[3] * down) * _ROOM
    if old and old.width < width and 0.75 < size / old.width < 1.3:
        size = old.width
    size = round(max(size, _SMALLEST))
    if size >= min(width, height) * 1.25:
        return whole
    wide, high = min(size, width), min(size, height)
    x = (box[0] + box[2] / 2) * across - wide / 2
    y = (box[1] + box[3] / 2) * down - high / 2
    return Part(round(min(max(x, 0), width - wide)), round(min(max(y, 0), height - high)), wide, high)


def _scaled(part: Part, picture: np.ndarray, size: tuple[int, int]) -> tuple[int, int, int, int]:
    """The same part in a mask: left, top, right, bottom."""
    across, down = size[0] / picture.shape[1], size[1] / picture.shape[0]
    left, top = round(part.x * across), round(part.y * down)
    return left, top, max(left + 1, round((part.x + part.width) * across)), max(top + 1, round((part.y + part.height) * down))


def mask_from(levels: np.ndarray, part: Part, picture: np.ndarray, size: tuple[int, int]) -> np.ndarray:
    """In the size of the masks, with an edge that is one pixel wide."""
    left, top, right, bottom = _scaled(part, picture, size)
    large = cv2.resize(levels, (right - left, bottom - top), interpolation=cv2.INTER_LINEAR)
    slope = cv2.magnitude(cv2.Sobel(large, cv2.CV_32F, 1, 0, scale=1 / 8), cv2.Sobel(large, cv2.CV_32F, 0, 1, scale=1 / 8))
    cover = np.clip(0.5 + large / np.maximum(slope, 1e-3), 0, 1)
    result = np.zeros((size[1], size[0]), np.uint8)
    result[top:min(bottom, size[1]), left:min(right, size[0])] = (
        cover[:size[1] - top, :size[0] - left] * 255 + 0.5).astype(np.uint8)
    return result


def levels_from(mask: np.ndarray, part: Part, picture: np.ndarray) -> np.ndarray:
    """A finished mask the way the AI's memory wants it."""
    left, top, right, bottom = _scaled(part, picture, (mask.shape[1], mask.shape[0]))
    piece = cv2.resize(mask[top:bottom, left:right], (SIZE, SIZE), interpolation=cv2.INTER_LINEAR)
    return np.where(piece >= 128, np.float32(10), np.float32(-10))


def without_specks(mask: np.ndarray) -> np.ndarray:
    """No tiny islands and no tiny holes."""
    result = mask
    for inside in (True, False):
        shape = ((result >= 128) == inside).astype(np.uint8)
        count, pieces, facts, _ = cv2.connectedComponentsWithStats(shape, connectivity=8 if inside else 4)
        if count <= 2:
            continue
        areas = facts[1:, cv2.CC_STAT_AREA]
        subject = max(int((mask >= 128).sum()), 1)
        tiny = np.flatnonzero(areas < max((areas.max() if inside else subject) * _SPECK * (1 if inside else 0.25), 12)) + 1
        if len(tiny):
            if result is mask:
                result = mask.copy()
            spots = cv2.dilate(np.isin(pieces, tiny).astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
            result[spots & (pieces != (int(areas.argmax()) + 1))] = 0 if inside else 255
    return result


# --- strokes that the AI completes ---

def _spread(points, count: int) -> list[tuple[float, float]]:
    """Evenly along a stroke."""
    points = np.float64(points)
    if len(points) < 2:
        return [tuple(points[0])]
    far = np.concatenate([[0], np.cumsum(np.hypot(*np.diff(points, axis=0).T))])
    count = 1 if far[-1] < 1e-4 else count
    places = np.linspace(0.04, 0.96, count) * far[-1] if count > 1 else [far[-1] / 2]
    return [(float(np.interp(place, far, points[:, 0])), float(np.interp(place, far, points[:, 1]))) for place in places]


def _points_of(strokes: list[Stroke], add: bool) -> list[tuple[float, float]]:
    """Of the latest strokes of one kind."""
    same = [stroke for stroke in strokes if stroke.add == add][-_ALL_POINTS // 2:]
    count = min(_POINTS, _ALL_POINTS // max(len(same), 1))
    return [point for stroke in same for point in _spread(stroke.points, count)]


def deep_points(mask: np.ndarray, count: int) -> list[tuple[float, float]]:
    """Places well inside a mask, away from each other."""
    inside = cv2.distanceTransform((mask >= 128).astype(np.uint8), cv2.DIST_L2, 5)
    height, width = mask.shape
    result = []
    for _ in range(count):
        _, depth, _, (x, y) = cv2.minMaxLoc(inside)
        if depth < 2:
            break
        result.append(((x + 0.5) / width, (y + 0.5) / height))
        cv2.circle(inside, (x, y), max(int(depth * 1.5), width // 40), 0, -1)
    return result


def _ask(brain: Brain, look: Look, part: Part, picture: np.ndarray, size, wanted, unwanted) -> tuple[Answer, np.ndarray]:
    height, width = picture.shape[:2]
    places = [((x * width - part.x) / part.width, (y * height - part.y) / part.height) for x, y in (*wanted, *unwanted)]
    labels = [1] * len(wanted) + [0] * len(unwanted)
    inside = [i for i, (x, y) in enumerate(places) if 0 <= x <= 1 and 0 <= y <= 1]
    answer = brain.answer(look, [places[i] for i in inside], [labels[i] for i in inside])
    return answer, mask_from(answer.levels, part, picture, size)


def _pieces_at(shape: np.ndarray, cover: np.ndarray) -> np.ndarray:
    """The pieces of a shape that a stroke touches."""
    _, pieces = cv2.connectedComponents(shape.astype(np.uint8), connectivity=8)
    touched_ones = np.unique(pieces[(cover > 127) & shape])
    return np.isin(pieces, touched_ones[touched_ones > 0])


def select(brain: Brain, picture: np.ndarray, size: tuple[int, int], strokes: list[Stroke],
           old: np.ndarray | None) -> np.ndarray:
    """The mask after the last of the `strokes`. What an earlier mask had right
    elsewhere stays as it is."""
    new = strokes[-1]
    wanted, unwanted = _points_of(strokes, True), _points_of(strokes, False)
    cover = painted(new, size, soft=False)
    if old is None or not (old >= 128).any():
        if not new.add:
            return np.zeros((size[1], size[0]), np.uint8)
        whole = Part(0, 0, picture.shape[1], picture.shape[0])
        _, mask = _ask(brain, brain.look(picture), whole, picture, size, wanted, unwanted)
        part = part_around(np.maximum(mask, cover), picture)
        if part != whole:  # once more, with more detail
            _, mask = _ask(brain, brain.look(part.cut(picture)), part, picture, size, wanted, unwanted)
        return without_specks(mask)
    part = part_around(np.maximum(old, cover), picture)
    look = brain.look(part.cut(picture))
    if new.add:
        _, all_of_it = _ask(brain, look, part, picture, size, wanted + deep_points(old, 3), unwanted)
        _, only_this = _ask(brain, look, part, picture, size, _spread(new.points, _POINTS), unwanted)
        fresh = np.maximum(all_of_it, only_this)
        extra = _pieces_at((fresh >= 128) & (old < 128), cover)
        if (extra & (cover > 127)).sum() < 0.5 * ((old < 128) & (cover > 127)).sum():
            return np.maximum(old, cover)  # it doesn't understand what is meant, so take it literally
        near = cv2.dilate(extra.astype(np.uint8), np.ones((5, 5), np.uint8)) > 0
        return without_specks(np.where(near, np.maximum(old, fresh), old))
    keep = deep_points(np.where(cover > 0, 0, old).astype(np.uint8), 4)
    _, rest = _ask(brain, look, part, picture, size, wanted + keep, unwanted)
    _, this = _ask(brain, look, part, picture, size, _spread(new.points, _POINTS), keep)
    inside = (old >= 128) & (cover > 127)
    choices = []
    for left in (rest, 255 - this):  # what it would leave out, or what it sees under the stroke
        piece = _pieces_at((old >= 128) & (left < 128), cover)
        if (piece & inside).sum() >= 0.5 * inside.sum() and piece.sum() <= 0.6 * (old >= 128).sum():
            choices.append((int(piece.sum()), piece, left))
    if not choices:
        return np.minimum(old, 255 - cover)  # take it literally
    _, gone, rest = min(choices, key=lambda choice: choice[0])
    near = cv2.dilate(gone.astype(np.uint8), np.ones((5, 5), np.uint8)) > 0
    return without_specks(np.minimum(np.where(near, np.minimum(old, rest), old), 255 - cover))


# --- from frame to frame ---

class Follower:
    """Finds the subject again in one picture after the other."""

    def __init__(self, brain: Brain, size: tuple[int, int]):
        self._brain, self._size = brain, size
        self._memories: list[Memory] = []
        self._part: Part | None = None
        self._last: np.ndarray | None = None

    def begin(self, picture: np.ndarray, mask: np.ndarray) -> None:
        """Starts over from a mask that is right."""
        self._part = part_around(mask, picture)
        look = self._brain.look(self._part.cut(picture))
        levels = levels_from(mask, self._part, picture)
        empty = not (mask >= 128).any()
        piece = np.where(levels > 0, 255, 0).astype(np.uint8)
        points = deep_points(piece, 3)
        pointer = self._brain.answer(look, points, [1] * len(points)).pointer
        self._memories = [self._brain.remember(look, levels, pointer, -10.0 if empty else 10.0, True)]
        self._last = mask

    def step(self, picture: np.ndarray) -> tuple[np.ndarray, bool]:
        """The mask in the next picture, and whether the subject is in sight."""
        self._part = part_around(self._last, picture, self._part)
        look = self._brain.look(self._part.cut(picture))
        answer = self._brain.answer(look, memories=self._memories)
        seen = answer.seen > 0
        levels = answer.levels if seen else np.full_like(answer.levels, -10.0)
        self._memories.append(self._brain.remember(look, levels, answer.pointer, answer.seen))
        self._memories = self._brain.forget(self._memories)
        mask = without_specks(mask_from(levels, self._part, picture, self._size))
        self._last = mask
        return mask, seen and bool((mask >= 128).any())
