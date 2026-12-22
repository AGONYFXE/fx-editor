"""Motion blur like in After Effects: a layer that moves, grows or turns is drawn
at many moments around the frame, and what is seen is the average of them all.

Where the layer is at those moments comes from its keyframes, and from those of
the layers it is linked to. What moves inside of a video is not changed."""
import math
from typing import NamedTuple

import moderngl
import numpy as np

from app.project import space
from app.project.links import chain_of, moment_for
from app.project.model import Layer, Project
from app.project.motion import pose_of

MOST = 256  # moments per frame. With so many, a single one changes a color by one step at most
_PLACES = 17  # worked out exactly; the moments between them lie on straight lines
_MOVING = ("x", "y", "scale_x", "scale_y", "rotation")
_MOVING_DEEP = (*_MOVING, "z", "turn_x", "turn_y", "anchor_x", "anchor_y", "anchor_z", "aim_x", "aim_y", "aim_z", "cam_zoom")
_LEAST = 0.3  # pixels of the result; less can't be seen


class Shutter(NamedTuple):
    """For the whole app, from the settings."""
    on: bool = True
    angle: int = 360  # degrees: how long it is open. 360 is the whole time until the next frame
    phase: int = -180  # when it opens, counted from the frame. Minus half the angle: around the frame
    samples: int = MOST

    @classmethod
    def of(cls, settings) -> "Shutter":
        return cls(settings.get("blur_on"), min(max(settings.get("blur_angle"), 0), 720),
                   min(max(settings.get("blur_phase"), -360), 360), min(max(settings.get("blur_samples"), 2), MOST))


def trail(project: Project, layer: Layer, now: float, shutter: Shutter) -> tuple[np.ndarray, ...]:
    """Where the layer is while the shutter is open. Empty if there is nothing to blur."""
    if not (layer.motion_blur and shutter.on and shutter.angle > 0) or layer.kind == "adjust":
        return ()
    chain = chain_of(project, layer)
    if not _moves(chain, _MOVING):
        return ()
    low, high = _open(project, chain, now, shutter, _MOVING)
    if high - low < 1e-5:
        return ()
    times = np.linspace(low, high, _PLACES)
    if any(one.follow for one in chain):  # what is tracked goes in steps, from frame to frame
        steps = np.arange(math.floor((low - now) / project.frame), math.ceil((high - now) / project.frame) + 1)
        known = np.array([pose_of(project, layer, now + step * project.frame).frame for step in steps])
        place = np.clip((times - now) / project.frame - steps[0], 0, len(steps) - 1)
        first = np.minimum(place.astype(int), len(steps) - 2)
        part = (place - first)[:, None, None]
        poses = known[first] * (1 - part) + known[first + 1] * part
    else:
        poses = [pose_of(project, layer, float(time)).frame for time in times]
    return tuple(poses) if np.ptp(np.array(poses), axis=0).max() > 1e-6 else ()


def deep_trail(project: Project, layer: Layer, now: float, shutter: Shutter) -> tuple[float, ...]:
    """The moments that count for a layer in 3D space. The camera can move as well."""
    if not (layer.motion_blur and shutter.on and shutter.angle > 0) or layer.kind == "adjust":
        return ()
    chains = [chain_of(project, layer)]
    camera = space.camera_of(project, now)
    if camera:
        chains.append(chain_of(project, camera))
    if not any(_moves(chain, _MOVING_DEEP) for chain in chains):
        return ()
    spans = [_open(project, chain, now, shutter, _MOVING_DEEP) for chain in chains]
    low, high = max(span[0] for span in spans), min(span[1] for span in spans)
    return tuple(map(float, np.linspace(low, high, _PLACES))) if high - low >= 1e-5 else ()


def _moves(chain: list[Layer], names) -> bool:
    return any(one.follow or any(one.move_keys(name) for name in names) for one in chain)


def _open(project: Project, chain: list[Layer], now: float, shutter: Shutter, names) -> tuple[float, float]:
    """From when to when the shutter is open."""
    low = now + project.frame * shutter.phase / 360
    high = low + project.frame * shutter.angle / 360
    # A jump between two hold keyframes is no movement, or the picture would be seen twice.
    moment = now
    for i, one in enumerate(chain):
        if i:
            moment = moment_for(chain[i - 1], one, moment)
        for name in names:
            keys = one.move_keys(name)
            for before, key in zip(keys, keys[1:]):
                if before.ease == "hold" and not before.bend and before.value != key.value:
                    jump = now + one.time_of(key.time) - moment
                    if jump <= now + 1e-5:
                        low = max(low, jump + 1e-5)
                    else:
                        high = min(high, jump - 1e-5)
    return low, high


def length(poses, own, scale: float) -> float:
    """The longest way of a corner, in pixels of the result."""
    corners = np.array([(x * own[0] / 2, y * own[1] / 2, 1) for x in (-1, 1) for y in (-1, 1)]).T
    places = np.array([(pose @ corners)[:2] for pose in poses])
    return float(np.hypot(*np.moveaxis(np.diff(places, axis=0), 1, 0)).sum(0).max()) * scale


def visible(poses, own, scale: float) -> bool:
    return len(poses) > 1 and length(poses, own, scale) >= _LEAST


_SMEAR = """
#version 330
in vec2 place;
out vec4 result;
uniform sampler2D first;  // premultiplied
uniform vec2 area, dots, size;
uniform mat3 poses[%d];
uniform int count;
void main() {
    vec4 sum = vec4(0.0);
    vec2 at = place * area;
    for (int i = 0; i < count; i++) {
        float t = (float(i) + 0.5) / float(count) * float(%d);
        int k = min(int(t), %d);
        mat3 pose = poses[k] + (poses[k + 1] - poses[k]) * (t - float(k));
        mat2 form = mat2(pose);
        if (abs(determinant(form)) < 1e-9) continue;
        vec2 own = inverse(form) * (at - pose[2].xy) / size + 0.5;
        vec2 pixel = vec2(length(form[0]), length(form[1])) * size * dots / area;
        vec2 edge = clamp(min(own, 1.0 - own) * pixel + 0.5, 0.0, 1.0);
        float cover = edge.x * edge.y;
        if (cover > 0.0) sum += textureLod(first, clamp(own, 0.0, 1.0), 0.0) * cover;
    }
    result = sum / float(count);
}
""" % (_PLACES, _PLACES - 1, _PLACES - 2)


class Smear:
    """Draws the average. Lives in one OpenGL context."""

    def __init__(self, context: moderngl.Context, vertex: str):
        self._program = context.program(vertex_shader=vertex, fragment_shader=_SMEAR)
        self._mesh = context.vertex_array(self._program, [])

    def draw(self, target: moderngl.Framebuffer, texture: moderngl.Texture, poses, size, area, samples: int) -> None:
        """`size`: of the layer with its margin, `area`: of everything that is drawn, both in pixels of the project."""
        program = self._program
        program["first"].value = 0
        program["area"].value, program["dots"].value, program["size"].value = area, target.size, size
        program["poses"].write(np.array([pose.T for pose in poses], np.float32).tobytes())
        # One per pixel of the way looks the same as any larger number.
        way = length(poses, size, target.size[0] / area[0])
        program["count"].value = max(2, min(math.ceil(way) + 8, samples))
        target.use()
        texture.use(0)
        self._mesh.render(moderngl.TRIANGLES, 3)

    def release(self) -> None:
        self._mesh.release()
        self._program.release()
