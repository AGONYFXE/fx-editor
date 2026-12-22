"""Follows small patterns through a video, to a fraction of a pixel.

Each target has a pattern (the inner box) and a search area (the outer box).
In every frame the pattern of the frame before is looked for in the search
area. The result is then refined against the first pattern, which is allowed to
turn, grow and lean, so that small errors don't add up. Only when the first
pattern no longer looks like what is there, a new one takes its place."""
from dataclasses import dataclass

import cv2
import numpy as np

from app.engine.decoder import Picture

WORK = 28  # half the pattern's size while searching, in pixels, at most
LOST = 0.5  # less alike than this: the target is gone
DROP = 0.8  # also when it is this much less alike than usual
SURE = 0.95  # this close to the usual needs no look further away
WIDE = 2.5
FAR = 0.95  # but a match far away has to be this good
KEEP = 0.9  # the first pattern is used for as long as it is this much alike
PLAIN = 1.5  # patterns with less contrast have nothing to hold on to
_STEPS = (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 40, 1e-4)


def gray_of(picture: Picture) -> np.ndarray:
    """Brightness only, the way up it is shown."""
    data, row, rows = picture.planes[0]
    plane = np.frombuffer(data, np.uint8)
    if picture.kind == "rgba":
        plane = cv2.cvtColor(np.ascontiguousarray(plane[:row * rows].reshape(rows, row // 4, 4)[:, :picture.width]),
                             cv2.COLOR_RGBA2GRAY)
    else:
        plane = plane[:row * rows].reshape(rows, row)[:picture.height, :picture.width]
    return np.rot90(plane, picture.turn)


@dataclass(frozen=True)
class Found:
    x: float
    y: float
    score: float  # 1 is a perfect match


class PatternTracker:
    """One target. Places are in pixels of the picture; 0, 0 is the middle of
    the pixel in the top left corner."""

    def __init__(self, picture: np.ndarray, x: float, y: float, half: float, search: float):
        self.x, self.y = x, y
        self._half, self._search = max(half, 4.0), max(search, half + 4.0)
        self._scale = min(1.0, WORK / self._half)  # large patterns are searched in a smaller copy
        self._size = 2 * max(4, round(self._half * self._scale)) + 1
        self._speed = np.zeros(2)
        self._usual = 0.0  # how alike the pattern is from frame to frame in this video; known after one step
        self._take(picture, x, y)
        self.contrast = self._contrast()

    def _contrast(self) -> float:
        """The weakest direction counts: a straight edge slides along itself."""
        across = cv2.Sobel(self._last, cv2.CV_32F, 1, 0) / 8
        down = cv2.Sobel(self._last, cv2.CV_32F, 0, 1) / 8
        both = float((across * down).mean())
        matrix = np.array([[float((across * across).mean()), both], [both, float((down * down).mean())]])
        return float(np.sqrt(max(np.linalg.eigvalsh(matrix)[0], 0.0)))

    def _patch(self, picture: np.ndarray, x: float, y: float) -> np.ndarray:
        """The pattern-sized surroundings of a place."""
        area, left, top = self._area(picture, x, y, self._half + 2 / self._scale)
        return cv2.getRectSubPix(area, (self._size, self._size), self._to_area(x, y, left, top))

    def _area(self, picture: np.ndarray, x: float, y: float, half: float):
        """A part of the picture in the working size, as float, and its corner."""
        height, width = picture.shape
        left, top = int(np.floor(x - half)), int(np.floor(y - half))
        size = int(np.ceil(half * 2)) + 2
        right, bottom = left + size, top + size
        part = picture[max(top, 0):max(min(bottom, height), 0), max(left, 0):max(min(right, width), 0)]
        if part.shape != (size, size):  # beyond the edge the last pixels go on
            rows = np.clip(np.arange(top, bottom), 0, height - 1)
            columns = np.clip(np.arange(left, right), 0, width - 1)
            part = picture[rows[:, None], columns]
        part = np.ascontiguousarray(part)
        if self._scale < 1:
            new = max(8, round(size * self._scale))
            part = cv2.resize(part, (new, new), interpolation=cv2.INTER_AREA)
            self._ratio = new / size
        else:
            self._ratio = 1.0
        # A little softer, because noise differs in every frame
        return cv2.GaussianBlur(part.astype(np.float32), (0, 0), 1.0), left, top

    def _to_area(self, x, y, left, top):
        return (x - left + 0.5) * self._ratio - 0.5, (y - top + 0.5) * self._ratio - 0.5

    def _from_area(self, u, v, left, top):
        return (u + 0.5) / self._ratio - 0.5 + left, (v + 0.5) / self._ratio - 0.5 + top

    def _take(self, picture: np.ndarray, x: float, y: float) -> None:
        """What is at this place is the pattern from now on."""
        self._first = self._last = self._patch(picture, x, y)
        self._form = np.eye(2, dtype=np.float32)  # how the pattern has turned and grown since

    def step(self, picture: np.ndarray) -> Found | None:
        """Finds the target in the next picture, or returns None if it is lost."""
        height, width = picture.shape
        x, y = self.x + self._speed[0], self.y + self._speed[1]
        match = self._look(picture, x, y, self._search)
        if not match or match[0].score < (self._usual or 0.95) * SURE:
            # Something alike may be close by while the target itself jumped away.
            far = self._look(picture, x, y, self._search * WIDE + self._half)
            if far and far[0].score >= max(self._usual * FAR, LOST) and (
                    not match or far[0].score > match[0].score + 0.02):
                match = far
        if not match or match[0].score < max(self._usual * DROP, LOST):
            return None
        found, self._first, self._form, self._last = match
        if not (-0.5 <= found.x <= width - 0.5 and -0.5 <= found.y <= height - 0.5):
            return None
        self._usual += (found.score - self._usual) * (0.05 if self._usual else 1.0)
        moved = np.array([found.x - self.x, found.y - self.y])
        # Expect half of the last movement again; shaking changes direction all the time.
        self._speed = moved * 0.5
        self.x, self.y = found.x, found.y
        return found

    def _look(self, picture: np.ndarray, x: float, y: float, search: float):
        """The best match in an area, with the patterns to go on with."""
        area, left, top = self._area(picture, x, y, search + 2 / self._scale)
        if min(area.shape) < self._size + 2:
            return None
        table = cv2.matchTemplate(area, self._last, cv2.TM_CCOEFF_NORMED)
        # What is close by is a little more likely than something alike far away.
        rows, columns = table.shape
        down, across = np.ogrid[-1:1:rows * 1j, -1:1:columns * 1j]
        _, _, _, (column, row) = cv2.minMaxLoc(table - 0.06 * (down ** 2 + across ** 2).astype(np.float32))
        score = float(table[row, column])
        if not score >= LOST:  # also when it isn't a number
            return None
        middle = (self._size - 1) / 2
        place = column + middle, row + middle
        # Against the first pattern, which doesn't drift
        first = self._first
        best = self._refine(first, area, place, self._form, cv2.MOTION_AFFINE)
        if best and best[1] >= min(KEEP, (self._usual or 0.95) * SURE):
            (u, v), score, form = best
        else:
            # It looks different by now. Go on from the frame before.
            best = self._refine(self._last, area, place, np.eye(2, dtype=np.float32), cv2.MOTION_TRANSLATION)
            if best:
                (u, v), score, _ = best
            else:
                u, v = place
            if not score >= LOST:
                return None
            first, form = cv2.getRectSubPix(area, (self._size, self._size), (u, v)), np.eye(2, dtype=np.float32)
        last = cv2.getRectSubPix(area, (self._size, self._size), (u, v))
        return Found(*self._from_area(u, v, left, top), score), first, form, last

    def _refine(self, pattern: np.ndarray, area: np.ndarray, place, form: np.ndarray, kind: int):
        """The exact place, how alike it is, and the pattern's form there."""
        middle = np.full(2, (self._size - 1) / 2)
        warp = np.empty((2, 3), np.float32)
        warp[:, :2] = form
        warp[:, 2] = place - form @ middle
        try:
            score, warp = cv2.findTransformECC(pattern, area, warp, kind, _STEPS, None, 3)
        except cv2.error:  # no overlap, or nothing to hold on to
            return None
        u, v = warp[:, :2] @ middle + warp[:, 2]
        new = warp[:, :2].copy()
        size = np.linalg.svd(new, compute_uv=False)
        if not np.isfinite(warp).all() or max(abs(u - place[0]), abs(v - place[1])) > 3 + self._size * 0.06 \
                or size[0] > 2.5 or size[1] < 0.4 or size[0] > size[1] * 1.8:
            return None
        return (float(u), float(v)), float(score), new
