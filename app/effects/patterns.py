"""Tiles, cells, lines, light around cut-outs and what happens at cuts: how
these effects are drawn. A part of EffectDrawer in draw.py."""
import math

from app.effects.model import wobble

_SHUTTER_S = 1 / 30


def color_of(text: str) -> tuple[float, float, float]:
    return tuple(int(text[i:i + 2], 16) / 255 for i in (1, 3, 5))


def way_of(degrees: float) -> tuple[float, float]:
    """Like on a clock: 0 is up, 90 is right."""
    return math.sin(math.radians(degrees)), -math.cos(math.radians(degrees))


# What Cells and Mosaic have in common: which pieces take part, and their colors.
_PIECES = """
uniform float share, bright, dark, swap, vary, hues, shimmer, relief, filled, push;
uniform vec2 light;
float lot(ivec2 piece, int number) { return chance(ivec3(piece, number)) * 0.5 + 0.5; }
vec4 average(vec2 p, vec2 reach) {
    vec4 sum = pick(p) * 2.0;
    for (int i = 0; i < 4; i++) sum += pick(p + (vec2(i & 1, i >> 1) - 0.5) * reach);
    return sum / 6.0;
}
bool takes_part(ivec2 piece, vec4 middle) {
    float l = luma(straight(middle).rgb);
    int turn = int(floor(time * swap + lot(piece, 61)));
    return lot(piece, 100 + turn) < share && l >= bright && l <= dark;
}
vec3 hue_turned(vec3 c, float angle) {
    vec3 k = vec3(0.57735);
    return c * cos(angle) + cross(k, c) * sin(angle) + k * dot(k, c) * (1.0 - cos(angle));
}
vec4 colored(vec4 c, ivec2 piece, float shade) {
    vec3 v = c.rgb;
    if (hues > 0.0) v = hue_turned(v, chance(ivec3(piece, 41)) * hues * PI);
    float more = 1.0 + chance(ivec3(piece, 42)) * vary;
    if (shimmer > 0.0)
        more += shimmer * 3.0 * max(0.0, noise(vec3(vec2(piece) * 0.73 + 0.31, time * max(swap, 0.5))));
    v *= max(0.0, more) * max(0.0, 1.0 + shade * relief);
    v += max(0.0, shade) * relief * 0.18 * c.a;
    return vec4(clamp(v, 0.0, c.a), c.a);
}
float dot_size() { return buf.x / target.x; }  // one pixel of the result
"""

