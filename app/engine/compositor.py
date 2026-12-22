"""Puts layers on top of each other on the graphics card. The preview and the
export both use this, so an export looks like the preview."""
import dataclasses
import math
from dataclasses import dataclass
from typing import NamedTuple

import moderngl
import numpy as np

from app.effects.draw import EffectDrawer, Sheet, grow, spread, values_at
from app.engine.deep import Deep, glows, tied
from app.engine.beyond import footage, goes_on, largest, padding, reach_of, wanted
from app.engine.motion_blur import MOST, Smear, visible
from app.engine.models import Model
from app.engine.poses import around, fills, shifted
from app.engine.decoder import Picture
from app.engine.solids import Solids, margin_of
from app.engine.stage import Stage, facing
from app.project.model import BLEND_KEYS, Layer, Project
from app.project.motion import Pose, pose_of
from app.project.space import NEAR, flat_through, seen_scale

_VERTEX = """
#version 330
out vec2 place;
void main() {
    place = vec2((gl_VertexID << 1) & 2, gl_VertexID & 2);
    gl_Position = vec4(place * 2.0 - 1.0, 0.0, 1.0);
}
"""

# Pictures are kept with their top row first, also in the frame buffers.
_LAYER = """
#version 330
in vec2 place;
out vec4 result;
uniform sampler2D behind, first, second, third;
uniform int kind;        // 0 rgba, 1 nv12, 2 separate color planes, 3 with effects: premultiplied,
                         // 4 everything below, for adjustment layers
uniform bool alone;      // draw only this layer, premultiplied, for its effects
uniform vec2 dots;       // pixels of the result
uniform int blend, turn;
uniform bool full;
uniform vec2 area;       // size of the project's picture
uniform vec2 middle;     // of the layer's picture
uniform mat2 inverse;    // from the project's picture to the layer's own pixels
uniform vec2 scale, size;
uniform vec2 frame_middle, frame_scale;  // the same for its frame, which differs when stabilized
uniform mat2 frame_inverse;
uniform bool tilted;     // in 3D space: this takes the place of all of these
uniform mat3 back;
uniform vec4 crop;       // left, top, right, bottom of the frame, 0 to 1
uniform vec3 used;       // used part of each row: brightness, color; rows
uniform vec2 luma;       // kr, kb
uniform float opacity;
uniform sampler2D mask;  // of the Roto Brush
uniform int cut, view;   // cut: 0 no mask, 1 keep the subject, 2 the rest; view: 0 result, 1 outline, 2 overlay, 3 mask
uniform float clean, reach;
uniform sampler2D limit; // of an adjustment layer with masks: where it is seen
uniform bool limited;
uniform bool glass;      // the result can be transparent, and is premultiplied: a comp in another one

vec4 whole(vec4 c) { return c.a > 1e-5 ? vec4(c.rgb / c.a, c.a) : vec4(0.0); }

vec4 picture(vec2 at) {
    if (turn == 1) at = vec2(1.0 - at.y, at.x);
    else if (turn == 2) at = 1.0 - at;
    else if (turn == 3) at = vec2(at.y, 1.0 - at.x);
    vec2 rows = vec2(textureSize(first, 0));
    if (kind == 0) return texture(first, at);
    if (kind == 3) return whole(texture(first, at));
    float edge = used.x - 0.5 / rows.x;
    float y = texture(first, vec2(min(at.x * used.x, edge), at.y)).r;
    vec2 size2 = vec2(textureSize(second, 0));
    vec2 at2 = vec2(min(at.x * used.y, used.y - 0.5 / size2.x), at.y);
    vec2 c = kind == 1 ? texture(second, at2).rg : vec2(texture(second, at2).r, texture(third, at2).r);
    if (full) { c -= 128.0 / 255.0; }
    else { y = (y - 16.0 / 255.0) * 255.0 / 219.0; c = (c - 128.0 / 255.0) * 255.0 / 224.0; }
    float r = y + 2.0 * (1.0 - luma.x) * c.y;
    float b = y + 2.0 * (1.0 - luma.y) * c.x;
    float g = (y - luma.x * r - luma.y * b) / (1.0 - luma.x - luma.y);
    return vec4(clamp(vec3(r, g, b), 0.0, 1.0), 1.0);
}

float light(vec3 c) { return dot(c, vec3(0.3, 0.59, 0.11)); }
float range(vec3 c) { return max(c.r, max(c.g, c.b)) - min(c.r, min(c.g, c.b)); }
vec3 with_light(vec3 c, float wanted) {
    c += wanted - light(c);
    float l = light(c), low = min(c.r, min(c.g, c.b)), high = max(c.r, max(c.g, c.b));
    if (low < 0.0) c = l + (c - l) * l / (l - low);
    if (high > 1.0) c = l + (c - l) * (1.0 - l) / (high - l);
    return c;
}
vec3 with_range(vec3 c, float wanted) {
    float low = min(c.r, min(c.g, c.b)), span = range(c);
    return span > 0.0 ? (c - low) * wanted / span : vec3(0.0);
}
float burn(float b, float s) { return b >= 1.0 ? 1.0 : s <= 0.0 ? 0.0 : 1.0 - min(1.0, (1.0 - b) / s); }
float dodge(float b, float s) { return b <= 0.0 ? 0.0 : s >= 1.0 ? 1.0 : min(1.0, b / (1.0 - s)); }
float hard(float b, float s) { return s <= 0.5 ? 2.0 * b * s : 1.0 - 2.0 * (1.0 - b) * (1.0 - s); }
float soft(float b, float s) {
    if (s <= 0.5) return b - (1.0 - 2.0 * s) * b * (1.0 - b);
    float d = b <= 0.25 ? ((16.0 * b - 12.0) * b + 4.0) * b : sqrt(b);
    return b + (2.0 * s - 1.0) * (d - b);
}
float vivid(float b, float s) { return s <= 0.5 ? burn(b, 2.0 * s) : dodge(b, 2.0 * s - 1.0); }
float one(float b, float s) {
    switch (blend) {
        case 1: return min(b, s);
        case 2: return b * s;
        case 3: return burn(b, s);
        case 4: return b + s - 1.0;
        case 5: return max(b, s);
        case 6: return b + s - b * s;
        case 7: return dodge(b, s);
        case 8: return b + s;
        case 9: return hard(s, b);
        case 10: return soft(b, s);
        case 11: return hard(b, s);
        case 12: return vivid(b, s);
        case 13: return b + 2.0 * s - 1.0;
        case 14: return s <= 0.5 ? min(b, 2.0 * s) : max(b, 2.0 * s - 1.0);
        case 15: return vivid(b, s) < 0.5 ? 0.0 : 1.0;
        case 16: return abs(b - s);
        case 17: return b + s - 2.0 * b * s;
        case 18: return b - s;
        case 19: return s <= 0.0 ? (b <= 0.0 ? 0.0 : 1.0) : b / s;
    }
    return s;
}
vec3 blended(vec3 b, vec3 s) {
    if (blend == 20) return with_light(with_range(s, range(b)), light(b));
    if (blend == 21) return with_light(with_range(b, range(s)), light(b));
    if (blend == 22) return with_light(s, light(b));
    if (blend == 23) return with_light(b, light(s));
    return clamp(vec3(one(b.r, s.r), one(b.g, s.g), one(b.b, s.b)), 0.0, 1.0);
}

// How much of a pixel is inside a box. Edges are smooth, one pixel of the result wide.
float inside(vec2 at, vec2 low, vec2 high, vec2 grown) {
    vec2 pixel = grown * size * dots / area;
    vec2 from = (at - low) * pixel, to = (high - at) * pixel;
    return clamp(min(from.x, to.x) + 0.5, 0.0, 1.0) * clamp(min(from.y, to.y) + 0.5, 0.0, 1.0);
}

float held(vec2 at) { float m = texture(mask, clamp(at, 0.0, 1.0)).r; return cut == 2 ? 1.0 - m : m; }

// The color of the old background sits in the edge. Take it from further inside.
vec3 cleaned(vec3 color, vec2 at) {
    vec2 dot = 1.0 / vec2(textureSize(mask, 0)), x = vec2(dot.x * 2.5, 0.0), y = vec2(0.0, dot.y * 2.5);
    float l = held(at - x), r = held(at + x), t = held(at - y), b = held(at + y);
    vec2 way = vec2(r - l, b - t);
    float soft = 1.0 - (l + r + t + b + held(at)) / 5.0;
    if (soft < 0.01 || length(way) < 0.02) return color;
    vec4 inner = picture(clamp(at + normalize(way) * dot * reach, 0.0, 1.0));
    return mix(color, inner.rgb, clean * clamp(soft * 2.0, 0.0, 1.0) * inner.a);
}

vec3 viewed(vec3 color, vec2 at, vec2 pixel) {
    float m = held(at);
    if (view == 3) return vec3(m);
    if (view == 2) return mix(color, vec3(0.85, 0.05, 0.1), 0.6 * (1.0 - m));
    vec2 x = vec2(pixel.x, 0.0), y = vec2(0.0, pixel.y);
    float l = held(at - x), r = held(at + x), t = held(at - y), b = held(at + y);
    float low = min(m, min(min(l, r), min(t, b))), high = max(m, max(max(l, r), max(t, b)));
    return low < 0.5 && high >= 0.5 ? vec3(1.0, 0.15, 0.85) : color;
}

void main() {
    vec2 at = inverse * (place * area - middle) / size + 0.5;
    vec2 at_frame = frame_inverse * (place * area - frame_middle) / size + 0.5;
    vec2 grown = scale, frame_grown = frame_scale;
    float cover = 1.0;
    if (tilted) {
        vec3 p = back * vec3(place * area, 1.0);
        at = at_frame = p.xy / max(p.z, 1e-9) / size + 0.5;
        grown = frame_grown = area / (max(fwidth(at), 1e-9) * size * dots);
        cover = p.z > 1e-9 ? 1.0 : 0.0;
    }
    cover *= inside(at, vec2(0.0), vec2(1.0), grown) * inside(at_frame, crop.xy, 1.0 - crop.zw, frame_grown);
    vec4 color = kind == 4 ? (glass ? whole(texture(first, place)) : vec4(texture(first, place).rgb, 1.0)) : picture(clamp(at, 0.0, 1.0));
    if (cut > 0 && view > 0) color.rgb = viewed(color.rgb, at, 1.1 * area / (dots * scale * size));
    else if (cut > 0) {
        if (clean > 0.0) color.rgb = cleaned(color.rgb, at);
        cover *= held(at);
    }
    if (limited) cover *= texture(limit, place).r;
    float alpha = color.a * opacity * cover;
    if (alone) { result = vec4(color.rgb * alpha, alpha); return; }
    vec4 below = texelFetch(behind, ivec2(gl_FragCoord.xy), 0);
    if (!glass) { result = vec4(mix(below.rgb, blended(below.rgb, color.rgb), alpha), 1.0); return; }
    if (kind == 4) {  // only changes what is there, and looks as it would on a black background
        vec4 new = vec4(color.rgb * color.a, color.a);
        if (blend > 0) { new.a = max(new.a, below.a); new.rgb = min(blended(below.rgb, new.rgb), new.a); }
        result = mix(below, new, opacity * cover);
        return;
    }
    vec3 over = mix(color.rgb, blended(clamp(whole(below).rgb, 0.0, 1.0), color.rgb), below.a);
    result = vec4(mix(below.rgb, over, alpha), below.a + alpha * (1.0 - below.a));
}
"""

