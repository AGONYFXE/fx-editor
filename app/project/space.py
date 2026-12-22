"""3D space, as in After Effects: x goes to the right, y down and z away from the
viewer, all in pixels of the project. Places count from the top left corner of
the picture, where z is 0. Without a camera layer, a standard camera shows
layers at z 0 exactly as they look in 2D.

Layers, models, lights, cameras and adjustment layers can all lead each other
along links; a leader that isn't in space itself counts as lying at z 0."""
import math
from typing import NamedTuple

import numpy as np

from app.effects.model import wobble
from app.project import motion
from app.project.links import grow_of, leader_of, moment_for
from app.project.model import Layer, Project

NEAR = 1.0  # what is closer to the camera can't be seen
LENS = 50 / 36  # of the standard camera: 50 mm, compared to the width of the picture
MOST_LIGHTS = 8


class LightNow(NamedTuple):
    """A light at one moment."""
    id: int
    kind: str
    place: tuple[float, float, float]
    way: tuple[float, float, float]  # where it shines
    color: tuple[float, float, float]  # with its intensity
    falloff: str
    range: float
    cone: float  # degrees
    cone_soft: float  # 0 to 1
    shade: float  # 0: it throws no shadows
    shade_soft: float
    level: float  # what flickering leaves of it


class View(NamedTuple):
    """How a timeline is seen at one moment."""
    matrix: np.ndarray  # from places in space to the camera, which looks along z
    zoom: float
    area: tuple[int, int]
    focus: float  # 0: everything is sharp
    aperture: float
    lights: tuple[LightNow, ...]
    lit: bool  # are there any lights? Otherwise layers keep their colors

    def __eq__(self, other):
        return isinstance(other, View) and self[1:] == other[1:] and np.array_equal(self.matrix, other.matrix)

    def __hash__(self):
        return hash(self[1:])


# --- matrices ---

def shift(x: float, y: float, z: float) -> np.ndarray:
    result = np.eye(4)
    result[:3, 3] = x, y, z
    return result


def turned(x: float, y: float, z: float) -> np.ndarray:
    """Degrees. Around z first, then y, then x, like in After Effects."""
    (a, b), (c, d), (e, f) = ((math.cos(math.radians(one)), math.sin(math.radians(one))) for one in (x, y, z))
    result = np.eye(4)
    result[:3, :3] = np.array([[1, 0, 0], [0, a, -b], [0, b, a]]) @ np.array([[c, 0, d], [0, 1, 0], [-d, 0, c]]) \
        @ np.array([[e, -f, 0], [f, e, 0], [0, 0, 1.0]])
    return result


def toward(begin, end) -> np.ndarray:
    """Turned so that z goes from one place to the other, and y stays down as well as it can."""
    z = np.asarray(end, float) - np.asarray(begin, float)
    length = np.linalg.norm(z)
    if length < 1e-6:
        return np.eye(4)
    z /= length
    down = np.array([0.0, 1.0, 0.0]) if abs(z[1]) < 0.99999 else np.array([0.0, 0.0, math.copysign(1.0, z[1])])
    x = np.cross(down, z)
    x /= np.linalg.norm(x)
    result = np.eye(4)
    result[:3, :3] = np.column_stack([x, np.cross(z, x), z])
    return result


