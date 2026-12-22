"""Solids: shapes of one color or a gradient, drawn by the graphics card, so
that their edges are sharp at any size."""
import math

import moderngl
import numpy as np

from app.project.model import Layer

_MOST_CORNERS = 120

_SOLID = """
#version 330
in vec2 place;
out vec4 result;  // premultiplied
uniform vec2 buf, half_size;   // pixels of the layer: what is drawn, and half of the shape
uniform float ratio;           // pixels of the result for each of these
uniform int shape;             // 0 full, 1 circle, 2 box, 3 corners, 4 ring
uniform float rounding, inner, soft;
uniform bool invert;
uniform int count;
uniform vec2 corners[%d];
uniform int paint;             // 0 one color, 1 linear, 2 radial
uniform vec3 color, second;
uniform vec2 way;

float ellipse(vec2 p, vec2 r) {  // close to the distance, and exact for circles
    if (abs(r.x - r.y) < 0.01) return length(p) - r.x;
    vec2 q = p / r;
    float k = length(q), g = length(q / r);
    return g < 1e-9 ? -min(r.x, r.y) : k * (k - 1.0) / g;
}
float box(vec2 p, vec2 b, float r) {
    vec2 q = abs(p) - b + r;
    return length(max(q, 0.0)) + min(max(q.x, q.y), 0.0) - r;
}
float outline(vec2 p) {
    float d = dot(p - corners[0], p - corners[0]), s = 1.0;
    for (int i = 0, j = count - 1; i < count; j = i, i++) {
        vec2 e = corners[j] - corners[i], w = p - corners[i];
        vec2 b = w - e * clamp(dot(w, e) / dot(e, e), 0.0, 1.0);
        d = min(d, dot(b, b));
        bvec3 c = bvec3(p.y >= corners[i].y, p.y < corners[j].y, e.x * w.y > e.y * w.x);
        if (all(c) || all(not(c))) s = -s;
    }
    return s * sqrt(d);
}

void main() {
    vec2 p = (place - 0.5) * buf;
    float d = -1e6;
    if (shape == 1) d = ellipse(p, half_size);
    else if (shape == 2) d = box(p, half_size, rounding);
    else if (shape == 3) d = outline(p) - rounding;
    else if (shape == 4) d = max(ellipse(p, half_size), -ellipse(p, half_size * inner));
    else if (soft > 0.0) d = box(p, half_size - soft * 0.5, 0.0);
    float wide = max(soft, 1.0 / ratio);
    float cover = clamp(0.5 - d / wide, 0.0, 1.0);
    if (soft > 0.0) cover = cover * cover * (3.0 - 2.0 * cover);
    if (invert) cover = 1.0 - cover;
    vec3 c = color;
    if (paint == 1) c = mix(color, second, clamp(dot(p, way) / max(dot(abs(way), half_size), 1.0) * 0.5 + 0.5, 0.0, 1.0));
    if (paint == 2) c = mix(color, second, clamp(length(p / half_size), 0.0, 1.0));
    result = vec4(c * cover, cover);
}
""" % _MOST_CORNERS


def corners_of(layer: Layer) -> np.ndarray:
    """Of a polygon or star that fills the layer's size exactly, from its middle."""
    solid = layer.solid
    count = min(max(solid.points, 3), _MOST_CORNERS // 2)
    if solid.shape == "star":
        turns = np.arange(count * 2) * math.pi / count
        sizes = np.where(np.arange(count * 2) % 2, layer.inner / 100, 1.0)
    else:
        turns, sizes = np.arange(count) * 2 * math.pi / count, np.ones(count)
    places = np.column_stack([np.sin(turns), -np.cos(turns)]) * sizes[:, None]
    low, high = places.min(0), places.max(0)
    return (places - (low + high) / 2) / np.maximum(high - low, 1e-6) * (layer.width, layer.height)


def _inset(places: np.ndarray, way: float) -> np.ndarray:
    """The corners of the same outline, moved inward, so that rounding keeps its size."""
    before, after = np.roll(places, 1, 0), np.roll(places, -1, 0)

    def inward(a, b):
        edge = b - a
        return np.column_stack([-edge[:, 1], edge[:, 0]]) / np.maximum(np.linalg.norm(edge, axis=1), 1e-9)[:, None]
    one, two = inward(before, places), inward(places, after)
    middle = one + two
    size = np.maximum((middle * one).sum(1), 0.15)
    return places + middle / size[:, None] * way


def margin_of(layer: Layer) -> float:
    """How far its soft edge reaches out of the shape."""
    return 0.0 if layer.solid.shape == "full" else layer.edge_soft / 2 + 1.0


def _color(text: str) -> tuple[float, float, float]:
    return tuple(int(text[i:i + 2], 16) / 255 for i in (1, 3, 5))


class Solids:
    """Lives in one OpenGL context."""

    def __init__(self, context: moderngl.Context, vertex: str):
        self._program = context.program(vertex_shader=vertex, fragment_shader=_SOLID)
        self._mesh = context.vertex_array(self._program, [])

    def draw(self, target: moderngl.Framebuffer, layer: Layer, buf: tuple[float, float]) -> None:
        """`layer` as it is at that moment."""
        solid, program = layer.solid, self._program
        size = np.array([layer.width, layer.height], float)
        small, rounding, places = float(size.min()) / 2, 0.0, np.zeros((1, 2))
        if solid.shape in ("polygon", "star"):
            places = corners_of(layer)
            # As round as the space inside of the shape allows.
            ways = np.linalg.norm(places, axis=1).min() * (0.5 if solid.shape == "polygon" else 0.25)
            rounding = layer.round / 100 * ways
            places = _inset(places, rounding) if rounding > 0 else places
        elif solid.shape == "line":
            rounding = layer.round / 100 * small
        elif solid.shape == "box":
            rounding = layer.round / 100 * small
        shape = {"full": 0, "circle": 1, "box": 2, "line": 2, "polygon": 3, "star": 3, "ring": 4}[solid.shape]
        turn = math.radians(layer.paint_turn)
        padded = np.zeros((_MOST_CORNERS, 2), np.float32)
        padded[:len(places)] = places
        for name, value in (
                ("buf", buf), ("half_size", tuple(size / 2)), ("ratio", target.size[0] / buf[0]), ("shape", shape), ("rounding", rounding),
                ("inner", layer.inner / 100), ("soft", layer.edge_soft), ("invert", solid.invert), ("count", len(places)),
                ("paint", ("color", "linear", "radial").index(solid.paint)), ("color", _color(solid.color)),
                ("second", _color(solid.second)), ("way", (math.cos(turn), math.sin(turn)))):
            program[name].value = value
        program["corners"].write(padded.tobytes())
        target.use()
        self._mesh.render(moderngl.TRIANGLES, 3)

    def release(self) -> None:
        self._mesh.release()
        self._program.release()