_SHOW = """
#version 330
in vec2 place;
out vec4 result;
uniform sampler2D first;
uniform bool flip;
uniform bool glass;
uniform vec2 begin, part;  // the project's picture, without what was drawn around it
void main() {
    result = texture(first, begin + part * vec2(place.x, flip ? 1.0 - place.y : place.y));
    if (!glass) result.a = 1.0;
}
"""

_LUMA = {"bt709": (0.2126, 0.0722), "bt601": (0.299, 0.114), "bt2020": (0.2627, 0.0593)}
_KINDS = {"rgba": 0, "nv12": 1, "yuv": 2}
_MOST_PIXELS = 24_000_000  # of one layer with effects


class Below(NamedTuple):
    """What lies under a layer, finished, for when only that layer and those above it change."""
    name: tuple  # what it depends on apart from the layers themselves
    count: int  # how many layers are in it
    data: bytes  # half floats, so that nothing is lost

    @property
    def nbytes(self) -> int:
        return len(self.data)


@dataclass
class Item:
    """A layer together with its current picture."""
    layer: Layer
    picture: Picture | None  # adjustment layers have none
    pose: Pose | None = None  # without one it is simply where its own numbers say
    seconds: float = 0.0  # moment of the project, for effects that move
    mask: np.ndarray | None = None  # of the Roto Brush, 0 to 255
    view: int = 0  # instead of the result: 1 outline, 2 overlay, 3 the mask
    inside: "list[Item] | None" = None  # for a comp: what is in it
    area: tuple[int, int] = (0, 0)  # and its size
    trail: tuple[np.ndarray, ...] = ()  # for motion blur: where it is while the shutter is open
    samples: int = MOST
    deep: Deep | None = None  # in 3D space
    model: Model | None = None