def parts(matrix: np.ndarray, flipped: bool = False) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Place, rotation matrix, and sizes of a matrix. `flipped`: mirrored by a negative width, not height."""
    linear = matrix[:3, :3]
    sizes = np.linalg.norm(linear, axis=0)
    turn = linear / np.maximum(sizes, 1e-12)
    for i in range(3):
        if sizes[i] < 1e-9:
            turn[:, i] = np.cross(turn[:, (i + 1) % 3], turn[:, (i + 2) % 3])
    if np.linalg.det(turn) < 0:
        i = 0 if flipped else 1
        sizes[i], turn[:, i] = -sizes[i], -turn[:, i]
    elif flipped:  # a negative width and height is half a turn
        sizes[:2], turn[:, :2] = -sizes[:2], -turn[:, :2]
    return matrix[:3, 3], turn, sizes


def angles(turn: np.ndarray) -> tuple[float, float, float]:
    """The degrees of `turned`."""
    y = math.asin(min(max(turn[0, 2], -1.0), 1.0))
    if abs(turn[0, 2]) > 0.999999:  # x and z turn around the same line
        return math.degrees(math.atan2(turn[2, 1], turn[1, 1])), math.degrees(y), 0.0
    return (math.degrees(math.atan2(-turn[1, 2], turn[2, 2])), math.degrees(y), math.degrees(math.atan2(-turn[0, 1], turn[0, 0])))


def solid_form(matrix: np.ndarray) -> np.ndarray:
    """One that can be turned around, also if something is 0 % large."""
    sizes = np.linalg.norm(matrix[:3, :3], axis=0)
    if sizes.min() > 1e-5:
        return matrix
    place, turn, _ = parts(matrix)
    result = np.eye(4)
    result[:3, :3], result[:3, 3] = turn, place
    return result


# --- places of layers ---

def aims(layer: Layer) -> bool:
    """Does it look at a point, wherever it is?"""
    return bool(layer.camera and layer.camera.aims or layer.light and layer.light.aims and layer.light.kind in ("spot", "sun"))


def aim_of(project: Project, now: Layer) -> tuple[float, float, float]:
    return project.width / 2 + now.aim_x, project.height / 2 + now.aim_y, now.aim_z


def own_place(project: Project, layer: Layer, seconds: float, seen: tuple[int, ...] = ()) -> np.ndarray:
    """From its own pixels, counted from its middle, to space. Without what it is linked to."""
    now = layer.at(seconds)
    middle = complex(project.width / 2, project.height / 2)
    if layer.follow and not (layer.link and layer.link.place):
        middle = motion.anchor(project, layer, seconds, seen)[0]
    place = middle.real + now.x, middle.imag + now.y, now.z
    result = shift(*place)
    if aims(layer):
        result = result @ toward(place, aim_of(project, now))
    result = result @ turned(now.turn_x, now.turn_y, now.rotation)
    if layer.kind in ("camera", "light"):
        return result
    across, down = now.scale_x / 100, now.scale_y / 100
    result = result @ np.diag([across, down, (abs(across) + abs(down)) / 2, 1.0])
    return result @ shift(-now.anchor_x, -now.anchor_y, -now.anchor_z)


def lifted(frame: np.ndarray) -> np.ndarray:
    """The place of a flat layer, in space."""
    result = np.eye(4)
    result[:2, :2], result[:2, 3] = frame[:2, :2], frame[:2, 2]
    result[2, 2] = np.hypot(*frame[:2, :2]).mean()
    return result


def _part(matrix: np.ndarray, link) -> np.ndarray:
    """What goes along a link."""
    if link.place and link.size and link.turn:
        return matrix
    place, turn, sizes = parts(matrix)
    result = np.eye(4)
    result[:3, :3] = (turn if link.turn else np.eye(3)) @ np.diag(sizes if link.size else np.ones(3))
    if link.place:
        result[:3, 3] = place
    return result


def along(project: Project, layer: Layer, seconds: float, seen: tuple[int, ...] = ()) -> np.ndarray:
    """What its leader has done since both were linked."""
    leader = leader_of(project, layer)
    if not leader or not layer.link.rest or leader.id == layer.id or leader.id in seen or len(seen) > 50:
        return np.eye(4)
    link = layer.link
    if link.rest3:
        rest = np.array([*link.rest3, 0.0, 0.0, 0.0, 1.0]).reshape(4, 4)
    else:  # from a time when there was no 3D
        flat = np.array([*link.rest, 0.0, 0.0, 1.0]).reshape(3, 3)
        flat[:2, 2] += project.width / 2, project.height / 2
        rest = lifted(flat)
    there = place_in_space(project, leader, moment_for(layer, leader, seconds), (*seen, layer.id))
    return _part(there, link) @ np.linalg.inv(solid_form(_part(rest, link)))


def place_in_space(project: Project, layer: Layer, seconds: float, seen: tuple[int, ...] = ()) -> np.ndarray:
    """From a layer's own pixels, counted from its middle, to space."""
    if not layer.in_space:
        return lifted(motion.look(project, layer, seconds, seen)[0])
    own, leader = own_place(project, layer, seconds, seen), leader_of(project, layer)
    if not leader or leader.id == layer.id or leader.id in seen or len(seen) > 50:
        return own
    link = layer.link
    if link.rest:
        moved = along(project, layer, seconds, seen)
        if link.place:
            return moved @ own
        result = own.copy()
        result[:3, :3] = moved[:3, :3] @ own[:3, :3]
        return result
    there = place_in_space(project, leader, moment_for(layer, leader, seconds), (*seen, layer.id))
    (place, turn, sizes), (its_place, its_turn, its_sizes) = parts(own), parts(there)
    grow = grow_of(layer, leader)
    result = np.eye(4)
    result[:3, :3] = (its_turn if link.turn else turn) @ np.diag(
        its_sizes * grow if link.size and layer.kind not in ("camera", "light") else sizes)
    result[:3, 3] = its_place if link.place else place
    return result