BODIES = {
    # first: the picture, made smaller where pieces have one color; second: the picture
    "cells": _PIECES + """
uniform int style;
uniform bool honey, holes;
uniform float size, stretch, angle, loose, walk, width, soft, strength, rough, shine, reach, rings, fine;
uniform vec2 drift;
uniform vec3 line, one, two;
ivec2 cell;   // the nearest one
vec2 to;      // the way to its middle
float rim;    // how far its border is

vec2 spot(ivec2 c, int set) {
    vec2 r = vec2(chance(ivec3(c, set)), chance(ivec3(c, set + 1)));
    vec2 row = vec2(honey && (c.y & 1) == 1 ? 0.5 : 0.0, 0.0);
    return vec2(c) + 0.5 + row + 0.5 * loose * sin(r * PI + walk * (1.0 + 0.5 * r.yx));
}
void find(vec2 q, int set) {
    ivec2 base = ivec2(floor(q));
    float best = 1e9;
    for (int j = -2; j <= 2; j++) for (int i = -2; i <= 2; i++) {
        vec2 way = spot(base + ivec2(i, j), set) - q;
        float far = dot(way, way);
        if (far < best) { best = far; cell = base + ivec2(i, j); to = way; }
    }
    rim = 1e9;
    for (int j = -2; j <= 2; j++) for (int i = -2; i <= 2; i++) {
        if (i == 0 && j == 0) continue;
        vec2 way = spot(cell + ivec2(i, j), set) - q, apart = way - to;
        if (dot(apart, apart) > 1e-6) rim = min(rim, dot(0.5 * (to + way), normalize(apart)));
    }
}
float drawn(float away, float wide) {  // a line: how much of it is here
    float blur = max(soft * wide * 0.5, dot_size() * 0.6);
    return wide <= 0.0 ? 0.0
        : min(1.0, wide / dot_size()) * (1.0 - smoothstep(wide * 0.5 - blur, wide * 0.5 + blur, away));
}
void main() {
    vec2 p = here(), q = turned(-angle) * (p - drift) / size;
    q.x /= stretch;
    float thick = width * max(0.0, 1.0 + rough * 2.0 * noise(vec3(p / size * 2.3, 4.7))), small = 0.0;
    if (fine > 0.0) {
        find(q * 2.7 + 5.3, 7);
        small = drawn(rim * size / 2.7, thick * 0.5) * fine;
    }
    find(q, 1);
    vec2 middle = p + turned(angle) * (vec2(to.x * stretch, to.y) * size), far = p - middle;
    vec4 from = texture(second, place), around = average(middle, vec2(size * 0.5));
    bool part = takes_part(cell, around);
    vec2 moved = vec2(chance(ivec3(cell, 43)), chance(ivec3(cell, 44))) * push;
    vec4 c = from;
    if (style == 0) c = pick(p + moved);
    else if (style == 1) c = average(middle + moved, vec2(size * 0.5));
    else if (style == 2) {
        float r = clamp(length(to) / 0.62, 0.0, 1.0);
        c = pick(middle + moved + far * (0.35 + 0.65 * r * r));
    } else if (style == 3) {
        c = pre(mix(one, two, lot(cell, 45)) * mix(1.0, luma(straight(around).rgb) * 1.6, 0.6), from.a);
    }
    if (part) c = mix(from, colored(c, cell, dot(far / size, light) * 2.2), filled);
    else c = from;
    float away = rim * size, ink = max(drawn(away, thick), small);
    if (rings > 0.0) {
        float f = length(to) * rings;
        ink = max(ink, drawn(abs(fract(f) - 0.5) / rings * size, thick * 0.7));
    }
    if (part) {
        ink *= strength;
        if (holes) c *= 1.0 - ink;
        else c.rgb = mix(c.rgb, line * c.a, ink);
        float glow = shine * exp(-max(0.0, away - thick * 0.5) / max(reach, 0.1));
        c.rgb += line * glow * max(vec3(0.0), vec3(c.a) - c.rgb);
    }
    result = c * window();
}""",

    "mosaic": _PIECES + """
uniform int style, levels;
uniform bool holes;
uniform float size, aspect, angle, gap, rounded, by_light, duo, saturation, gap_part;
uniform vec2 drift;
uniform vec3 gap_color, one, two;
ivec2 tile;
vec2 middle, span;  // in the turned picture
float rim;

float box(vec2 l, vec2 side) {
    float r = rounded * min(side.x, side.y);
    vec2 d = abs(l) - side + r;
    return r - length(max(d, 0.0)) - min(max(d.x, d.y), 0.0);
}
void find(vec2 q) {
    span = vec2(size, size * aspect);
    if (style == 0 || style == 1 || style == 5) {
        float row = floor(q.y / span.y), by = style == 1 && mod(row, 2.0) > 0.5 ? span.x * 0.5 : 0.0;
        tile = ivec2(floor((q.x - by) / span.x), row);
        middle = (vec2(tile) + 0.5) * span + vec2(by, 0.0);
        rim = style == 5 ? (0.5 - length((q - middle) / span)) * min(span.x, span.y) : box(q - middle, span * 0.5);
    } else if (style == 2) {
        vec2 u = q / span, s = vec2(1.0, 1.7320508);
        vec2 a = mod(u, s) - s * 0.5, b = mod(u - s * 0.5, s) - s * 0.5, g = dot(a, a) < dot(b, b) ? a : b;
        tile = ivec2(round((u - g) * vec2(2.0, 2.0 / 1.7320508)));
        middle = (u - g) * span;
        g = abs(g);
        rim = (0.5 - max(g.x, dot(g, vec2(0.5, 0.8660254)))) * min(span.x, span.y);
    } else if (style == 3) {
        vec2 u = q / span / vec2(1.0, 0.8660254);
        float row = floor(u.y), down = u.y - row, by = mod(row, 2.0) > 0.5 ? 0.5 : 0.0, x = u.x + by, k = floor(x);
        bool up = abs(x - k - 0.5) * 2.0 < down;
        if (!up) k = x - k < 0.5 ? k : k + 1.0;
        float side = up ? down * 0.5 - abs(x - k - 0.5) : (1.0 - down) * 0.5 - abs(x - k);
        tile = ivec2(int(k) * 2 + (up ? 0 : 1), row);
        middle = vec2((up ? k + 0.5 : k) - by, (row + (up ? 2.0 : 1.0) / 3.0) * 0.8660254) * span;
        rim = min(side, up ? 1.0 - down : down) * 0.8660254 * min(span.x, span.y);
        span *= 0.6;
    } else if (style == 4) {
        vec2 u = q / span, e = vec2(u.x + u.y, u.x - u.y), m = floor(e) + 0.5;
        tile = ivec2(floor(e));
        middle = vec2(m.x + m.y, m.x - m.y) * 0.5 * span;
        rim = box(e - m, vec2(0.5)) * 0.7071 * min(span.x, span.y);
        span *= 0.6;
    } else {  // from large to small, by chance
        for (int i = 0; i < 4; i++) {
            tile = ivec2(floor(q / span));
            if (i == 3 || lot(tile, 20 + i) < (i == 0 ? 0.25 : 0.45)) {
                tile += ivec2(i * 4099, i * 8209);
                break;
            }
            span *= 0.5;
        }
        middle = (floor(q / span) + 0.5) * span;
        rim = box(q - middle, span * 0.5);
    }
}
void main() {
    vec2 p = here(), q = turned(-angle) * (p - drift);
    find(q);
    ivec2 own = tile;
    vec2 m = turned(angle) * middle + drift, wide = span;
    float away = rim;
    vec4 from = texture(second, place);
    vec2 moved = vec2(chance(ivec3(own, 43)), chance(ivec3(own, 44))) * push;
    vec4 c = average(m + moved, wide * 0.6);
    if (!takes_part(own, c)) { result = from * window(); return; }
    float l = clamp(luma(straight(c).rgb), 0.0, 1.0);
    vec4 v = straight(mix(pick(p + moved), c, filled));
    v.rgb = mix(vec3(luma(v.rgb)), v.rgb, saturation);
    v.rgb = mix(v.rgb, mix(one, two, clamp(luma(v.rgb), 0.0, 1.0)), duo);
    v.rgb = clamp(v.rgb, 0.0, 1.0);
    if (levels > 1) v.rgb = round(v.rgb * float(levels - 1)) / float(levels - 1);
    float shade = 0.0;
    if (relief > 0.0) {  // the sides of a tile that face the light
        float bevel = max(min(wide.x, wide.y) * 0.22, 1e-3), e = bevel * 0.1;
        find(q + vec2(e, 0.0));
        float right = rim;
        find(q + vec2(0.0, e));
        vec2 slope = turned(angle) * vec2(right - away, rim - away);
        if (length(slope) > 1e-6)
            shade = -dot(normalize(slope), light) * (1.0 - smoothstep(0.0, bevel, away - gap * 0.5));
    }
    c = colored(pre(v.rgb, v.a), own, shade);
    float inset = gap * 0.5 + abs(by_light) * (by_light > 0.0 ? 1.0 - l : l) * min(wide.x, wide.y) * 0.5, cover = 1.0;
    if (gap > 0.0 || by_light != 0.0 || rounded > 0.0 || style == 5)
        cover = clamp((away - inset) / dot_size() + 0.5, 0.0, 1.0);
    vec4 under = holes ? vec4(0.0) : mix(from, pre(gap_color, from.a), gap_part);
    result = mix(under, c, cover) * window();
}""",

    # first: the picture, second: its blurred shape
    "halo": """
uniform int where;  // 0 around it, 1 inside, 2 both
uniform bool stroke;
uniform float strength, falloff, sided;
uniform vec2 toward;
uniform vec3 one, two;
float shape(vec2 at) { return textureLod(second, at, 0.0).a; }
void main() {
    vec4 c = texture(first, place);
    vec2 e = 2.0 / vec2(textureSize(second, 0)), x = vec2(e.x, 0.0), y = vec2(0.0, e.y);
    float here_ = shape(place);
    vec2 slope = vec2(shape(place + x) - shape(place - x), shape(place + y) - shape(place - y));
    float side = length(slope) > 1e-6 ? dot(-normalize(slope), toward) * 0.5 + 0.5 : 0.5;
    vec3 color = mix(two, one, smoothstep(0.3, 0.7, side));
    float part = strength * mix(1.0, smoothstep(0.35, 0.85, side), sided);
    float outer = stroke ? smoothstep(0.1, 0.2, here_) : pow(clamp(here_ * 2.0, 0.0, 1.0), falloff);
    if (where > 0) {
        float inner = pow(clamp((1.0 - here_) * 2.0, 0.0, 1.0), falloff);
        c.rgb += color * clamp(inner * part, 0.0, 1.0) * max(vec3(0.0), vec3(c.a) - c.rgb);
    }
    if (where != 1) c += pre(color, clamp(outer * part, 0.0, 1.0)) * (1.0 - c.a);
    result = c * window();
}""",

    # second: the blurred picture
    "contours": """
uniform int style;
uniform float count, width, soft, light, waves, size, detail, phase, uneven;
uniform vec3 color, back;
float ground(vec2 p) {
    float l = luma(straight(textureLod(second, p / buf + 0.5, 0.0)).rgb);
    return l * light + clouds(vec3(p / size, phase), detail) * waves;
}
void main() {
    vec2 p = here();
    float e = max(1.5, 1.5 * buf.x / target.x), g = ground(p), one = buf.x / target.x;
    vec2 slope = vec2(ground(p + vec2(e, 0.0)) - ground(p - vec2(e, 0.0)),
                      ground(p + vec2(0.0, e)) - ground(p - vec2(0.0, e))) / (2.0 * e);
    float steep = max(length(slope) * count, 1e-5), away = abs(fract(g * count) - 0.5) / steep;  // in pixels
    float wide = width * max(0.1, 1.0 + uneven * 2.0 * noise(vec3(p / size * 1.7 + 9.0, phase)));
    float blur = max(soft * wide * 0.5, one * 0.6);
    float ink = min(1.0, wide / one) * (1.0 - smoothstep(wide * 0.5 - blur, wide * 0.5 + blur, away));
    ink = mix(ink, min(1.0, wide * steep), smoothstep(0.25, 0.6, steep * one));  // too dense to see single lines
    ink *= smoothstep(0.0, 0.0008, length(slope));  // even areas have none
    vec4 from = texture(first, place), plain = straight(from);
    if (style == 2) result = pre(color, ink * from.a) * window();
    else result = pre(mix(style == 0 ? back : plain.rgb, color, ink), from.a) * window();
}""",

    "lines": """
uniform int style;
uniform float spacing, thick, soft, strength, roll, comb, jitter, rate, band, band_size, band_at, level;
uniform vec2 across;
uniform vec3 color;
void main() {
    vec2 p = here(), along = vec2(-across.y, across.x);
    float q = dot(p, across) / spacing - roll, number = floor(q), f = abs(fract(q) - 0.5) * 2.0;  // 0: middle of a line
    float turn = mod(number, 2.0) < 0.5 ? -1.0 : 1.0;
    float slide = comb * turn * 0.5 + jitter * chance(ivec3(int(number), int(floor(time * rate)), 3));
    vec4 c = slide == 0.0 ? texture(first, place) : pick(p - along * slide);
    float one = 2.0 * buf.x / target.x / spacing, blur = max(soft * 0.5, one * 0.5);
    float ink = thick <= 0.0 ? 0.0 : clamp((thick - f) / (2.0 * blur) + 0.5, 0.0, 1.0);
    ink = clamp(mix(ink, thick, smoothstep(0.7, 1.4, one)) * strength * level, 0.0, 1.0);  // too fine to see: even
    if (style == 0) c.rgb *= 1.0 - ink;
    else if (style == 1) c *= 1.0 - ink;
    else if (style == 2) c.rgb = mix(c.rgb, color * c.a, ink);
    else c.rgb += color * ink * (c.a - c.rgb) * 0.8;
    if (band != 0.0) {
        float far = abs(fract(dot(p, across) / (2.0 * inner.y) - band_at) - 0.5) / band_size;
        c.rgb = min(c.rgb * (1.0 + band * exp(-far * far * 4.0)), vec3(c.a));
    }
    result = c * window();
}""",

    "split": """
uniform int style, colors;
uniform float amount, smear;
uniform vec2 way, center;
vec4 at(vec2 p, vec2 off) {
    if (smear <= 0.0) return pick(p - off);
    vec4 sum = vec4(0.0);
    for (int i = 0; i < 12; i++) sum += pick(p - off * mix(1.0, (float(i) + 0.5) / 6.0, smear));
    return sum / 12.0;
}
void main() {
    vec2 p = here(), d = p - center, off = way * amount;
    if (style == 1) off = d / length(inner) * amount;
    if (style == 2) off = vec2(-d.y, d.x) / length(inner) * amount;
    vec4 a = at(p, off), b = at(p, -off), m = texture(first, place);
    vec3 c = vec3(a.r, b.g, b.b);
    if (colors == 1) c = vec3(a.r, m.g, b.b);
    else if (colors == 2) c = vec3(b.r, a.g, b.b);
    else if (colors == 3) c = vec3(b.r, b.g, a.b);
    result = vec4(c, max(m.a, max(a.a, b.a))) * window();
}""",

    "detail": """
uniform float amount, threshold;
uniform bool middles;
void main() {  // second: blurred
    vec4 c = straight(texture(first, place));
    vec3 more = c.rgb - straight(textureLod(second, place, 0.0)).rgb;
    float size = max(abs(more.r), max(abs(more.g), abs(more.b)));
    if (threshold > 0.0) more *= smoothstep(threshold * 0.5, threshold * 1.5, size);
    if (middles) {
        float l = luma(c.rgb);
        more = vec3(luma(more)) * clamp(4.0 * l * (1.0 - l), 0.0, 1.0);
    }
    result = pre(clamp(c.rgb + more * amount, 0.0, 1.0), c.a);
}""",

    "grain": """
uniform float amount, size;
uniform int moment;
uniform bool colored;
void main() {
    vec4 c = straight(texture(first, place));
    vec2 q = here() / size, f = fract(q);
    ivec2 at = ivec2(floor(q));
    vec3 n = vec3(0.0);
    for (int k = 0; k < 3; k++) {
        int slot = moment * 3 + (colored ? k : 0);
        float a = chance(ivec3(at, slot)), b = chance(ivec3(at + ivec2(1, 0), slot));
        float d = chance(ivec3(at + ivec2(0, 1), slot)), e = chance(ivec3(at + 1, slot));
        n[k] = mix(mix(a, b, f.x), mix(d, e, f.x), f.y);
    }
    float l = luma(c.rgb);
    result = pre(clamp(c.rgb + n * amount * (0.35 + 2.6 * l * (1.0 - l)), 0.0, 1.0), c.a);
}""",

    "invert": """
uniform int what;
uniform float level;
void main() {
    vec4 c = straight(texture(first, place));
    vec3 v = clamp(c.rgb, 0.0, 1.0), n = 1.0 - v;
    if (what == 1) n = v + 1.0 - max(v.r, max(v.g, v.b)) - min(v.r, min(v.g, v.b));
    else if (what == 2) n = vec3(1.0 - luma(v));
    else if (what == 3) n = vec3(n.r, v.gb);
    else if (what == 4) n = vec3(v.r, n.g, v.b);
    else if (what == 5) n = vec3(v.rg, n.b);
    result = pre(mix(v, n, level), c.a);
}""",

    "flash": """
uniform float level;
uniform bool burn;
uniform vec3 color;
void main() {
    vec4 c = straight(texture(first, place));
    vec3 v = mix(c.rgb, color, min(level, 1.0));
    if (burn) v = encoded(linear(c.rgb) * exp2(level * 5.0) + linear(color) * level * level * 0.15);
    result = pre(clamp(v, 0.0, 1.0), c.a);
}""",

    "tint": """
uniform vec3 low, mid, high;
uniform bool use_mid;
uniform float contrast, balance;
void main() {
    vec4 c = straight(texture(first, place));
    float l = pow(clamp(luma(c.rgb), 0.0, 1.0), exp2(-balance * 2.0));
    l = clamp((l - 0.5) * (1.0 + contrast * 2.0) + 0.5, 0.0, 1.0);
    vec3 v = mix(low, high, l);
    if (use_mid) v = l < 0.5 ? mix(low, mid, l * 2.0) : mix(mid, high, l * 2.0 - 1.0);
    result = pre(v, c.a);
}""",
}


