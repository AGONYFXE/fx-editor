"""Settings of effects that are more than a number: the outline of a mask and
the mesh of Liquify. Both can have keyframes and never change in place.

Places are parts of the layer, 0 to 1 from its top left corner, so they fit in
a preview of any size. They may lie outside of the layer."""
import base64
import itertools
import math
import zlib
from dataclasses import dataclass
from functools import cached_property, lru_cache

import numpy as np

MOST_POINTS = 2000
FINEST = 320  # cells of a mesh along the longer side
_ROUND = 4 / 3 * math.tan(math.pi / 8)  # handles of a quarter of a circle
_FAR = 1000.0
_numbers = itertools.count(1)

Point = tuple[float, float, float, float, float, float]  # its place, and from there the handle before it and the one after it


def corner(x: float, y: float) -> Point:
    return x, y, 0.0, 0.0, 0.0, 0.0


def is_corner(point: Point) -> bool:
    return max(map(abs, point[2:])) < 1e-7


@dataclass(frozen=True)
class Outline:
    """A closed line through points, with handles like in After Effects."""
    points: tuple[Point, ...] = ()

    @staticmethod
    def of(points) -> "Outline":
        return Outline(tuple(tuple(round(float(value), 6) for value in point) for point in points))

    @property
    def fine(self) -> bool:
        return 3 <= len(self.points) <= MOST_POINTS and all(
            len(point) == 6 and all(type(value) is float and abs(value) <= _FAR for value in point) for point in self.points)

    def curves(self) -> list[tuple]:
        """Four places for each side: begin, both handles and end."""
        result = []
        for a, b in zip(self.points, self.points[1:] + self.points[:1]):
            result.append(((a[0], a[1]), (a[0] + a[4], a[1] + a[5]), (b[0] + b[2], b[1] + b[3]), (b[0], b[1])))
        return result

    @cached_property
    def line(self) -> tuple[np.ndarray, np.ndarray]:
        """Many places along it, and which side each belongs to (12.5 is the middle of side 12)."""
        places, sides = [], []
        for number, curve in enumerate(self.curves()):
            straight = is_corner((*self.points[number][:4], 0.0, 0.0)) and curve[0] == curve[1] and curve[2] == curve[3]
            part = np.linspace(0, 1, 2 if straight else 25)[:-1]
            places.append(_along(curve, part[:, None]))
            sides.append(number + part)
        return np.concatenate(places), np.concatenate(sides)

    @property
    def bounds(self) -> tuple[float, float, float, float]:
        """Left, top, right and bottom."""
        places = self.line[0]
        return (*map(float, places.min(0)), *map(float, places.max(0)))

    def split(self, side: float) -> tuple["Outline", int]:
        """Another point on the line, which stays as it is. Also gives its number."""
        number = int(side) % len(self.points)
        part = min(max(side - int(side), 0.02), 0.98)
        after = (number + 1) % len(self.points)
        a, b, c, d = (np.array(place) for place in self.curves()[number])
        ab, bc, cd = a + (b - a) * part, b + (c - b) * part, c + (d - c) * part
        abc, bcd = ab + (bc - ab) * part, bc + (cd - bc) * part
        middle = abc + (bcd - abc) * part
        points = list(self.points)
        if np.array_equal(a, b) and np.array_equal(c, d):  # a straight side stays one
            new = corner(*(a + (d - a) * part))
        else:
            new = (*middle, *(abc - middle), *(bcd - middle))
            points[number] = (*points[number][:4], *(ab - a))
            points[after] = (*points[after][:2], *(cd - d), *points[after][4:])
        points.insert(number + 1, new)
        return Outline.of(points), number + 1

    def without(self, numbers) -> "Outline":
        return Outline(tuple(point for i, point in enumerate(self.points) if i not in numbers))

    def moved(self, x: float, y: float, numbers=None) -> "Outline":
        return Outline.of((point[0] + x, point[1] + y, *point[2:]) if numbers is None or i in numbers else point
                          for i, point in enumerate(self.points))

    def turned(self, matrix, middle) -> "Outline":
        """Resized or rotated around a place."""
        matrix, middle = np.asarray(matrix, float), np.asarray(middle, float)
        return Outline.of(np.concatenate([matrix @ (np.array(point[:2]) - middle) + middle,
                                          matrix @ point[2:4], matrix @ point[4:]]) for point in self.points)

    def smoothed(self, number: int, wide: float, high: float) -> "Outline":
        """A round point instead of a corner, or the other way around. With the layer's size, so that handles look even."""
        point, count = self.points[number], len(self.points)
        if not is_corner(point):
            new = corner(*point[:2])
        else:
            size = np.array([wide, high])
            here, before, after = (np.array(self.points[i % count][:2]) * size for i in (number, number - 1, number + 1))
            way = after - before
            way = way / (np.hypot(*way) or 1.0)
            back, ahead = np.hypot(*(here - before)) / 3, np.hypot(*(after - here)) / 3
            new = (*point[:2], *(-way * back / size), *(way * ahead / size))
        return Outline.of((*self.points[:number], new, *self.points[number + 1:]))

    @lru_cache(256)
    def with_points(self, count: int) -> "Outline":
        """The same line with more points, for a keyframe with fewer than the next one."""
        result = self
        while len(result.points) < count:
            long = [math.dist(curve[0], curve[3]) for curve in result.curves()]
            result, _ = result.split(long.index(max(long)) + 0.5)
        return result

    def mixed(self, other: "Outline", part: float) -> "Outline":
        """On the way to another one."""
        if part == 0:
            return self
        if part == 1:
            return other
        count = max(len(self.points), len(other.points))
        one, two = (np.array(each.with_points(count).points) for each in (self, other))
        return Outline.of(one + (two - one) * part)

    def kept(self) -> "Outline":
        return self

    def __str__(self) -> str:
        return f"{len(self.points)} points"


