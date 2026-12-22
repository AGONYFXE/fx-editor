"""Masks, and Liquify. Masks are drawn by the processor, because it is exact and
only needed again when one changes; the rest is done by the graphics card."""
import math

import cv2
import moderngl
import numpy as np
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen

from app.effects.shapes import Mesh, Outline

MODES = ("add", "subtract", "intersect", "difference")
_SOFT = 6.0  # pixels: a softer edge than this needs no more detail

BODIES = {
    # One mask joins those before it. second: the mask, larger than the picture by its feather
    "mask_add": """
uniform int mode;
uniform bool invert, begins;
uniform float start, opacity;
uniform vec2 whole;
void main() {
    float m = textureLod(second, here() / whole + 0.5, 0.0).r;
    m = clamp(invert ? 1.0 - m : m, 0.0, 1.0) * opacity;
    float a = begins ? start : texture(first, place).r;
    if (mode == 0) a = a + m - a * m;
    else if (mode == 1) a *= 1.0 - m;
    else if (mode == 2) a *= m;
    else a = abs(a - m);
    result = vec4(a);
}""",
    "mask_cut": "void main() { result = texture(first, place) * texture(second, place).r; }",

    # second: the mesh. Its cells are larger than pixels, so it is read as a smooth curve.
    "liquify": """
uniform mat2 to_mesh, from_mesh;
uniform vec2 mesh_at;
uniform float part;
uniform bool holds, hold_invert;
uniform float hold_part;
uniform vec2 hold_whole;
uniform sampler2D hold;
vec2 pushed(vec2 at) {
    vec2 cells = vec2(textureSize(second, 0));
    vec2 p = clamp(at, 0.0, 1.0) * cells - 0.5, f = fract(p), low = floor(p) + 0.5;
    vec2 a = (1.0 - f) * (1.0 - f) * (1.0 - f) / 6.0, d = f * f * f / 6.0;
    vec2 b = (4.0 - 6.0 * f * f + 3.0 * f * f * f) / 6.0, c = 1.0 - a - b - d;
    vec2 one = a + b, two = c + d;
    vec2 x = (low + b / one - 1.0) / cells, y = (low + d / two + 1.0) / cells;
    return (textureLod(second, vec2(x.x, x.y), 0.0).rg * one.x + textureLod(second, vec2(y.x, x.y), 0.0).rg * two.x) * one.y
         + (textureLod(second, vec2(x.x, y.y), 0.0).rg * one.x + textureLod(second, vec2(y.x, y.y), 0.0).rg * two.x) * two.y;
}
void main() {
    vec2 p = here();
    float strong = part;
    if (holds) {
        float m = textureLod(hold, p / hold_whole + 0.5, 0.0).r;
        strong *= 1.0 - (hold_invert ? 1.0 - m : m) * hold_part;
    }
    result = pick(p + from_mesh * pushed(to_mesh * (p - mesh_at) + 0.5) * strong) * window();
}""",
}


def path_of(outline: Outline, matrix, middle) -> QPainterPath:
    """The outline somewhere else: matrix x (place - 0.5) + middle."""
    def put(place) -> QPointF:
        x, y = place[0] - 0.5, place[1] - 0.5
        return QPointF(matrix[0][0] * x + matrix[0][1] * y + middle[0], matrix[1][0] * x + matrix[1][1] * y + middle[1])
    curves, path = outline.curves(), QPainterPath()
    path.setFillRule(Qt.WindingFill)
    path.moveTo(put(curves[0][0]))
    for a, b, c, d in curves:
        path.lineTo(put(d)) if a == b and c == d else path.cubicTo(put(b), put(c), put(d))
    path.closeSubpath()
    return path