def numbers_of(project: Project, now: Layer, matrix: np.ndarray) -> dict[str, float]:
    """The numbers that put a layer without a link there."""
    place, turn, sizes = parts(matrix, now.scale_x < 0)
    if now.kind not in ("camera", "light"):
        place = place + matrix[:3, :3] @ (now.anchor_x, now.anchor_y, now.anchor_z)
    x, y, z = angles(turn)
    return {"x": place[0] - project.width / 2, "y": place[1] - project.height / 2, "z": place[2], "scale_x": sizes[0] * 100,
            "scale_y": sizes[1] * 100, "turn_x": x, "turn_y": y, "rotation": z}


def numbers_with_aim(project: Project, now: Layer, matrix: np.ndarray, moved: np.ndarray) -> dict[str, float]:
    """The same, for layers that may look at a point. `moved`: what happens to that point."""
    found = numbers_of(project, now, matrix)
    if now.kind in ("camera", "light"):
        found = {name: value for name, value in found.items() if not name.startswith("scale")}
    if aims(now):  # its rotation comes on top of looking there
        aim = (moved @ (*aim_of(project, now), 1.0))[:3]
        place, turn, _ = parts(matrix)
        x, y, z = angles(toward(place, aim)[:3, :3].T @ turn)
        found |= {"turn_x": x, "turn_y": y, "rotation": z, "aim_x": aim[0] - project.width / 2,
                  "aim_y": aim[1] - project.height / 2, "aim_z": aim[2]}
    return found


# --- how it is seen ---

def standard_zoom(project: Project) -> float:
    return project.width * LENS


def camera_of(project: Project, seconds: float) -> Layer | None:
    """The top one counts."""
    return next((layer for layer in project.layers if layer.kind == "camera" and layer.visible and layer.active(seconds)), None)


def camera_matrix(project: Project, seconds: float) -> tuple[np.ndarray, float]:
    """From space to the camera, and its zoom."""
    camera = camera_of(project, seconds)
    if not camera:
        zoom = standard_zoom(project)
        return shift(-project.width / 2, -project.height / 2, zoom), zoom
    place, turn, _ = parts(place_in_space(project, camera, seconds))
    matrix = np.eye(4)
    matrix[:3, :3], matrix[:3, 3] = turn, place
    return np.linalg.inv(matrix), camera.at(seconds).cam_zoom


def light_now(project: Project, layer: Layer, seconds: float) -> LightNow:
    now, matrix, light = layer.at(seconds), place_in_space(project, layer, seconds), layer.light
    level = 1.0
    if now.flicker > 0:
        time = layer.source_at(seconds) * now.flicker_rate
        level = max(0.0, 1 - now.flicker / 100 * min(max(0.5 + 0.8 * wobble(layer.id, time) + 0.3 * wobble(layer.id + 99, time * 2.7), 0.0), 1.0))
    power = now.power / 100 * level * now.opacity / 100
    color = tuple(int(light.color[i:i + 2], 16) / 255 * power for i in (1, 3, 5))
    way = matrix[:3, 2] / max(np.linalg.norm(matrix[:3, 2]), 1e-9)
    return LightNow(layer.id, light.kind, tuple(map(float, matrix[:3, 3])), tuple(map(float, way)), color, light.falloff, now.range,
                    now.cone, now.cone_soft / 100, now.shade / 100 if light.shadows and light.kind != "ambient" else 0.0,
                    now.shade_soft, level)