def _along(curve, part):
    a, b, c, d = (np.array(place) for place in curve)
    rest = 1 - part
    return a * rest ** 3 + 3 * b * part * rest ** 2 + 3 * c * part ** 2 * rest + d * part ** 3


def box(wide: float = 0.8, high: float = 0.8) -> Outline:
    """Around the middle of the layer."""
    x, y = wide / 2, high / 2
    return Outline.of(corner(0.5 + a * x, 0.5 + b * y) for a, b in ((-1, -1), (1, -1), (1, 1), (-1, 1)))


def oval(wide: float = 0.8, high: float = 0.8) -> Outline:
    x, y, round_x, round_y = wide / 2, high / 2, wide / 2 * _ROUND, high / 2 * _ROUND
    return Outline.of(((0.5, 0.5 - y, -round_x, 0, round_x, 0), (0.5 + x, 0.5, 0, -round_y, 0, round_y),
                       (0.5, 0.5 + y, round_x, 0, -round_x, 0), (0.5 - x, 0.5, 0, round_y, 0, -round_y)))


MASKS = (("square", "Square"), ("circle", "Circle"), ("rectangle", "Rectangle"))


def standard(shape: str, wide: float, high: float) -> Outline:
    """The mask to begin with, for a layer of this size."""
    wide, high = max(wide, 1.0), max(high, 1.0)
    if shape == "rectangle":
        return box(0.8, 0.6 if wide >= high else 0.8) if abs(wide - high) < 0.2 * wide else box()
    side = 0.7 * min(wide, high)
    return (oval if shape == "circle" else box)(side / wide, side / high)


# --- Liquify ---

@dataclass(frozen=True)
class Mesh:
    """How far each part of a layer is pushed. The picture at a place comes from
    that place plus the numbers there."""
    wide: int = 0
    high: int = 0
    data: str = ""  # half floats, packed, so that it fits in a project file

    @staticmethod
    def of(array: np.ndarray) -> "Mesh":
        if not np.any(array):
            return Mesh()
        packed = zlib.compress(np.asarray(array, "<f2").tobytes(), 1)
        result = Mesh(array.shape[1], array.shape[0], base64.b64encode(packed).decode("ascii"))
        result.__dict__["array"] = np.asarray(array, np.float32)
        return result

    @staticmethod
    def passing(array: np.ndarray) -> "Mesh":
        """Only for drawing one picture: packing it would take longer than drawing."""
        result = Mesh(array.shape[1], array.shape[0], f"~{next(_numbers)}")
        result.__dict__["array"] = array
        return result

    @cached_property
    def array(self) -> np.ndarray:
        """Rows, columns, and the way across and down."""
        return np.frombuffer(zlib.decompress(base64.b64decode(self.data)), "<f2").reshape(self.high, self.wide, 2).astype(np.float32)

    @property
    def empty(self) -> bool:
        return not self.data

    @property
    def fine(self) -> bool:
        if self.empty:
            return self.wide == self.high == 0
        try:
            size = self.wide * self.high * 4
            if not (0 < self.wide <= FINEST and 0 < self.high <= FINEST):
                return False
            unpacker = zlib.decompressobj()  # never more than it says it has
            data = unpacker.decompress(base64.b64decode(self.data, validate=True), size + 1)
            return len(data) == size and bool((abs(np.frombuffer(data, "<f2")) <= _FAR).all())
        except (ValueError, zlib.error):
            return False

    @cached_property
    def most(self) -> tuple[float, float]:
        """The furthest that anything is pushed, across and down."""
        return (0.0, 0.0) if self.empty else tuple(map(float, abs(self.array).max((0, 1))))

    def mixed(self, other: "Mesh", part: float) -> "Mesh":
        if part == 0 or self == other:
            return self
        if part == 1:
            return other
        one, two = (None if each.empty else each.array for each in (self, other))
        one, two = np.zeros_like(two) if one is None else one, np.zeros_like(one) if two is None else two
        if one.shape != two.shape:
            two = fitted(two, one.shape)
        return Mesh.passing((one + (two - one) * np.float32(part)).astype(np.float32))

    def kept(self) -> "Mesh":
        """For the project."""
        return Mesh.of(self.array) if self.data.startswith("~") else self

    def __str__(self) -> str:
        return "Not changed" if self.empty else "Changed"


def fitted(array: np.ndarray, shape) -> np.ndarray:
    import cv2
    return cv2.resize(array, (shape[1], shape[0]), interpolation=cv2.INTER_LINEAR)


def new_mesh(wide: float, high: float) -> np.ndarray:
    """Without any change, for a layer of this size."""
    most = max(wide, high, 1.0)
    return np.zeros((max(16, round(FINEST * high / most)), max(16, round(FINEST * wide / most)), 2), np.float32)


SHAPES = {"path": Outline, "mesh": Mesh}


def is_shape(value) -> bool:
    return isinstance(value, (Outline, Mesh))


def read_shape(kind: str, values: dict):
    """From a project file. Raises an error if it is damaged."""
    if kind == "path":
        result = Outline(tuple(tuple(float(value) for value in point) for point in values["points"]))
    else:
        result = Mesh(values["wide"], values["high"], values["data"])
        if not (type(result.wide) is type(result.high) is int and type(result.data) is str):
            raise ValueError("not a mesh")
    if not result.fine:
        raise ValueError("a damaged shape")
    return result
