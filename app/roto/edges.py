"""Finishes the edge of a mask: steadier, smoother, larger or smaller, softer.

All of it works on the distance to the edge, in pixels, positive inside. There
a softer or larger shape is only a little arithmetic, and the shape between two
frames is the mean of both."""
from typing import NamedTuple

import cv2
import numpy as np

_FAR = 400.0  # distances beyond this don't matter
_SOFT = 8.0  # from this feather on, half the size looks the same and is four times quicker


class Finish(NamedTuple):
    """Sizes in pixels of the mask."""
    feather: float = 0.0
    smooth: float = 0.0
    grow: float = 0.0
    steady: float = 0.0  # 0 to 1

    @property
    def nothing(self) -> bool:
        return not (self.feather > 0 or self.smooth > 0 or self.grow or self.steady > 0)


def at_half(finish: Finish) -> bool:
    return finish.feather >= _SOFT


def halved(mask: np.ndarray) -> np.ndarray:
    return cv2.resize(mask, ((mask.shape[1] + 1) // 2, (mask.shape[0] + 1) // 2), interpolation=cv2.INTER_AREA)


def half_of(finish: Finish) -> Finish:
    return Finish(finish.feather / 2, finish.smooth / 2, finish.grow / 2, finish.steady)


def _distance(mask: np.ndarray) -> np.ndarray:
    inside = (mask >= 128).astype(np.uint8)
    result = cv2.distanceTransform(inside, cv2.DIST_L2, 5) - cv2.distanceTransform(1 - inside, cv2.DIST_L2, 5)
    result -= np.sign(result) * 0.5
    part = (mask > 0) & (mask < 255)  # the pixels that the edge goes through
    near = part & (np.abs(result) <= 1.5)
    result[near] = mask[near].astype(np.float32) / 255 - 0.5
    return np.clip(result, -_FAR, _FAR)


def _middle(mask: np.ndarray) -> tuple[float, float] | None:
    moments = cv2.moments(mask)
    return (moments["m10"] / moments["m00"], moments["m01"] / moments["m00"]) if moments["m00"] > 0 else None


def _moved(values: np.ndarray, across: float, down: float) -> np.ndarray:
    if abs(across) < 0.05 and abs(down) < 0.05:
        return values
    return cv2.warpAffine(values, np.float32([[1, 0, across], [0, 1, down]]), (values.shape[1], values.shape[0]),
                          flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)


class Shape(NamedTuple):
    """What takes time to find out about a mask. Worth keeping for the next frames."""
    distance: np.ndarray
    middle: tuple[float, float] | None
    box: tuple[int, int, int, int] | None  # left, top, right, bottom of the subject


def shape_of(mask: np.ndarray) -> Shape:
    left, top, width, height = cv2.boundingRect(mask)
    if not width or not height:
        return Shape(np.full(mask.shape, -_FAR, np.float32), None, None)
    return Shape(_distance(mask), _middle(mask), (left, top, left + width, top + height))


def _around(boxes, size: tuple[int, int], room: float) -> tuple[slice, slice] | None:
    """The part of the picture where anything happens."""
    boxes = [box for box in boxes if box]
    if not boxes:
        return None
    height, width = size
    room = int(room) + 4
    return (slice(max(0, min(box[1] for box in boxes) - room), min(height, max(box[3] for box in boxes) + room)),
            slice(max(0, min(box[0] for box in boxes) - room), min(width, max(box[2] for box in boxes) + room)))


def steadied(shape: Shape, others: list[Shape], steady: float) -> Shape:
    """Calmer, with the shapes of neighboring frames."""
    others = [other for other in others if other.middle and other.distance.shape == shape.distance.shape]
    if steady <= 0 or not shape.middle or not others:
        return shape
    boxes = [shape.box, *(other.box for other in others)]
    place = _around(boxes, shape.distance.shape, 2)
    here = shape.distance[place]
    total = here.copy()
    for other in others:
        total += _moved(other.distance[place], shape.middle[0] - other.middle[0], shape.middle[1] - other.middle[1])
    distance = shape.distance.copy()
    distance[place] = here + (total / (len(others) + 1) - here) * steady
    box = min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)
    return Shape(distance, shape.middle, box)


def softened(shape: Shape, finish: Finish, after: Shape | None = None, part: float = 0.0) -> np.ndarray:
    """The finished mask. `after` and `part`: the next frame's shape and how far it is to it."""
    result = np.zeros(shape.distance.shape, np.uint8)
    place = _around([shape.box, after.box if after else None], result.shape,
                    max(finish.grow, 0) + finish.feather + finish.smooth * 3)
    if place is None:
        return result
    distance = shape.distance[place]
    if after:
        other = after.distance[place]
        if shape.middle and after.middle:
            way = after.middle[0] - shape.middle[0], after.middle[1] - shape.middle[1]
            distance = _moved(distance, way[0] * part, way[1] * part)
            other = _moved(other, -way[0] * (1 - part), -way[1] * (1 - part))
        distance = cv2.addWeighted(distance, 1 - part, other, part, 0)
    if finish.smooth > 0:
        reach = finish.smooth * 3
        distance = cv2.GaussianBlur(np.clip(distance, -reach, reach), (0, 0), finish.smooth, borderType=cv2.BORDER_REPLICATE)
    level = cv2.add(cv2.multiply(distance, 1 / max(1.0, finish.feather)), 0.5 + finish.grow / max(1.0, finish.feather))
    level = cv2.min(cv2.max(level, 0.0), 1.0)
    if finish.feather > 1:
        level = cv2.multiply(cv2.multiply(level, level), cv2.add(cv2.multiply(level, -2.0), 3.0))
    result[place] = cv2.multiply(level, 255.0, dtype=cv2.CV_8U)
    return result


def finished(mask: np.ndarray, finish: Finish, after: np.ndarray | None = None, part: float = 0.0,
             around: tuple[np.ndarray, ...] = ()) -> np.ndarray:
    """All at once, for a single mask. A very soft one comes at half the size."""
    between = after is not None and part > 0 and after.shape == mask.shape
    if finish.nothing and not between:
        return mask
    if at_half(finish):
        mask, around, finish = halved(mask), tuple(map(halved, around)), half_of(finish)
        after = halved(after) if between else None
    shape = steadied(shape_of(mask), [shape_of(other) for other in around], finish.steady)
    return softened(shape, finish, shape_of(after) if between else None, part)
