"""Where a layer's picture is at a moment, with stabilizing and following.

Matrices are 3 x 3 and lead from a layer's own pixels, counted from its middle,
to pixels of the project, counted from the top left. A layer has two:
  frame    position, size and rotation, and what it follows
  picture  the same with stabilizing, which moves the picture inside the frame
The handles in the preview belong to the frame; the drawing uses both."""
import math
from functools import lru_cache
from typing import NamedTuple

import numpy as np

from app.project import space
from app.project.links import grow_of, leader_of, leads_to, moment_for
from app.project.model import Layer, Link, Project, Steady, Target

MAX_ZOOM = 4.0
SMOOTH_ZOOM = 1.3  # smoothing gives way in the fastest moments rather than zoom in more
EASE_S = 0.3  # how long that takes


class Pose(NamedTuple):
    frame: np.ndarray
    picture: np.ndarray


class Motion(NamedTuple):
    """How the tracked points move together, over time."""
    times: np.ndarray
    middle: np.ndarray  # complex: x + iy
    form: np.ndarray  # complex: size and rotation, compared to the beginning


class _Fix(NamedTuple):
    times: np.ndarray
    turn: np.ndarray  # complex factor
    shift: np.ndarray  # complex


def _complex(value: complex, shift: complex = 0) -> np.ndarray:
    """Turning, growing and moving as a matrix."""
    return np.array([[value.real, -value.imag, shift.real], [value.imag, value.real, shift.imag], [0, 0, 1.0]])


@lru_cache(128)
def motion(targets: tuple[Target, ...]) -> Motion | None:
    """None without anything tracked. Only the stretch that all targets have."""
    tracks = [target.track for target in targets if len(target.track.times) > 1]
    if not tracks:
        return None
    begin, end = max(track.times[0] for track in tracks), min(track.times[-1] for track in tracks)
    times = np.unique(np.concatenate([track.arrays[0] for track in tracks]))
    times = times[(times >= begin) & (times <= end)]
    if len(times) < 2:
        return None
    places = np.array([np.interp(times, track.arrays[0], track.arrays[1])
                       + 1j * np.interp(times, track.arrays[0], track.arrays[2]) for track in tracks])
    middle = places.mean(0)
    form = np.ones(len(times), complex)
    if len(tracks) > 1:
        around = places - middle
        first = around[:, :1]
        size = float((abs(first) ** 2).sum())
        if size > 1:
            form = (first.conj() * around).sum(0) / size
            form[abs(form) < 1e-3] = 1.0
    return Motion(times, middle, form)


def smoothed(times: np.ndarray, values: np.ndarray, seconds: float) -> np.ndarray:
    """Without shaking faster than about `seconds`. Pans keep their speed, also
    at the ends."""
    step = max(float(np.median(np.diff(times))), 1e-4)
    count = max(2, min(round((times[-1] - times[0]) / step) + 1, 400_000))
    grid = np.linspace(times[0], times[-1], count)
    line = np.interp(grid, times, values)
    width = seconds / 2 / step
    reach = min(math.ceil(width * 3), count - 1)
    if width < 0.3 or reach < 1:
        return values
    weights = np.exp(-0.5 * (np.arange(-reach, reach + 1) / width) ** 2)
    # Beyond the ends it goes on in the same direction. That comes from many
    # frames, since the very last one can be in the middle of a shake.
    many = min(count, max(4, round(width * 2)))
    steps = np.arange(many)
    begin, end = (np.polyval(np.polyfit(steps, part, 1), place) for part, place in (
        (line[:many], 0), (line[-many:], many - 1)))
    padded = np.concatenate([2 * begin - line[reach:0:-1], line, 2 * end - line[-2:-reach - 2:-1]])
    size = 1 << (len(padded) + 2 * reach).bit_length()  # by way of frequencies: quick for long clips as well
    result = np.fft.irfft(np.fft.rfft(padded, size) * np.fft.rfft(weights / weights.sum(), size), size)
    return np.interp(times, grid, result[2 * reach:2 * reach + count])