def drawn(path: QPainterPath, size: tuple[int, int], scale: tuple[float, float], more: float, blur: float) -> np.ndarray:
    """What is inside, 0 to 255. `more`: how much further than the outline, in its own pixels; `blur` in those of the result."""
    image = QImage(size[0], size[1], QImage.Format_Grayscale8)
    image.fill(0)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.translate(size[0] / 2, size[1] / 2)
    painter.scale(*scale)
    painter.fillPath(path, QColor(255, 255, 255))
    if more:
        color = QColor(255, 255, 255) if more > 0 else QColor(0, 0, 0)
        painter.strokePath(path, QPen(color, 2 * abs(more), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    painter.end()
    data = np.frombuffer(image.constBits(), np.uint8).reshape(size[1], image.bytesPerLine())[:, :size[0]]
    if blur > 0.02:
        return cv2.GaussianBlur(data.astype(np.float32) / 255, (0, 0), blur, borderType=cv2.BORDER_REPLICATE)
    return data.copy()


class Cutting:
    """A part of EffectDrawer."""

    def _begin_cutting(self) -> None:
        self._sheets: dict[tuple, moderngl.Texture] = {}  # masks and meshes on the graphics card
        self._sheets_used: set[tuple] = set()

    def _tidy_cutting(self, everything: bool = False) -> None:
        for key in list(self._sheets):
            if everything or key not in self._sheets_used:
                self._sheets.pop(key).release()
        self._sheets_used.clear()

    def _sheet_of(self, key: tuple, make) -> moderngl.Texture:
        self._sheets_used.add(key)
        if key not in self._sheets:
            array = make()
            parts = array.shape[2] if array.ndim == 3 else 1
            texture = self._context.texture((array.shape[1], array.shape[0]), parts, np.ascontiguousarray(array).tobytes(), alignment=1,
                                            dtype="f1" if array.dtype == np.uint8 else "f4")
            texture.repeat_x = texture.repeat_y = False
            texture.filter = (moderngl.LINEAR, moderngl.LINEAR)
            self._sheets[key] = texture
        return self._sheets[key]

    @staticmethod
    def _frame_of(s, v: dict) -> tuple:
        """Where the layer is on the sheet. That differs only for adjustment layers, which work on the whole picture."""
        return v.get("frame") or (((s.own[0], 0.0), (0.0, s.own[1])), (0.0, 0.0), 1.0)

    def _cover(self, s, v: dict) -> tuple[moderngl.Texture, tuple[float, float]]:
        """The inside of a mask with its feather, and how much of the layer that picture shows."""
        matrix, middle, unit = self._frame_of(s, v)
        sigma, more = v["feather"] * unit / 4, v["grow"] * unit
        scale = s.pixels[0] / s.buf[0], s.pixels[1] / s.buf[1]
        size, whole, blur = s.pixels, s.buf, 0.0
        if sigma > 0:  # the edge fades beyond the picture as well
            less = min(1.0, _SOFT / (sigma * max(scale)))
            scale = scale[0] * less, scale[1] * less
            blur = sigma * max(scale)
            size = tuple(2 * math.ceil(3 * blur) + max(1, math.ceil(n * less)) for n in s.pixels)
            whole = size[0] / scale[0], size[1] / scale[1]
        key = "mask", v["path"], matrix, middle, more, blur, size, scale
        return self._sheet_of(key, lambda: drawn(path_of(v["path"], matrix, middle), size, scale, more, blur)), whole

    def joined_masks(self, s, masks: list[dict]) -> moderngl.Texture | None:
        """How much stays of each place. None: everything."""
        result = None
        for v in masks:
            if v["mode"] == "none":
                continue
            cover, whole = self._cover(s, v)
            result = self._step("mask_add", s, result or cover, cover, begins=result is None, whole=whole,
                                start=0.0 if v["mode"] in ("add", "difference") else 1.0, mode=MODES.index(v["mode"]),
                                invert=v["invert"], opacity=v["opacity"] / 100)
        return result

    def _masked(self, s, first, masks: list[dict]) -> moderngl.Texture:
        stays = self.joined_masks(s, masks)
        if stays is None:
            return first
        s.framed, s.solid = s.framed or s.solid, False  # from here on it is a cut-out
        return self._step("mask_cut", s, first, stays)

    def _liquify(self, s, first):
        v, mesh = s.v, s.v["mesh"]
        if mesh.empty or not v["percent"]:
            return first
        matrix, middle, unit = self._frame_of(s, v)
        matrix = np.array(matrix)
        if abs(np.linalg.det(matrix)) < 1e-9:
            return first
        table = self._sheet_of(("mesh", mesh), lambda: mesh.array)
        held, frozen = {}, v.get("frozen")
        if frozen:
            cover, whole = self._cover(s, frozen)
            cover.use(2)
            held = {"hold": 2, "hold_whole": whole, "hold_invert": frozen["invert"], "hold_part": frozen["opacity"] / 100}
        return self._step("liquify", s, first, table, edges=s.edges, part=v["percent"] / 100, holds=bool(frozen),
                          to_mesh=tuple(np.linalg.inv(matrix).T.ravel()), from_mesh=tuple(matrix.T.ravel()),
                          mesh_at=(middle[0] + v["shift_x"] * unit, middle[1] + v["shift_y"] * unit), **held)


def grow(v: dict, own) -> float:
    """How far Liquify can push something out of the layer."""
    mesh: Mesh = v["mesh"]
    return math.hypot(mesh.most[0] * own[0], mesh.most[1] * own[1]) * abs(v["percent"]) / 100