def lights_of(project: Project, seconds: float) -> list[Layer]:
    return [layer for layer in project.layers if layer.kind == "light" and layer.visible and layer.active(seconds)][:MOST_LIGHTS]


def view_of(project: Project, seconds: float) -> View:
    matrix, zoom = camera_matrix(project, seconds)
    camera, lights = camera_of(project, seconds), lights_of(project, seconds)
    now = camera.at(seconds) if camera and camera.camera.blurs else None
    return View(matrix, zoom, (project.width, project.height), now.focus if now else 0.0, now.aperture if now else 0.0,
                tuple(light_now(project, layer, seconds) for layer in lights), bool(lights))


def flat_through(matrix: np.ndarray, zoom: float, area, place: np.ndarray) -> np.ndarray:
    """A layer's plane on the screen: (x, y, 1) in its own pixels to (x * w, y * w, w).
    w is the distance from the camera; what has less than NEAR lies behind it."""
    lens = np.array([[zoom, 0, area[0] / 2], [0, zoom, area[1] / 2], [0, 0, 1.0]])
    return lens @ (matrix @ place)[:3][:, [0, 1, 3]]


def on_screen(project: Project, layer: Layer, seconds: float) -> np.ndarray:
    return flat_through(*camera_matrix(project, seconds), (project.width, project.height), place_in_space(project, layer, seconds))


def point_on_screen(project: Project, place, seconds: float) -> tuple[float, float, float]:
    """Where a place in space is seen, and how far away it is."""
    matrix, zoom = camera_matrix(project, seconds)
    x, y, z = (matrix @ (*place, 1.0))[:3]
    far = max(z, NEAR)
    return project.width / 2 + zoom * x / far, project.height / 2 + zoom * y / far, z


def slope(form: np.ndarray, x: float = 0.0, y: float = 0.0) -> np.ndarray:
    """How steps in the layer go through the picture around one of its places: 2 x 2."""
    place = form @ (x, y, 1.0)
    w = max(place[2], NEAR)
    return (form[:2, :2] - np.outer(place[:2] / w, form[2, :2])) / w


def flat_form(project: Project, layer: Layer, seconds: float) -> np.ndarray:
    """The 2D place that comes closest to how it is seen, around its middle."""
    form = on_screen(project, layer, seconds)
    result = np.eye(3)
    result[:2, :2] = slope(form)
    result[:2, 2] = form[:2, 2] / max(form[2, 2], NEAR)
    return result


def way_of(project: Project, layer: Layer, seconds: float) -> np.ndarray:
    """How steps of its own position x, y and z go through the picture: 2 x 3."""
    now = layer.at(seconds)
    x, y, _ = point_on_screen(project, place_in_space(project, layer, seconds)[:3, 3], seconds)
    steps = []
    for name in ("x", "y", "z"):
        moved = now.change(**{name: getattr(now, name) + 1.0})
        there = place_in_space(project.with_layer(moved), moved, seconds)
        steps.append(np.subtract(point_on_screen(project, there[:3, 3], seconds)[:2], (x, y)))
    return np.column_stack(steps)


def seen_scale(view: View, place: np.ndarray, own, most: float) -> float:
    """How large the layer is seen where it is seen largest."""
    form = flat_through(view.matrix, view.zoom, view.area, place)
    best = 0.0
    for x in (-0.5, 0.0, 0.5):
        for y in (-0.5, 0.0, 0.5):
            at = x * own[0], y * own[1]
            if (form @ (*at, 1.0))[2] <= NEAR:
                best = max(best, most)  # it goes past the camera
            else:
                best = max(best, float(np.hypot(*slope(form, *at)).max()))
    return min(best, most)