def _room(turn: np.ndarray, shift: np.ndarray, width: int, height: int) -> np.ndarray:
    """1 / the zoom that is needed at each moment to keep the edges out of sight."""
    half = complex(width / 2, height / 2)
    smallest = np.ones(len(turn))
    for corner in (half, -half, half.conjugate(), -half.conjugate()):
        # Seen from the original picture, the corner is at slope / zoom - away.
        slope, away = corner / turn, shift / turn
        for size, low, moved in ((half.real, slope.real, away.real), (half.imag, slope.imag, away.imag)):
            with np.errstate(divide="ignore", invalid="ignore"):
                room = np.where(abs(low) > 1e-9, (size + np.sign(low) * moved) / abs(low), 1.0)
            smallest = np.minimum(smallest, room)
    return smallest


def _strength(times: np.ndarray, part, width: int, height: int) -> np.ndarray:
    """How much of the correction is possible at each moment, 0 to 1.
    part(strength) gives the turn and the shift."""
    low, high = np.zeros(len(times)), np.ones(len(times))
    fits = _room(*part(high), width, height) >= 1 / SMOOTH_ZOOM
    if fits.all():
        return high
    for _ in range(12):
        middle = (low + high) / 2
        good = _room(*part(middle), width, height) >= 1 / SMOOTH_ZOOM
        low, high = np.where(good, middle, low), np.where(good, high, middle)
    possible = np.where(fits, 1.0, low)
    reach = max(1, min(round(EASE_S / max(float(np.median(np.diff(times))), 1e-4)), 400))
    around = np.lib.stride_tricks.sliding_window_view(np.pad(possible, reach, mode="edge"), 2 * reach + 1).min(1)
    weights = np.hanning(2 * reach + 3)[1:-1]
    return np.convolve(np.pad(around, reach, mode="edge"), weights / weights.sum(), "valid")


@lru_cache(128)
def _fix(targets: tuple[Target, ...], steady: Steady, width: int, height: int) -> _Fix | None:
    """What has to be done to the picture at each moment."""
    found = motion(targets)
    if not steady.mode or not found:
        return None
    times, middle, form = found
    angle, size = np.unwrap(np.angle(form)), np.log(abs(form))
    if steady.mode == "lock":
        wanted = np.full(len(times), (middle.real.max() + middle.real.min()) / 2
                         + 1j * (middle.imag.max() + middle.imag.min()) / 2)
        wanted_angle, wanted_size = (np.full(len(times), (line.max() + line.min()) / 2) for line in (angle, size))
    else:
        wanted = smoothed(times, middle.real, steady.smooth) + 1j * smoothed(times, middle.imag, steady.smooth)
        wanted_angle, wanted_size = (smoothed(times, line, steady.smooth) for line in (angle, size))
    change = (wanted_size - size) * steady.scale + 1j * (wanted_angle - angle) * steady.rotation

    def part(strength):
        turn = np.exp(change * strength)
        return turn, middle + (wanted - middle) * strength - turn * middle

    limited = steady.mode == "smooth" and steady.fill and width > 0 and height > 0
    return _Fix(times, *part(_strength(times, part, width, height) if limited else 1.0))


@lru_cache(128)
def cover_zoom(targets: tuple[Target, ...], steady: Steady, width: int, height: int) -> float:
    """How much larger the picture has to be so that no edge comes into sight."""
    fix = _fix(targets, steady, width, height)
    if not fix or not steady.fill or width < 1 or height < 1:
        return 1.0
    return min(1 / max(float(_room(fix.turn, fix.shift, width, height).min()), 1 / MAX_ZOOM), MAX_ZOOM)


def shown_time(layer: Layer, seconds: float, times: np.ndarray) -> float:
    """The moment of the original that is in the picture. Without Optical Flow a
    frame stays until the next one, and so must everything attached to it."""
    place = layer.footage_at(seconds)
    if layer.flow or layer.blend_frames:
        return place
    frame = 1 / layer.rate if layer.rate > 0 else 1 / 30
    index = int(np.searchsorted(times, place + min(frame / 4, 0.01), "right")) - 1
    if index < 0 or index + 1 >= len(times) or times[index + 1] - times[index] > frame * 1.7:
        return place
    return float(times[index])


def place_of(target: Target, layer: Layer, seconds: float) -> tuple[float, float]:
    """Where a target is on its layer, at a moment of the project."""
    times, x, y = target.track.arrays
    place = shown_time(layer, seconds, times)
    return float(np.interp(place, times, x)), float(np.interp(place, times, y))