def _alike(one, two) -> bool:
    return one is two or one is not None and two is not None and np.array_equal(one, two)


def same_item(a: Item, b: Item) -> bool:
    """Do both look the same? Pictures and masks are never changed in place."""
    return (a.picture is b.picture and a.mask is b.mask and a.view == b.view and a.seconds == b.seconds
            and a.samples == b.samples and a.area == b.area and len(a.trail) == len(b.trail)
            and (a.pose is b.pose or a.pose is not None and b.pose is not None
                 and _alike(a.pose.frame, b.pose.frame) and _alike(a.pose.picture, b.pose.picture))
            and all(map(_alike, a.trail, b.trail)) and (a.layer is b.layer or a.layer == b.layer)
            and a.model is b.model and (a.deep is b.deep or a.deep is not None and a.deep.same(b.deep))
            and (a.inside is None) == (b.inside is None)
            and (a.inside is None or len(a.inside) == len(b.inside) and all(map(same_item, a.inside, b.inside))))


class _Textures:
    def __init__(self):
        self.shown: Picture | None = None
        self.shape = None
        self.textures: list[moderngl.Texture] = []

    def release(self):
        for texture in self.textures:
            texture.release()
        self.textures = []


class Compositor:
    """Lives in one OpenGL context. Comps have one each, which uses the tools of
    the `outer` one and gives a picture that can be transparent."""

    def __init__(self, context: moderngl.Context, outer: "Compositor | None" = None):
        self.context, self._outer = context, outer
        self._layer = outer._layer if outer else context.program(vertex_shader=_VERTEX, fragment_shader=_LAYER)
        self._show = outer._show if outer else context.program(vertex_shader=_VERTEX, fragment_shader=_SHOW)
        self._layer_mesh = outer._layer_mesh if outer else context.vertex_array(self._layer, [])
        self._show_mesh = outer._show_mesh if outer else context.vertex_array(self._show, [])
        self._comps: dict[int, Compositor] = {}
        self._kept: moderngl.Texture | None = None  # a finished picture from the frame cache
        for number, name in enumerate(("behind", "first", "second", "third", "mask", "limit")):
            self._layer[name].value = number
        self._show["first"].value = 0
        self._targets: list[moderngl.Framebuffer] = []
        self._output: moderngl.Framebuffer | None = None
        self._size = self._whole = (0, 0)  # of the result, and with what is drawn around it
        self._more = (1.0, 1.0)  # for comps: how much larger the result is than the comp
        self._pictures: dict[int, _Textures] = {}
        self._effects = outer._effects if outer else EffectDrawer(context, _VERTEX)
        self._smear = outer._smear if outer else Smear(context, _VERTEX)
        self._solids = outer._solids if outer else Solids(context, _VERTEX)
        self._stage = outer._stage if outer else None  # only made when something is in 3D space
        self._masks: dict[int, tuple[np.ndarray, moderngl.Texture]] = {}
        self._limit: moderngl.Texture | None = None
        self._result = 0
        self._last: tuple = (None, [])  # what was drawn last, to find out what has changed since
        self._kept_below: moderngl.Framebuffer | None = None  # the picture under the layer that changes
        self._below_count = 0  # how many layers are in it; 0: it is of no use

    def _resize(self, size: tuple[int, int], pads: tuple[int, int], extra: tuple[int, int]) -> None:
        whole = size[0] + 2 * pads[0], size[1] + 2 * pads[1]
        self._show["begin"].value = (pads[0] - extra[0]) / whole[0], (pads[1] - extra[1]) / whole[1]
        self._more = 1 + 2 * extra[0] / size[0], 1 + 2 * extra[1] / size[1]
        size = size[0] + 2 * extra[0], size[1] + 2 * extra[1]
        self._show["part"].value = size[0] / whole[0], size[1] / whole[1]
        if size != self._size:
            self._drop([self._output] if self._output else [])
            self._output = self.context.framebuffer([self.context.texture(size, 4, dtype="f2" if self._outer else "f1")])
            self._output.color_attachments[0].repeat_x = self._output.color_attachments[0].repeat_y = False
            self._size = size
        if whole != self._whole:
            self._drop(self._targets)
            self._forget_below()
            self._targets = [self.context.framebuffer([self.context.texture(whole, 4, dtype="f2")]) for _ in range(2)]
            for target in self._targets:
                target.color_attachments[0].repeat_x = target.color_attachments[0].repeat_y = False
            self._whole = whole

    @staticmethod
    def _drop(targets) -> None:
        for target in targets:
            target.color_attachments[0].release()
            target.release()

    def _upload(self, layer_id: int, picture: Picture, small: bool) -> _Textures:
        own = self._pictures.setdefault(layer_id, _Textures())
        if own.shown is picture:
            return own
        shape = (picture.kind, [(row, rows) for _, row, rows in picture.planes])
        if shape != own.shape:
            own.release()
            own.shape = shape
            parts = {"rgba": (4,), "nv12": (1, 2), "yuv": (1, 1, 1)}[picture.kind]
            for (_, row, rows), part in zip(picture.planes, parts):
                texture = self.context.texture((row // part, rows), part)
                texture.repeat_x = texture.repeat_y = False
                own.textures.append(texture)
        for (data, _, _), texture in zip(picture.planes, own.textures):
            texture.write(data)
            if small:  # shrinking needs these to stay free of jagged edges
                texture.build_mipmaps()
                texture.filter = (moderngl.LINEAR_MIPMAP_LINEAR, moderngl.LINEAR)
            else:
                texture.filter = (moderngl.LINEAR, moderngl.LINEAR)
        own.shown = picture
        return own

    def compose(self, size: tuple[int, int], area: tuple[int, int], items: list[Item],
                extra: tuple[int, int] = (0, 0), lower: frozenset[int] = frozenset(),
                below: Below | None = None) -> Below | None | bool:
        """`items` from the bottom up. `size` is that of the result; `area`
        that of the project, which positions are measured in. `extra`: pixels
        that the result has left and right, and above and below, on top of that.

        `lower`: layers whose picture is wanted to keep, and comes back. `below`: that
        picture from an earlier time; its layers then need no pictures of their own. False
        comes back if it doesn't fit any more, and nothing has been drawn."""
        ready, pads = self._prepared(size, area, items, extra)
        leaders = {item.layer.link.layer for item in items if item.layer.link}
        count = next((i for i, (item, *_) in enumerate(ready) if item.layer.id not in lower), 0) if lower else 0
        count = self._together(ready, count)
        name = size, pads, area, extra, tuple((item.layer.id, item.layer.id in leaders, room.tobytes(), need.tobytes())
                                              for item, _, _, room, need in ready[:count])
        if below and (below.name != name or below.count != count):
            return False
        start, save = self._plan_steps((size, pads, area, extra, frozenset(leaders)), ready, below)
        for layer_id in self._comps.keys() - {item.layer.id for item in items if item.inside is not None}:
            self._comps.pop(layer_id).release()
        for item, effects, own, _, need in ready[start:]:  # all comps first, as they use the same tools
            if item.inside is not None:
                # As much detail as is seen, in steps, so that the size is not always new.
                seen = max(np.hypot(*item.pose.frame[:2, :2]).max(), np.hypot(*item.pose.picture[:2, :2]).max())
                # A comp that fills the picture has exactly its pixels, so that nothing gets softer.
                ratio = min(1.0, math.ceil(seen * (2 if effects else 1) * 16 - 1e-6) / 16 * size[0] / area[0])
                comp = self._comps.get(item.layer.id) or self._comps.setdefault(item.layer.id, Compositor(self.context, self))
                dots = tuple(max(1, round(side * ratio)) for side in item.area)
                comp.compose(dots, item.area, item.inside, tuple(
                    math.ceil(one / side * dot / 32 - 1e-6) * 32 for one, side, dot in zip(need, own, dots)))
        glass = self._outer is not None
        self._layer["glass"].value = self._show["glass"].value = glass
        self._resize(size, pads, extra)
        shift = pads[0] * area[0] / size[0], pads[1] * area[1] / size[1]  # in pixels of the project
        whole = (area[0] + 2 * shift[0], area[1] + 2 * shift[1]) if any(pads) else area
        context = self.context
        context.disable(moderngl.BLEND | moderngl.DEPTH_TEST | moderngl.CULL_FACE)
        for layer_id in self._pictures.keys() - {item.layer.id for item in items}:
            self._pictures.pop(layer_id).release()
        for layer_id in self._masks.keys() - {item.layer.id for item in items if item.mask is not None}:
            self._masks.pop(layer_id)[1].release()
        self._result = 0
        if below:
            self._targets[0].color_attachments[0].write(below.data)
        elif start:
            context.copy_framebuffer(self._targets[0], self._kept_below)
        else:
            self._targets[0].clear(0, 0, 0, 0 if glass else 1)
        made, done = None, start
        if any(item.deep and tied(item.layer) for item, *_ in ready[start:]):
            self._set_stage(ready[start:], size, area, shift, whole)
        for number, (item, effects, own, room, need) in enumerate(ready[start:], start):
            if number < done:
                continue
            if number == save:
                self._keep_below(number)
            if number == count and count and not below:
                made = Below(name, count, self._targets[self._result].read(components=4, dtype="f2"))
            if item.deep and tied(item.layer):
                while done < len(ready) and ready[done][0].deep and tied(ready[done][0].layer):
                    done += 1
                self._draw_space(ready[number:done], whole)
                continue
            done = number + 1
            layer, picture, back = item.layer, item.picture, None
            pose = shifted(item.pose, *shift)
            if layer.kind == "adjust":
                textures, crop = [self._changed_below(layer, item.pose, effects, own, area, whole, room, item.seconds)], self._crop(layer, pose)
                # What is around the picture changes as well.
                if self._leads(item, own, area, leaders) or not item.deep and any(pads) and max(crop) <= 0 and fills(item.pose, own, area):
                    pose, own = self._everywhere(whole), whole
                elif item.deep:
                    move = np.array([[1, 0, shift[0]], [0, 1, shift[1]], [0, 0, 1.0]])
                    back = np.linalg.inv(move @ self._flat_place(item))
                self._set_kind(None, 4)
                if self._limit:
                    self._limit.use(5)
                    self._layer["limited"].value = True
            elif effects or layer.solid or self._blurs(item, own, size, area):
                textures, own = self._with_effects(item, effects, own, size, area, room, need)
                pose, crop = Pose(pose.frame, pose.frame), (-1000.0,) * 4
                if self._blurs(item, own, size, area):
                    textures, pose, own = self._smeared(item, textures[0], own, whole, shift), self._everywhere(whole), whole
                self._set_kind(None)
            else:
                textures = self._textures(item, np.hypot(*pose.picture[:2, :2]), own, size[0] / area[0])
                crop = self._crop(layer, pose)
                if need.any():
                    own = self._extended(item, own)
                self._set_kind(picture)
                self._set_mask(item, layer)
            target = self._targets[1 - self._result]
            self._draw(target, textures, pose, own, whole, crop, layer.opacity / 100, BLEND_KEYS.index(layer.blend), back=back)
            self._result = 1 - self._result
        if glass:
            self._effects.keep_only()
            self._copy()
        else:
            self._effects.tidy()
            if self._stage:
                self._stage.tidy()
        return made

    # --- 3D space ---

    @staticmethod
    def _together(ready: list, count: int) -> int:
        """Layers in space hide and light each other, so they are drawn all or not at all."""
        found = [i for i, (item, *_) in enumerate(ready) if item.deep and tied(item.layer)]
        return found[0] if found and found[0] < count <= found[-1] else count

    @staticmethod
    def _flat_place(item: Item) -> np.ndarray:
        """From a flat layer in space to the project's picture, where what is further away is smaller."""
        view = item.deep.view
        return flat_through(view.matrix, view.zoom, view.area, item.deep.place)

    @staticmethod
    def _own_pose(item: Item, own, area) -> Pose:
        """For the layer by itself: as large as it is seen, and straight."""
        most = 4.0 * max(area) / max(min(own), 1)
        scale = max(seen_scale(item.deep.view, item.deep.place, own, most), 1e-4)
        frame = np.array([[scale, 0, area[0] / 2], [0, scale, area[1] / 2], [0, 0, 1.0]])
        return Pose(frame, frame if item.deep.steady is None else frame @ item.deep.steady)

    def _set_stage(self, ready: list, size, area, shift, whole) -> None:
        """All layers in space by themselves, and the light that falls on them."""
        if not self._stage:
            root = self
            while root._outer:
                root = root._outer
            root._stage = self._stage = root._stage or Stage(self.context, _VERTEX)
        stage, items = self._stage, [one for one in ready if one[0].deep and tied(one[0].layer)]
        stage.begin(items[0][0].deep.view, self._targets[0].size, whole, shift)
        for item, effects, own, room, need in items:
            if item.model:
                stage.add_model(item.layer, item.deep, item.model)
            elif item.layer.kind != "light":
                textures, buf = self._with_effects(item, effects, own, size, area, room, need)
                stage.add_sheet(item.layer, item.deep, textures[0], buf)
        stage.set_rays(item.layer.id for item, *_ in items if item.layer.kind == "light" and item.layer.rays > 0)
        stage.light_up()

    def _draw_space(self, run: list, whole) -> None:
        """Neighbors in space, from the furthest to the closest, and then the lights among them that can be seen."""
        stage, parts = self._stage, {item.layer.id: (item, effects) for item, effects, *_ in run}
        stage.start()
        for number in stage.order([number for number, (item, _) in parts.items() if item.layer.kind != "light"]):
            item, effects = parts[number]
            layer, (texture, depths) = item.layer, stage.draw(number)
            if item.model and effects:
                dots = self._targets[0].size
                sheet = Sheet(whole, whole, dots, dots[0] / whole[0], item.seconds - layer.time_of(0.0), False,
                              item.seconds - layer.start, layer.end - item.seconds)
                texture = self._effects.apply(texture, sheet, effects)
            self._put(stage.finish(number, texture, depths), whole, layer.opacity / 100, BLEND_KEYS.index(layer.blend))
        for item, _ in parts.values():
            if item.layer.kind == "light":
                for texture in stage.glow(item.layer, item.deep):
                    self._put(texture, whole, 1.0, BLEND_KEYS.index("screen"))

    def _put(self, texture, whole, opacity: float, blend: int) -> None:
        """A picture as large as everything that is drawn, on top."""
        self._set_kind(None)
        target = self._targets[1 - self._result]
        self._draw(target, [texture], self._everywhere(whole), whole, whole, (-1000.0,) * 4, opacity, blend)
        self._result = 1 - self._result

    # --- what stays the same from one time to the next ---

    def _plan_steps(self, name: tuple, ready: list, below: Below | None) -> tuple[int, int]:
        """The first layer to draw, as those under it are kept, and the one under which to keep the picture now."""
        before, self._last = self._last, (name, ready)
        if below:
            self._last, self._below_count = (None, []), 0
            return below.count, -1
        same = 0
        if before[0] == name:
            for old, new in zip(before[1], ready):
                if not (same_item(old[0], new[0]) and np.array_equal(old[3], new[3]) and np.array_equal(old[4], new[4])):
                    break
                same += 1
            same = self._together(ready, same)
        if self._below_count > same:
            self._below_count = 0
        return self._below_count, same if self._below_count < same < len(ready) else -1

    def _keep_below(self, count: int) -> None:
        target = self._targets[self._result]
        if not self._kept_below:
            self._kept_below = self.context.framebuffer([self.context.texture(target.size, 4, dtype="f2")])
        self.context.copy_framebuffer(self._kept_below, target)
        self._below_count = count

    def _forget_below(self) -> None:
        if self._kept_below:
            self._drop([self._kept_below])
        self._kept_below, self._below_count, self._last = None, 0, (None, [])

    @staticmethod
    def _everywhere(area) -> Pose:
        middle = np.array([[1, 0, area[0] / 2], [0, 1, area[1] / 2], [0, 0, 1.0]])
        return Pose(middle, middle)

    def _extended(self, item: Item, own) -> tuple[float, float]:
        """The size of a comp with what was drawn around it."""
        more = self._comps[item.layer.id]._more
        return own[0] * more[0], own[1] * more[1]

    @staticmethod
    def _leads(item: Item, own, area, leaders) -> bool:
        """An adjustment layer that moves others along: its effects stay everywhere, also where
        it moves away. Not if it was made smaller than the picture, as then its borders are wanted."""
        layer, scale = item.layer, np.hypot(*item.pose.frame[:2, :2])
        if item.deep:  # where it is in space doesn't matter
            scale = abs(layer.scale_x) / 100, abs(layer.scale_y) / 100
        return (layer.id in leaders and max(layer.crop_left, layer.crop_top, layer.crop_right, layer.crop_bottom) <= 0
                and all(own[i] * scale[i] >= area[i] - 1 for i in (0, 1)))

    @staticmethod
    def _blurs(item: Item, own, size, area) -> bool:
        return bool(item.trail) and not item.view and visible(item.trail, own, size[0] / area[0])

    def _smeared(self, item: Item, texture, own, whole, shift) -> list[moderngl.Texture]:
        """The layer with motion blur, in the whole picture."""
        target = self._effects.target(self._targets[0].size)
        move = np.array([[1, 0, shift[0]], [0, 1, shift[1]], [0, 0, 1.0]])
        self._smear.draw(target, texture, [move @ pose for pose in item.trail], own, whole, item.samples)
        return [target.color_attachments[0]]

    @staticmethod
    def _full(item: Item) -> bool:
        """A comp without anything transparent."""
        for one in item.inside or ():
            layer = one.layer.at(one.seconds)
            if any(effect.on and effect.kind in ("key", "mask") for effect in layer.effects):
                continue
            if one.mask is None and (one.picture or one.inside or layer.solid) and one.pose and layer.width and footage(
                    layer, Compositor._where(one), (layer.width, layer.height), values_at(layer, one.seconds) if layer.effects else [],
                    item.area, 0.0, Compositor._full(one)) is not None:
                return True
        return False

    @staticmethod
    def _where(item: Item) -> Pose:
        """Where it is in the picture, also in space."""
        if not item.deep:
            return item.pose
        frame = Compositor._flat_place(item)
        frame = frame / max(frame[2, 2], NEAR)
        if abs(np.linalg.det(frame)) < 1e-9:  # only its edge is seen
            tiny = np.diag([1e-6, 1e-6, 1.0])
            return Pose(tiny, tiny)
        return Pose(frame, frame if item.deep.steady is None else frame @ item.deep.steady)

    @staticmethod
    def _spill(item: Item, reach: float) -> np.ndarray:
        """How far a comp goes on around itself without gaps: left, top, right and bottom."""
        found = []
        for one in item.inside:
            layer = one.layer.at(one.seconds)
            if one.mask is not None or not (one.picture or one.inside or layer.solid) or not one.pose or not layer.width or \
                    any(effect.on and effect.kind in ("key", "mask") for effect in layer.effects):
                continue
            own, full, more = (layer.width, layer.height), Compositor._full(one), np.zeros(4)
            if full and goes_on(dataclasses.replace(one, layer=layer), one.pose, own, item.area):
                more = Compositor._spill(one, reach / min(np.hypot(*one.pose.frame[:2, :2])))
            far = footage(layer, Compositor._where(one), own, values_at(layer, one.seconds) if layer.effects else [], item.area, reach, full, more)
            if far is not None:
                found.append(far)
        return largest(found, item.area)

    @staticmethod
    def _prepared(size, area, items: list[Item], extra=(0, 0)) -> tuple[list, tuple[int, int]]:
        """What is to be drawn: the item at its moment, its effects, its size, how far
        footage goes on (around the picture for adjustment layers, around itself for a
        comp), and how much more of a comp is needed. Also how many pixels to draw
        around the picture for that."""
        outside = np.array([extra[i] * area[i] / size[i] for i in (0, 1)])
        ready, sides = [], []
        for item in items:
            layer, picture = item.layer.at(item.seconds), item.picture
            below = layer.kind == "adjust"
            if not picture and not below and item.inside is None and not layer.solid and not item.model and layer.kind != "light":
                continue
            if layer.kind == "light":
                if item.deep and item.deep.light and glows(item.layer, item.seconds):
                    ready.append((dataclasses.replace(item, layer=layer), [], (1, 1), np.zeros(4), np.zeros(2)))
                continue
            own = layer.width or picture.width, layer.height or picture.height
            pose = item.pose or pose_of(Project(*area), layer.change(follow=None), 0.0)
            if layer.opacity <= 0:
                continue
            if item.deep:
                if item.model is None and not facing(item.deep) or min(abs(layer.scale_x), abs(layer.scale_y)) < 1e-3:
                    continue
                pose = pose if below or item.model else Compositor._own_pose(item, own, area)
            elif min(np.hypot(*matrix[:2, :2]).min() for matrix in (pose.picture, pose.frame)) < 1e-5:
                continue
            effects = values_at(layer, item.seconds) if layer.effects and not item.view else []
            if below and not effects and layer.blend == "normal":
                continue
            ready.append((dataclasses.replace(item, layer=layer, pose=pose), effects, own, np.zeros(4), np.zeros(2)))
        # From the top down: what is above decides how much is needed around the picture.
        outer, reaches = float(outside.max()), {}
        for i in range(len(ready) - 1, -1, -1):
            item, effects, own, room, need = ready[i]
            if item.layer.kind == "adjust":
                reach = reach_of(effects, area)
                if reach > 0:
                    outer = reaches[i] = min(outer + reach, max(0.6 * max(area), reach))
            elif goes_on(item, item.pose, own, area):
                need = wanted(item, item.pose, effects, own, area, outer)
                if need.any():
                    part = np.array(item.area) / own  # its own pixels, if it was made in another size
                    room = np.tile(need, 2)
                    if Compositor._full(item):
                        room = np.minimum(Compositor._spill(item, float((need * part).max())) / np.tile(part, 2), room)
                    ready[i] = item, effects, own, room, need
        for i, reach in sorted(reaches.items()):
            item, effects, own, _, need = ready[i]
            room = largest([far for one, done, its, around, _ in ready[:i] if one.mask is None and one.layer.kind != "adjust"
                            and (far := footage(one.layer, Compositor._where(one), its, done, area, reach, Compositor._full(one), around)) is not None], area)
            sides.append(np.full(4, reach) if any(kind == "tile" for kind, _ in effects) else room)
            ready[i] = item, effects, own, room, need
        pads = padding(sides, size, area)
        return ready, (max(pads[0], extra[0]), max(pads[1], extra[1]))

    @staticmethod
    def _crop(layer: Layer, pose: Pose) -> tuple:
        # A stabilized picture may move out of its frame, unless it fills it.
        edge = 0.0 if pose.picture is not pose.frame and layer.steady.fill else -1000.0
        return tuple(value / 100 if value > 0 else edge for value in (
            layer.crop_left, layer.crop_top, layer.crop_right, layer.crop_bottom))

    def _textures(self, item: Item, scale, own, ratio: float) -> list[moderngl.Texture]:
        picture = item.picture
        if item.inside is not None:
            return [self._comps[item.layer.id]._output.color_attachments[0]]
        shown = min(scale[0] * own[0] / picture.width, scale[1] * own[1] / picture.height) * ratio \
            if picture.turn % 2 == 0 else 1.0
        return self._upload(item.layer.id, picture, shown < 0.7).textures

    def _set_kind(self, picture: Picture | None, other: int = 3) -> None:
        """What the textures are. Without a picture: a layer that went through its effects."""
        program = self._layer
        program["kind"].value = _KINDS[picture.kind] if picture else other
        program["turn"].value = picture.turn if picture else 0
        program["cut"].value = 0
        program["limited"].value = False
        if not picture:
            return
        program["full"].value = picture.full
        program["luma"].value = _LUMA[picture.matrix]
        if picture.kind != "rgba":
            color_row = picture.planes[1][1] // (2 if picture.kind == "nv12" else 1)
            program["used"].value = (picture.width / picture.planes[0][1], picture.width / 2 / color_row, 1.0)

    def _set_mask(self, item: Item, layer: Layer) -> None:
        """For the next picture that is drawn. `layer` is as it is at that moment."""
        mask = item.mask
        if mask is None:
            return
        known = self._masks.get(layer.id)
        if not known or known[0] is not mask:
            texture = known[1] if known else None
            size = mask.shape[1], mask.shape[0]
            if texture is None or texture.size != size:
                if texture:
                    texture.release()
                texture = self.context.texture(size, 1, alignment=1)
                texture.repeat_x = texture.repeat_y = False
            texture.write(np.ascontiguousarray(mask))
            texture.build_mipmaps()
            texture.filter = (moderngl.LINEAR_MIPMAP_LINEAR, moderngl.LINEAR)
            known = self._masks[layer.id] = mask, texture
        known[1].use(4)
        program = self._layer
        program["cut"].value = 2 if layer.roto and layer.roto.background else 1
        program["view"].value = item.view
        program["clean"].value = layer.mask_clean / 100
        program["reach"].value = 3.0 + layer.mask_feather * mask.shape[1] / max(layer.width, 1)

    def _draw(self, target: moderngl.Framebuffer, textures, pose: Pose, own, area, crop, opacity: float = 1.0,
              blend: int = 0, alone: bool = False, back: np.ndarray | None = None) -> None:
        program = self._layer
        program["tilted"].value = back is not None
        if back is not None:
            program["back"].write(back.T.astype(np.float32).tobytes())
        for prefix, matrix in (("", pose.picture), ("frame_", pose.frame)):
            # Columns first, as OpenGL wants it
            program[prefix + "inverse"].value = tuple(np.linalg.inv(matrix[:2, :2]).T.ravel())
            program[prefix + "middle"].value = tuple(matrix[:2, 2])
            program[prefix + "scale"].value = tuple(np.hypot(*matrix[:2, :2]))
        for name, value in (("area", area), ("dots", target.size), ("size", own), ("crop", crop),
                            ("opacity", opacity), ("blend", blend), ("alone", alone)):
            program[name].value = value
        target.use()
        self._targets[self._result].color_attachments[0].use(0)
        for number, texture in enumerate(textures, 1):
            texture.use(number)
        self._layer_mesh.render(moderngl.TRIANGLES, 3)

    def _changed_below(self, layer: Layer, pose: Pose, effects, own, area, whole, room, seconds: float) -> moderngl.Texture:
        """Everything so far with the effects of an adjustment layer. They work
        on the whole picture; the layer decides where the result is seen."""
        target = self._targets[self._result]
        for _, values in effects:
            if "x" in values and "y" in values:  # a center counts from the layer
                place = pose.frame @ ((values["x"] / 100 - 0.5) * own[0], (values["y"] / 100 - 0.5) * own[1], 1.0)
                values["x"], values["y"] = place[0] / area[0] * 100, place[1] / area[1] * 100
            if "path" in values or "mesh" in values:
                frame = pose.frame[:2, :2] @ np.diag(own)
                values["frame"] = (tuple(map(tuple, frame.tolist())), (float(pose.frame[0, 2] - area[0] / 2), float(pose.frame[1, 2] - area[1] / 2)),
                                   math.sqrt(abs(np.linalg.det(pose.frame[:2, :2]))))
                if values.get("frozen"):
                    values["frozen"]["frame"] = values["frame"]
        masks = [values for kind, values in effects if kind == "mask"]
        # Its edges are filled in a comp as well, or pre-composing would change the look.
        sheet = Sheet(area, whole, target.size, target.size[0] / whole[0], seconds - layer.time_of(0.0), True,
                      seconds - layer.start, layer.end - seconds, below=True, beyond=tuple(map(float, room)))
        result = self._effects.apply(target.color_attachments[0], sheet, [one for one in effects if one[0] != "mask"])
        self._limit = self._effects.joined_masks(sheet, masks)
        return result

    def _with_effects(self, item: Item, effects, own, size, area, room, need) -> tuple[list, tuple]:
        """The layer in its own frame, cropped and stabilized, with its effects.
        Also gives the new size in the layer's pixels: some effects spill over."""
        layer, picture, pose = item.layer, item.picture, item.pose
        back = np.linalg.inv(pose.frame)
        wide, high = np.hypot(*pose.frame[:2, :2])
        covers = not item.deep and fills(pose, own, area) and all(fills(Pose(one, one), own, area) for one in item.trail)
        more = bool(need.any())  # a comp that goes on around itself
        solid = (layer.kind == "video" or (covers or more) and (item.inside is None or self._full(item))) and item.mask is None \
            and (not layer.solid or layer.even_fill and layer.edge_soft <= 0)
        margin = 0.0
        if not covers:  # otherwise nobody would see it
            margin = min(spread(effects, own, solid),
                         0.75 * max(area) / min(wide, high))
        margin = max(margin, float(need.max()))
        if layer.solid:
            margin += margin_of(layer)
            if layer.solid.invert and not covers:  # it is everywhere but in its shape
                margin += self._all_around(item, own, size, area)
        tiles = [i for i, (kind, values) in enumerate(effects) if kind == "tile" and values["mix"] < 100]
        if tiles:  # as many as can be seen, also when a later effect pulls them in
            later = sum(max(0.0, grow(*one, own, False)) for one in effects[tiles[0] + 1:])
            corners = abs(back @ around(area))
            need = max(corners[0].max() - own[0] / 2, corners[1].max() - own[1] / 2, 0.0) + later
            margin = max(margin, min(need, max(grow("tile", effects[i][1], own, solid) for i in tiles), 2 * max(area) / min(wide, high)))
        # Twice the detail that is seen, or a layer that is made smaller would get soft.
        # In steps, so that the size is not always new.
        ratio = min(1.0, math.ceil(max(wide, high) * size[0] / area[0] * 2 * 32) / 32)
        if layer.solid or item.deep and item.deep.view.lit and layer.matter.lit:  # sharp at any size, like shadows
            ratio = max(ratio, min(math.ceil(max(wide, high) * size[0] / area[0] * 32 - 1e-6) / 32, 8.0 if layer.solid else 3.0))
        ratio = min(ratio, math.sqrt(_MOST_PIXELS / ((own[0] + 2 * margin) * (own[1] + 2 * margin))))
        margin = math.ceil(margin * ratio) / ratio
        buf = own[0] + 2 * margin, own[1] + 2 * margin
        pixels = tuple(max(1, round(side * ratio)) for side in buf)
        middle = np.array([[1, 0, buf[0] / 2], [0, 1, buf[1] / 2], [0, 0, 1.0]])
        inside = middle if pose.picture is pose.frame else middle @ back @ pose.picture
        target, crop = self._effects.target(pixels), self._crop(layer, pose)
        if layer.solid:
            self._solids.draw(target, layer, buf)
            if max(crop) > 0:  # counted from the sides of the shape, not of everything
                textures, target = [target.color_attachments[0]], self._effects.target(pixels)
                self._set_kind(None)
                self._draw(target, textures, Pose(middle, middle), buf, buf, tuple(
                    (cut * own[i % 2] + margin) / buf[i % 2] if cut > 0 else -1000.0 for i, cut in enumerate(crop)), alone=True)
        else:
            textures = self._textures(item, np.hypot(*inside[:2, :2]), own, ratio)
            self._set_kind(picture)
            self._set_mask(item, layer)
            self._draw(target, textures, Pose(middle, inside), self._extended(item, own) if more else own, buf, crop, alone=True)
        # Speed ramps and cuts don't change the rhythm of a shake.
        sheet = Sheet(own, buf, pixels, ratio, item.seconds - layer.time_of(0.0), solid, item.seconds - layer.start,
                      layer.end - item.seconds, layer.kind == "video" and item.mask is not None, below=more,
                      beyond=tuple(map(float, room)))
        result = self._effects.apply(target.color_attachments[0], sheet, effects)
        return [result], buf

    def _all_around(self, item: Item, own, size, area) -> float:
        """How much further than its shape a solid has to go to fill everything that is drawn."""
        sides = [(self._whole[i % 2] - size[i % 2]) / 2 * area[i % 2] / size[i % 2] for i in range(4)]
        corners, frames = around(area, sides), [item.pose.frame, *item.trail]
        most = 2.0 * max(area) / max(min(np.hypot(*item.pose.frame[:2, :2])), 1e-4)
        if item.deep:
            frames, most = [self._flat_place(item)], 4.0 * max(*own, *area)
            frames += [one[np.ix_([0, 1, 3], [0, 1, 3])] for one in item.deep.trail]
        result = 0.0
        for frame in frames:
            places = np.linalg.inv(frame) @ corners
            if (places[2] <= 1e-9).any():  # it goes on up to the horizon
                return most
            result = max(result, float((abs(places[:2] / places[2]).max(1) - np.array(own) / 2).max()))
        return min(max(result, 0.0) + 2.0, most)

    def keep(self, data, size: tuple[int, int]) -> None:
        """A finished picture, as read_into() gave it, to show next."""
        if not self._kept or self._kept.size != size:
            if self._kept:
                self._kept.release()
            self._kept = self.context.texture(size, 4)
            self._kept.repeat_x = self._kept.repeat_y = False
        self._kept.write(data)

    def show(self, target: moderngl.Framebuffer, viewport: tuple[int, int, int, int], kept: bool = False) -> None:
        """Draws the result into a part of the screen, or the picture that was kept."""
        target.use()
        self.context.disable(moderngl.BLEND | moderngl.DEPTH_TEST | moderngl.CULL_FACE)
        target.viewport = viewport
        self._show["flip"].value = True
        if kept:
            self._show["begin"].value, self._show["part"].value, self._show["glass"].value = (0.0, 0.0), (1.0, 1.0), False
            self._kept.use(0)
        else:
            self._targets[self._result].color_attachments[0].use(0)
        self._show_mesh.render(moderngl.TRIANGLES, 3)

    def read_into(self, buffer) -> None:
        """The result as RGBA bytes, top row first."""
        self._copy()
        self._output.read_into(buffer, components=4)

    def _copy(self) -> None:
        self._output.use()
        self._show["flip"].value = False
        self._targets[self._result].color_attachments[0].use(0)
        self._show_mesh.render(moderngl.TRIANGLES, 3)

    def release(self) -> None:
        for comp in self._comps.values():
            comp.release()
        self._comps = {}
        self._forget_below()
        if self._kept:
            self._kept.release()
            self._kept = None
        for own in self._pictures.values():
            own.release()
        for _, texture in self._masks.values():
            texture.release()
        self._masks = {}
        self._pictures = {}
        self._drop([*self._targets, *([self._output] if self._output else [])])
        self._targets, self._output, self._size, self._whole = [], None, (0, 0), (0, 0)
        if self._outer is None:
            self._effects.release()
            self._smear.release()
            self._solids.release()
            if self._stage:
                self._stage.release()
            for thing in (self._layer_mesh, self._show_mesh, self._layer, self._show):
                thing.release()