class Patterns:
    """Steps and values for the shaders above. `s` is the Sheet."""

    # --- pieces ---

    def _pieces(self, s, first, side: float):
        """The picture small enough that few samples give the color of a piece."""
        if s.solid and s.buf != s.own and not s.spilled:
            first = self._step("fill", s, first, edges=1)  # no dark seam at the borders
        size = list(first.size)
        while side * size[0] / s.buf[0] > 6 and min(size) > 8:
            size = [(n + 1) // 2 for n in size]
            first = self._step("down", s, first, into=size)
        return first

    @staticmethod
    def _shared(s) -> dict:
        v = s.v
        percent = ("share", "bright", "dark", "vary", "hues", "shimmer", "relief", "filled")
        return {**{key: v[key] / 100 for key in percent}, "swap": v["swap"], "push": v["push"],
                "light": way_of(v["light"]), "one": color_of(v["one"]), "two": color_of(v["two"]),
                "angle": math.radians(v["angle"]), "size": v["size"], "holes": v["holes"],
                "drift": tuple(v["place_" + axis] + s.run("drift_" + axis) for axis in "xy")}

    def _cells(self, s, first):
        v = s.v
        small = self._pieces(s, first, v["size"]) if v["style"] == "flat" else first
        percent = ("stretch", "loose", "soft", "strength", "rough", "shine", "fine")
        return self._step(
            "cells", s, small, first, edges=s.edges, honey=v["grid"] == "honey",
            style=("glass", "flat", "drops", "colors", "lines").index(v["style"]),
            walk=s.run("walk") + math.radians(v["evolution"]), width=v["width"], line=color_of(v["line"]),
            reach=v["reach"], rings=v["rings"], **{key: v[key] / 100 for key in percent}, **self._shared(s))

    def _mosaic(self, s, first):
        v = s.v
        side = v["size"] * min(1.0, v["aspect"] / 100) * (0.125 if v["style"] == "mixed" else 1.0)
        small = self._pieces(s, first, side) if v["filled"] >= 100 else first
        percent = ("aspect", "rounded", "by_light", "duo", "gap_part")
        return self._step(
            "mosaic", s, small, first, edges=int(s.solid), gap=v["gap"], gap_color=color_of(v["gap_color"]),
            style=("blocks", "bricks", "hex", "triangles", "diamonds", "dots", "mixed").index(v["style"]),
            levels=round(v["levels"]), saturation=1 + v["saturation"] / 100,
            **{key: v[key] / 100 for key in percent}, **self._shared(s))

    # --- light around cut-outs ---

    def _halo(self, s, first):
        v, edges = s.v, int(s.framed)  # a cut-out goes on below the picture, so no light there
        level = max(0.0, 1 + wobble(int(v["seed"]) * 16, s.run()) * v["pulse"] / 100 * 1.2)
        colors = {"one": color_of(v["one"]), "two": color_of(v["two"]), "toward": way_of(v["angle"]),
                  "sided": v["sided"] / 100, "edges": edges}
        result = first
        if v["line"] > 0:
            shape = self._blurred(s, first, v["line"] * 2, v["line"] * 2, edges)
            result = self._step("halo", s, first, shape, stroke=True, where=0, falloff=1.0,
                                strength=v["line_part"] / 100 * min(1.0, level), **colors)
        shape = self._blurred(s, first, v["radius"], v["radius"], edges)
        return self._step("halo", s, result, shape, stroke=False, where=("out", "in", "both").index(v["where"]),
                          strength=v["strength"] / 100 * level, falloff=2 ** ((v["falloff"] - 50) / 25), **colors)

    # --- lines and colors ---

    def _lines(self, s, first):
        v = s.v
        level = max(0.0, 1 + wobble(int(v["seed"]) * 16, s.time * 11) * v["flicker"] / 100)
        percent = ("thick", "soft", "strength", "band", "band_size")
        return self._step(
            "lines", s, first, edges=s.edges, style=("dark", "holes", "color", "light").index(v["style"]),
            spacing=v["spacing"], level=level, across=way_of(v["angle"]), color=color_of(v["color"]),
            roll=(s.run() + v["offset"]) / v["spacing"], comb=v["comb"], jitter=v["jitter"],
            rate=v["rate"], band_at=s.run("band_speed"), **{key: v[key] / 100 for key in percent})

    def _contours(self, s, first):
        v, edges = s.v, int(s.solid)
        smooth = self._blurred(s, first, v["smooth"] * 2, v["smooth"] * 2, edges)
        percent = ("light", "waves", "soft", "uneven")
        return self._step("contours", s, first, smooth, edges=edges, count=v["count"], width=v["width"],
                          style=("plain", "over", "holes").index(v["style"]), size=v["size"], detail=v["detail"],
                          phase=s.run() + v["evolution"] / 360, color=color_of(v["color"]),
                          back=color_of(v["back"]), **{key: v[key] / 100 for key in percent})

    def _split(self, s, first):
        v = s.v
        amount = v["amount"] * (1 + wobble(int(v["seed"]) * 16, s.run()) * v["shake"] / 100)
        return self._step("split", s, first, edges=s.edges, amount=amount, smear=v["smear"] / 100, center=s.center,
                          way=way_of(v["angle"]), style=("way", "out", "turn").index(v["style"]),
                          colors=("red", "three", "green", "blue").index(v["colors"]))

    def _detail(self, s, first):
        v, edges = s.v, int(s.solid)
        for amount, radius, middles in ((v["clarity"], v["clarity_radius"], True), (v["amount"], v["radius"], False)):
            if amount > 0:
                soft = self._blurred(s, first, radius * 2, radius * 2, edges)
                first = self._step("detail", s, first, soft, amount=amount / 100, middles=middles,
                                   threshold=0.0 if middles else v["threshold"] / 100)
        if v["grain"] > 0:
            first = self._step("grain", s, first, amount=v["grain"] / 100, size=v["grain_size"],
                               colored=v["grain_color"], moment=math.floor(s.run("grain_speed")) % 100000)
        return first

    def _invert(self, s, first):
        what = ("all", "light", "gray", "red", "green", "blue").index(s.v["what"])
        return self._step("invert", s, first, what=what, level=1.0)

    def _tint(self, s, first):
        v = s.v
        return self._step("tint", s, first, use_mid=v["use_mid"], contrast=v["contrast"] / 100,
                          balance=v["balance"] / 100, **{key: color_of(v[key]) for key in ("low", "mid", "high")})

    # --- at cuts ---

    def _flash(self, s, first):
        v, length = s.v, s.v["length"] / 1000
        since = [s.into] if v["at_start"] else []
        if v["at_end"]:
            since.append(s.left)
        if v["every"] > 0 and s.into >= 0:
            since.append((s.into + 1e-4) % v["every"])
        rest = max((1 - max(0.0, far) / length for far in since), default=0.0)
        level = rest ** (v["fade"] / 50) * v["amount"] / 100 if rest > 1e-6 else 0.0
        if level <= 0:
            return first
        if v["what"] == "invert":
            return self._step("invert", s, first, what=0, level=min(1.0, level))
        return self._step("flash", s, first, level=level, burn=v["what"] == "burn", color=color_of(v["color"]))

    def _whip(self, s, first):
        """Arrives from one side when a clip begins, and leaves to the other when it ends."""
        v = s.v
        way, begin, finish = way_of(v["angle"]), v["length"] / 1000, v["end_length"] / 1000

        def move(into: float, left: float):
            along = aside = turn = 0.0
            zoom = 1.0
            if v["at_start"] and into < begin:
                part = max(0.0, into) / begin
                rest = 1 - part
                if v["style"] == "turns":  # sideways, then tilted, then up and down
                    along = -v["distance"] * max(0.0, 1 - part * 2.6) ** 1.5
                    tilt = (part - 0.2) / 0.45
                    turn = v["turn"] * math.sin(math.pi * tilt) if 0 < tilt < 1 else 0.0
                    if part > 0.4:
                        aside = v["distance"] * 0.15 * math.sin((part - 0.4) * 4 * math.pi) * rest
                else:
                    along, turn = -v["distance"] * rest ** 3, -v["turn"] * rest ** 3
                swing = v["bounce"] / 100 * math.sin(part * 2 * math.pi) * rest * 0.3
                along += v["distance"] * swing
                turn += v["turn"] * swing
                zoom = 1 + v["zoom"] / 100 * rest ** 3
            if v["at_end"] and left < finish:
                part = min(1.0, 1 - left / finish) ** 2.5
                along += v["distance"] * part
                turn += v["turn"] * part if v["style"] == "once" else 0.0
                zoom *= 1 + v["zoom"] / 100 * part
            return (way[0] * along - way[1] * aside, way[1] * along + way[0] * aside, math.radians(turn),
                    max(0.05, zoom))

        span = v["blur"] / 100 * _SHUTTER_S
        moves = [move(s.into + span * i / 31, s.left - span * i / 31) for i in range(32)]
        if all(abs(one[3] - 1) + sum(map(abs, one[:3])) < 1e-6 for one in moves):
            return first
        light = max(0.0, 1 - s.into / begin) ** 2 if v["at_start"] else 0.0
        result = self._move(s, first, moves, gain=1 + light * v["flash"] / 100 * 3)
        step = [(moves[-1][i] - moves[0][i]) / 31 * 1.5 for i in (0, 1)]
        if max(map(abs, step)) * s.ratio > 1:  # closes the gaps between the 32 positions
            result = self._step("streak", s, result, way=tuple(step), edges=s.edges)
        return result


def grow(kind: str, v: dict, own: tuple[float, float], solid: bool) -> float | None:
    """How far these reach beyond the layer. None: not one of them."""
    large = max(own)
    if kind == "cells":
        return v["push"] + v["size"] if v["style"] in ("glass", "flat", "drops") else 0.0
    if kind == "mosaic":
        return 0.0 if solid else v["size"] * max(1.0, v["aspect"] / 100) + v["push"]
    if kind == "halo":
        return 0.0 if v["where"] == "in" and not v["line"] else max(v["radius"] * 1.6, v["line"] * 3)
    if kind == "lines":
        return abs(v["comb"]) / 2 + v["jitter"]
    if kind == "split":
        return abs(v["amount"]) * (1 + v["shake"] / 100) * 2
    if kind == "whip":
        return v["distance"] + large * (math.radians(min(abs(v["turn"]), 90)) + max(0.0, v["zoom"]) / 200)
    return None