def _steady_matrix(layer: Layer, seconds: float) -> np.ndarray | None:
    fix = _fix(layer.targets, layer.steady, layer.width, layer.height) if layer.steady.mode and layer.targets else None
    if not fix:
        return None
    place = shown_time(layer, seconds, fix.times)
    zoom = cover_zoom(layer.targets, layer.steady, layer.width, layer.height)
    turn, shift = (complex(np.interp(place, fix.times, line)) for line in (fix.turn, fix.shift))
    return _complex(turn * zoom, shift * zoom)


steady_of = _steady_matrix


def _form_of(matrix: np.ndarray, form: complex) -> complex:
    """Size and rotation on the screen of something on a layer."""
    if matrix[0, 0] * matrix[1, 1] < matrix[0, 1] * matrix[1, 0]:  # mirrored
        return complex(matrix[0, 0] - matrix[1, 1], matrix[1, 0] + matrix[0, 1]) / 2 * form.conjugate()
    return complex(matrix[0, 0] + matrix[1, 1], matrix[1, 0] - matrix[0, 1]) / 2 * form


def followed(project: Project, layer: Layer) -> tuple[Layer, Target] | None:
    """The clip and the target that a layer is attached to."""
    other = project.layer(layer.follow.layer) if layer.follow else None
    target = other.target(layer.follow.target) if other else None
    return (other, target) if target else None


def anchor(project: Project, layer: Layer, seconds: float, seen: tuple[int, ...] = ()) -> tuple[complex, complex]:
    """What a layer's position counts from, and how much to turn and grow."""
    found = followed(project, layer)
    if not found or layer.id in seen or len(seen) > 20:
        return complex(project.width / 2, project.height / 2), 1 + 0j
    other, target = found
    seen = (*seen, layer.id)
    matrix = _pose(project, other, seconds, seen).picture
    x, y = place_of(target, other, seconds)
    place = complex(*(matrix @ (x, y, 1))[:2])
    moving = motion(other.targets) if layer.follow.turn else None
    if not moving:
        return place, 1 + 0j

    def form(at: float, matrix: np.ndarray) -> complex:
        moment = shown_time(other, at, moving.times)
        return _form_of(matrix, complex(np.interp(moment, moving.times, moving.form)))

    began = other.time_of(layer.follow.time)
    before = form(began, _pose(project, other, began, seen).picture)
    return place, form(seconds, matrix) / before if abs(before) > 1e-6 else 1 + 0j


def parts_of(linear: np.ndarray, flipped: bool = False) -> tuple[float, float, float]:
    """Degrees, width and height of a 2 x 2 matrix. Mirroring can be seen in
    two ways; `flipped` is the one with a negative width."""
    way = -1.0 if flipped else 1.0
    angle = math.degrees(math.atan2(linear[1, 0] * way, linear[0, 0] * way))
    across, down = math.hypot(*linear[:, 0]) * way, math.hypot(*linear[:, 1])
    if (linear[0, 0] * linear[1, 1] < linear[0, 1] * linear[1, 0]) != flipped:
        down = -down
    return angle, across, down


def _linear(angle: float, across: float, down: float) -> np.ndarray:
    c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    return np.array([[c * across, -s * down], [s * across, c * down]])


def linked_part(project: Project, frame: np.ndarray, flipped: bool, link: Link) -> np.ndarray:
    """What goes along a link of a leader's place, from the middle of the picture."""
    result = np.eye(3)
    if link.size and link.turn:
        result[:2, :2] = frame[:2, :2]
    elif link.size or link.turn:
        angle, across, down = parts_of(frame[:2, :2], flipped)
        result[:2, :2] = _linear(angle if link.turn else 0.0, *((across, down) if link.size else (1.0, 1.0)))
    if link.place:
        result[:2, 2] = frame[0, 2] - project.width / 2, frame[1, 2] - project.height / 2
    return result


def look(project: Project, layer: Layer, seconds: float, seen: tuple[int, ...] = ()) -> tuple[np.ndarray, bool]:
    """The frame of a layer, and whether its width is mirrored."""
    now, leader = layer.at(seconds), leader_of(project, layer)
    if leader and (leader.id == layer.id or leader.id in seen or len(seen) > 50):  # a circle, from a strange file
        leader = None
    link = layer.link if leader else None
    if link and link.place:
        place, form = complex(project.width / 2, project.height / 2), 1 + 0j
    else:
        place, form = anchor(project, layer, seconds, seen)
    turn = form * complex(math.cos(math.radians(now.rotation)), math.sin(math.radians(now.rotation)))
    frame = _complex(turn, place + form * complex(now.x, now.y))
    frame[:2, 0] *= now.scale_x / 100
    frame[:2, 1] *= now.scale_y / 100
    flipped = now.scale_x < 0
    if not link:
        return frame, flipped
    there, mirrored = look(project, leader, moment_for(layer, leader, seconds), (*seen, layer.id))
    if link.rest:
        rest = np.array([*link.rest, 0.0, 0.0, 1.0]).reshape(3, 3)
        along = linked_part(project, there, mirrored, link) @ np.linalg.inv(rest)
        if link.place:
            half = project.width / 2, project.height / 2
            frame[:2, 2] -= half
            frame = along @ frame
            frame[:2, 2] += half
        else:
            frame[:2, :2] = along[:2, :2] @ frame[:2, :2]
        return frame, flipped
    if link.size or link.turn:
        grow = grow_of(layer, leader)
        if link.size and link.turn:
            frame[:2, :2] = there[:2, :2] * grow
        else:
            (angle, *own), (other, *sizes) = parts_of(frame[:2, :2], flipped), parts_of(there[:2, :2], mirrored)
            frame[:2, :2] = _linear(other if link.turn else angle, *((size * grow for size in sizes) if link.size else own))
        flipped = mirrored if link.size else flipped
    if link.place:
        frame[:2, 2] = there[:2, 2]
    return frame, flipped


def shown(project: Project, layer: Layer, seconds: float, real: bool = False, seen: tuple[int, ...] = ()) -> Layer:
    """A layer's numbers at a moment, without keyframes and with what another
    layer decides. `real`: also the size that it has by moving along."""
    now, leader = layer.at(seconds), leader_of(project, layer)
    if not leader or leader.id == layer.id or leader.id in seen:
        return now
    names = layer.linked_names
    others = [name for name in names if name == "opacity" or name.startswith("crop")]
    if layer.in_space and len(others) < len(names) + real:
        found = space.numbers_of(project, now, space.place_in_space(project, layer, seconds))
        now = now.change(**{name: float(value) for name, value in found.items()
                            if name in names or real and name.startswith("scale")})
    real = real and not layer.in_space
    if others:
        there = shown(project, leader, moment_for(layer, leader, seconds), False, (*seen, layer.id))
        now = now.change(**{name: getattr(there, name) for name in others})
    if not layer.in_space and (real or len(others) < len(names)):
        frame, flipped = look(project, layer, seconds)
        angle, across, down = parts_of(frame[:2, :2], flipped)
        found = {"x": frame[0, 2] - project.width / 2, "y": frame[1, 2] - project.height / 2, "rotation": angle,
                 "scale_x": across * 100, "scale_y": down * 100}
        now = now.change(**{name: float(value) for name, value in found.items()
                            if name in names or real and name.startswith("scale")})
    return now


def _pose(project: Project, layer: Layer, seconds: float, seen: tuple[int, ...] = ()) -> Pose:
    steady = _steady_matrix(layer, seconds)
    frame = space.flat_form(project, layer, seconds) if layer.in_space else look(project, layer, seconds, seen)[0]
    return Pose(frame, frame if steady is None else frame @ steady)


def pose_of(project: Project, layer: Layer, seconds: float) -> Pose:
    """For layers in 3D space: what comes closest to it around their middle."""
    return _pose(project, layer, seconds)


def way_of(project: Project, layer: Layer, seconds: float) -> np.ndarray:
    """How steps of a layer's own position go through the picture: a 2 x 2 matrix."""
    now = layer.at(seconds)
    if layer.in_space:
        return space.way_of(project, layer, seconds)[:, :2]
    here, right, below = (look(project, one, seconds)[0][:2, 2] for one in (
        now, now.change(x=now.x + 1), now.change(y=now.y + 1)))
    return np.column_stack([right - here, below - here])


def may_follow(project: Project, layer: Layer, other: Layer) -> bool:
    """Not itself, and nothing that follows it in turn."""
    return not leads_to(project, other, layer.id)
