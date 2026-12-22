"""Edge Lighting and Drop Shadow: effects that follow the outline of a cut-out.

A field says for each pixel where the nearest place of the outline is ("jump
flooding": each pass asks neighbors that are half as far away as in the pass
before). With true distances, widths and feathers are exact at any size."""
from app.effects.model import wobble
from app.effects.patterns import color_of, way_of

TEXTURES = ("none", "fire", "water", "energy", "smoke")
_FIELD = """
// field: to the nearest place of the outline in pixels (xy), was one found (z), inside (w)
float away(vec4 f) { return (f.w > 0.5 ? -1.0 : 1.0) * (f.z > 0.5 ? length(f.xy) : 1e4); }
"""
# A distance of its own for each side of the line, so that it can be wavy
_WAVES = _FIELD + """
uniform int wave_kind, free;  // free: 0 the whole line moves, 1 only its outer side, 2 only its inner side
uniform float wave, wave_size, wave_phase, wave_detail, ratio, begin, end_, feather_in, feather_out, curve;

float waves(vec2 p) {  // -1 to 1
    if (wave_kind == 2) {
        p /= wave_size;
        return (sin(2.0 * PI * (p.x + wave_phase)) + sin(2.0 * PI * (p.y + wave_phase))) * 0.5;
    }
    float sum = 0.0, most = 0.0, part = 1.0;
    for (int i = 0; i < 5; i++) {
        float share = part * clamp(wave_detail - float(i), 0.0, 1.0);
        if (share <= 0.0) break;
        float n = noise(vec3(p / wave_size * exp2(float(i)) + float(i) * 17.3, wave_phase * (1.0 + 0.4 * float(i))));
        sum += share * (wave_kind == 1 ? 1.0 - 4.0 * abs(n) : n * 1.6);
        most += share;
        part *= 0.5;
    }
    return clamp(sum / max(most, 1e-4), -1.0, 1.0);
}
float fade(float past, float feather) {  // 1 before the end of the line, 0 after its feather
    float steep = min(2.5 * wave / wave_size, 4.0);
    float half_ = 0.5 / ratio * sqrt(1.0 + steep * steep), t = clamp((past + half_) / (feather + 2.0 * half_), 0.0, 1.0);
    float soft = clamp(feather * ratio / 4.0, 0.0, 1.0);
    return pow(mix(1.0 - t, 1.0 - smoothstep(0.0, 1.0, t), soft), mix(1.0, curve, soft));
}
vec2 sides(float d) {  // how far it is past the outer end, and before the beginning
    float w = wave > 0.0 ? waves(here()) : 0.0, more = wave * (w * 0.5 + 0.5);
    return vec2(d - end_ - (free == 0 ? wave * w : free == 1 ? more : 0.0),
                begin - d + (free == 0 ? wave * w : free == 2 ? -more : 0.0));
}
"""

BODIES = {
    # Where the outline passes between two pixels
    "outline_find": """
uniform float level;
float shape(vec2 p) { return pick(p).a - level; }
float cross_(float a, vec2 p, vec2 way) {  // pixels to the outline in a direction and against it
    float b = shape(p + way), c = shape(p - way), far = 9.0;
    if ((a > 0.0) != (b > 0.0)) far = a / (a - b);
    if ((a > 0.0) != (c > 0.0) && a / (a - c) < abs(far)) far = -a / (a - c);
    return far;
}
void main() {
    vec2 p = here(), pixel = buf / target;
    float a = shape(p), x = cross_(a, p, vec2(pixel.x, 0.0)), y = cross_(a, p, vec2(0.0, pixel.y));
    vec2 to = vec2(0.0);
    bool across = abs(x) < 2.0, down = abs(y) < 2.0;
    if (across && down) to = vec2(x * y * y, y * x * x) / max(x * x + y * y, 1e-8);  // straight to a slanted line
    else if (across) to.x = x;
    else if (down) to.y = y;
    result = vec4(to, across || down ? 1.0 : 0.0, a > 0.0 ? 1.0 : 0.0);
}""",

    "outline_spread": """
uniform int far;
void main() {
    ivec2 at = ivec2(gl_FragCoord.xy), size = textureSize(first, 0);
    vec4 best = texelFetch(first, at, 0);
    float least = best.z > 0.5 ? dot(best.xy, best.xy) : 1e9;
    for (int i = 0; i < 9; i++) {
        ivec2 step_ = ivec2(i % 3 - 1, i / 3 - 1) * far, other = at + step_;
        if (i == 4 || any(lessThan(other, ivec2(0))) || any(greaterThanEqual(other, size))) continue;
        vec4 one = texelFetch(first, other, 0);
        vec2 to = one.xy + vec2(step_);
        if (one.z > 0.5 && dot(to, to) < least) { least = dot(to, to); best.xyz = vec3(to, 1.0); }
    }
    result = best;
}""",

    # What the glow comes from: all up to the outer side, and all from the inner side on
    "edge_fill": _WAVES + """
void main() {
    vec2 past = sides(away(texelFetch(first, ivec2(gl_FragCoord.xy), 0)) / ratio);
    result = vec4(fade(past.x, feather_out), fade(past.y, feather_in), 0.0, 1.0);
}""",

    # Fire, water and the like that come from the line. first: the field. Gives light with its opacity.
    "edge_texture": _FIELD + """
uniform int kind, detail;  // 1 fire, 2 water, 3 energy, 4 smoke
uniform float ratio, begin, end_, size, reach, phase, amount, contrast;
uniform vec2 flow;
uniform vec3 hot, warm, cool;

float clouds_(vec3 p, int most) {  // -1 to 1, each octave turned, so that no grid shows
    float sum = 0.0, part = 0.5;
    for (int i = 0; i < most; i++) {
        sum += part * noise(p);
        p = vec3(mat2(1.6, 1.2, -1.2, 1.6) * p.xy + 7.1, p.z * 1.4 + 3.7);
        part *= 0.5;
    }
    return clamp(sum * 1.7, -1.0, 1.0);
}
float ridges(vec3 p, int most) {  // 0 to 1, thin bright threads
    float sum = 0.0, part = 0.55, keep = 1.0;
    for (int i = 0; i < most; i++) {
        float n = 1.0 - abs(noise(p)) * 1.8;
        n = max(n, 0.0); n *= n;
        sum += n * part * keep;
        keep = clamp(n * 1.6, 0.0, 1.0);
        p = vec3(mat2(1.6, 1.2, -1.2, 1.6) * p.xy + 3.3, p.z * 1.3 + 1.9);
        part *= 0.55;
    }
    return clamp(sum, 0.0, 1.0);
}
float far_(vec2 p) {  // from the line, in pixels of the layer
    ivec2 most = textureSize(first, 0) - 1;
    float d = away(texelFetch(first, clamp(ivec2((p / buf + 0.5) * target), ivec2(0), most), 0)) / ratio;
    return max(max(d - end_, begin - d), 0.0);
}
vec3 heat_(float h) { return h < 0.45 ? mix(cool, warm, h / 0.45) : mix(warm, hot, min((h - 0.45) / 0.4, 1.0)); }

void main() {
    vec2 p = here(), q = p / size, aside = vec2(-flow.y, flow.x);
    vec3 color = vec3(0.0);
    float a = 0.0;
    if (kind == 1 || kind == 4) {
        // Looks back along the flow: what burned there has risen to here, and swayed on its way.
        vec2 r = q - flow * phase * 1.6;
        vec2 sway = vec2(clouds_(vec3(r, phase * 0.5), 4), clouds_(vec3(r + 31.7, phase * 0.5), 4));
        float heat = 0.0;
        for (int i = 0; i <= 24; i++) {
            float s = float(i) / 24.0;
            vec2 from = p - flow * reach * s + (aside * sway.x * 1.1 + flow * sway.y * 0.7) * size * (0.2 + s);
            float one = exp(-far_(from) / (2.0 + size * 0.10 * (1.0 + s) + reach * 0.05)) * (1.0 - s);
            heat += one * one * one * one;  // a soft maximum, or the steps would be seen as stripes
        }
        heat = min(pow(heat, 0.25) / 1.12, 1.0);
        // Long thin tongues: the noise is stretched along the flow
        vec2 t = vec2(dot(r, aside), dot(r, flow) * 0.45) + sway * 0.45;
        if (kind == 1) {
            float fine = ridges(vec3(t * 1.5, phase * 0.8), detail), rough = clouds_(vec3(t * 1.1 + 9.0, phase * 0.7), detail) * 0.5 + 0.5;
            float eaten = mix(rough, 1.0 - fine, 0.45);
            float h = heat * 1.15 - eaten * (1.15 - 0.5 * heat) * contrast;
            h = clamp(h * 1.5, 0.0, 1.0);
            float deep = clouds_(vec3(t * 2.3 + sway, phase * 1.1 + 4.0), detail) * 0.5 + 0.5;
            color = heat_(clamp(h * (0.30 + 0.75 * fine + 0.55 * deep * deep) + pow(heat, 6.0) * 0.45, 0.0, 1.0)) * (0.7 + 0.45 * fine + 0.2 * deep);
            a = smoothstep(0.0, 0.35, h);
            // Sparks that fly ahead of the flames
            vec2 grid = (p / size - flow * phase * 2.6) * 3.2 + sway * 0.8;
            vec2 cell = floor(grid), in_ = fract(grid) - 0.5;
            float one = chance(ivec3(cell, 5)), spark = smoothstep(0.10, 0.0, length(in_ - vec2(chance(ivec3(cell, 6)), chance(ivec3(cell, 7))) * 0.3));
            spark *= step(0.72, one) * smoothstep(0.02, 0.3, heat) * step(h, 0.2);
            color += hot * spark;
            a = max(a, spark);
        } else {
            float puff = clouds_(vec3(t * 0.9 + sway * 0.5, phase * 0.5), detail) * 0.5 + 0.5;
            a = clamp(heat * 1.5, 0.0, 1.0) * smoothstep(0.75 * contrast - 0.45, 0.75 * contrast + 0.25, puff + heat * 0.35) * 0.9;
            color = mix(cool, hot, clamp(puff * 1.5 - 0.35, 0.0, 1.0));
            color = mix(color, warm, 0.35);
        }
    } else if (kind == 2) {
        vec2 r = q - flow * phase * 0.55;
        vec2 bend = vec2(clouds_(vec3(r * 0.9, phase * 0.5), 3), clouds_(vec3(r * 0.9 + 17.0, phase * 0.5), 3));
        vec2 w = r + bend * 0.55;
        float d = far_(p + bend * size * 0.55) + (clouds_(vec3(w * 1.3, phase * 0.6), detail) * 0.5 + 0.5) * reach * 0.75;
        float body = 1.0 - smoothstep(reach * 0.62, reach * 0.62 + max(1.5 / ratio, size * 0.05), d);
        float thick = clamp(1.0 - d / reach, 0.0, 1.0);
        float e = 0.06, high = clouds_(vec3(w * 1.6, phase * 0.7), detail);
        vec2 slope = vec2(clouds_(vec3(w * 1.6 + vec2(e, 0.0), phase * 0.7), detail),
                          clouds_(vec3(w * 1.6 + vec2(0.0, e), phase * 0.7), detail)) - high;
        vec3 normal = normalize(vec3(-slope / e * 0.55, 1.0));
        float shine = pow(max(dot(normal, normalize(vec3(-0.45, -0.6, 0.75))), 0.0), 26.0);
        float net = ridges(vec3(w * 1.25 + normal.xy * 0.25, phase * 0.6), min(detail, 4));
        float rim = smoothstep(0.45, 0.62, d / reach) * body;  // brighter where the water ends
        color = mix(cool, warm, clamp(0.35 + high * 0.5 + net * 0.75 * contrast, 0.0, 1.0));
        color = mix(color, hot, clamp(shine * 1.2 * contrast + smoothstep(0.55, 0.95, net) * 0.7 * contrast + rim * 0.55, 0.0, 1.0));
        a = body * mix(0.72, 0.95, clamp(thick + net * 0.4, 0.0, 1.0));
        vec2 grid = (q - flow * phase * 0.9) * 2.6 + bend, cell = floor(grid), in_ = fract(grid) - 0.5;  // drops
        float big = chance(ivec3(cell, 3)), drop = length(in_ - vec2(chance(ivec3(cell, 4)), chance(ivec3(cell, 8))) * 0.25);
        float wet = smoothstep(0.17, 0.12, drop / clamp(big, 0.3, 1.0)) * step(0.35, big) * step(far_(p), reach * 1.1) * (1.0 - body);
        color = mix(color, mix(warm, hot, smoothstep(0.16, 0.02, drop)), wet);
        a = max(a, wet * 0.9);
    } else {
        // Threads that each wander around the line on a way of their own
        float d = away(texture(first, place)) / ratio, middle = (begin + end_) * 0.5, light = 0.0, core = 0.0;
        for (int i = 0; i < 5; i++) {
            float n = float(i), jump = floor(phase * 3.0 + n * 0.37);
            vec3 at = vec3(q * (0.8 + 0.35 * n) + n * 13.7, phase * 1.3 + jump * 5.3);
            float bend = clouds_(at, detail) * reach * (0.35 + 0.22 * n);
            float off = abs(d - middle - bend) / (1.0 + 2.0 * reach / size);  // the same width where it is steep
            float lit = (chance(ivec3(i, int(jump), 2)) * 0.5 + 0.5) * 0.7 + 0.3;
            lit *= smoothstep(0.15, 0.55, noise(vec3(q * 0.7 - n * 4.1, phase * 2.0 + n)) * 0.9 + 0.5);
            light += lit * 1.3 / (1.0 + off * off * 0.5) + lit * 0.25 / (1.0 + off * 0.35);
            core += lit * smoothstep(1.6, 0.3, off);
        }
        light *= smoothstep(reach * 1.5, reach * 0.4, abs(d - middle)) * contrast;
        color = mix(mix(cool, warm, clamp(light * 0.8, 0.0, 1.0)), hot, clamp(core, 0.0, 1.0));
        a = clamp(light, 0.0, 1.0);
    }
    color = clamp(color, 0.0, 1.0);
    a = clamp(a * amount, 0.0, 1.0);
    result = vec4(color * a, kind == 2 || kind == 4 ? a : max(color.r, max(color.g, color.b)) * a) * window();
}""",

    # first: the picture, second: the field, third: the blurred fill, fourth: the same with less blur, fifth: the texture
    "edgelight": _WAVES + """
uniform sampler2D third, fourth, fifth;
uniform bool textured;
uniform int texture_where;
uniform int where;  // 0 around it, 1 inside, 2 on the edge
uniform int blend, paint;
uniform bool alone, use_mid;
uniform float power, gain, sided, wide, shift, stretch;
uniform float glow, glow_fall;
uniform int glow_where, glow_paint;
uniform vec2 toward, along, size;
uniform vec3 one, mid, two, glow_one, glow_two;

vec3 ramp(float t) {  // there and back again, so that it can move on forever
    t = 1.0 - abs(mod(t / stretch + shift, 2.0) - 1.0);
    if (!use_mid) return mix(one, two, t);
    return t < 0.5 ? mix(one, mid, t * 2.0) : mix(mid, two, t * 2.0 - 1.0);
}
vec3 mixed_(vec3 c, vec3 ink) {
    if (blend == 1) return min(c + ink, 1.0);
    if (blend == 2) return c + ink - c * ink;
    if (blend == 3) return mix(2.0 * c * ink, 1.0 - 2.0 * (1.0 - c) * (1.0 - ink), step(0.5, c));
    if (blend == 4) return c * ink;
    return ink;
}
float at(ivec2 p) { return away(texelFetch(second, clamp(p, ivec2(0), textureSize(second, 0) - 1), 0)); }
vec2 outward(ivec2 p) {  // from all around, as the outline has tiny steps
    vec2 sum = vec2(0.0);
    float far = max(3.0, 7.0 * ratio);
    for (int i = 0; i < 16; i++) {
        vec2 way = vec2(cos(float(i) * PI / 8.0), sin(float(i) * PI / 8.0)) * far * (i % 2 == 0 ? 1.0 : 0.6);
        sum += way * at(p + ivec2(round(way)));
    }
    return length(sum) > 1e-3 ? normalize(sum) : vec2(0.0);
}
void main() {
    vec4 c = texture(first, place);
    ivec2 p = ivec2(gl_FragCoord.xy);
    vec4 f = texelFetch(second, p, 0);
    float d = away(f) / ratio;
    vec2 past = sides(d), out_ = outward(p);

    float side = dot(out_, toward) * 0.5 + 0.5, middle = 1.25 - 1.5 * wide;
    float part = power * mix(1.0, smoothstep(middle - 0.25, middle + 0.25, side), sided);
    vec3 ink = one;
    if (paint == 1) ink = mix(two, one, smoothstep(0.3, 0.7, side));
    else if (paint == 2) ink = ramp(clamp((d - begin + feather_in) / max(end_ - begin + feather_in + feather_out, 0.01), 0.0, 1.0));
    else if (paint == 3) ink = ramp(dot(here(), along) / dot(abs(along), size) + 0.5);
    else if (paint == 4) ink = ramp(atan(here().x, -here().y) / PI + 1.0);
    else if (paint == 5 && f.z > 0.5) {  // what the subject looks like just inside of its edge
        vec2 near = (gl_FragCoord.xy + f.xy - out_ * 3.0 * max(1.0, ratio)) / target;
        ink = straight(textureLod(first, near, 0.0)).rgb;
    }
    ink = min(ink * gain, 1.0);

    float outer = fade(past.x, feather_out), within = fade(past.y, feather_in);
    float solid = clamp((end_ - begin + feather_in + feather_out + (free > 0 ? wave : 0.0)) * ratio, 0.0, 1.0);
    float over = outer * within, under = 0.0;
    if (where == 0 && begin <= 0.0) {
        // Also drawn below the subject, so that nothing shines through where its edge is soft.
        under = outer * clamp(part * solid, 0.0, 1.0) * (free == 0 && wave > 0.0 ? within : 1.0);
        if (begin > -1e-4 && (free > 0 || wave <= 0.0)) over *= clamp(feather_in * ratio, 0.0, 1.0);
    } else if (where == 1 && end_ > -1e-4 && feather_out <= 0.0 && (free > 0 || wave <= 0.0)) over = within;
    over = clamp(over * part * solid, 0.0, 1.0);
    under = over < 0.999 ? max(0.0, (under - over) / (1.0 - over)) : 0.0;  // what is left for it

    vec3 lit = vec3(0.0);
    vec2 light = vec2(0.0);  // the glow outside and inside of the subject
    if (glow > 0.0) {
        vec2 far = clamp(texture(third, place).rg * 2.0, 0.0, 1.0);
        vec2 close = clamp(texture(fourth, place).rg * 2.0, 0.0, 1.0);
        float g = min(1.0, pow(far.r * far.g, glow_fall) * 0.8 + pow(close.r * close.g, glow_fall) * 0.5);  // like real light
        lit = glow_paint == 0 ? ink : glow_paint == 1 ? glow_one : mix(glow_two, glow_one, smoothstep(0.0, 0.8, g));
        light = vec2(glow_where != 1, glow_where != 0) * clamp(g * glow * part, 0.0, 1.0);
    }
    vec3 plain = straight(c).rgb;
    if (light.y > 0.0 && !alone) c.rgb += lit * light.y * (c.a - c.rgb);
    vec4 stuff = textured ? texture(fifth, place) * clamp(part, 0.0, 1.0) : vec4(0.0);
    vec4 stuff_out = texture_where != 1 ? stuff : vec4(0.0), stuff_in = texture_where != 0 ? stuff : vec4(0.0);
    if (!alone) c.rgb = c.rgb * (1.0 - stuff_in.a) + stuff_in.rgb * c.a;
    plain = straight(c).rgb;
    vec4 seen;
    if (where == 1) {
        seen = alone ? pre(ink, over * c.a) : vec4(mix(c.rgb, mixed_(plain, ink) * c.a, over), c.a);
    } else if (alone) {
        seen = pre(ink, over + (1.0 - over) * under * (1.0 - c.a));
    } else {
        seen = vec4(c.rgb * (1.0 - over) + over * (ink * (1.0 - c.a) + mixed_(plain, ink) * c.a), over + c.a * (1.0 - over));
        seen += pre(ink, under) * (1.0 - seen.a);
    }
    seen += (alone ? stuff_out * (1.0 - c.a) + stuff_in * c.a : stuff_out) * (1.0 - seen.a);
    float rest = alone ? light.x * (1.0 - c.a) + light.y * c.a : light.x;
    seen += pre(lit, rest) * (1.0 - seen.a);
    result = seen * window();
}""",

    "shadow_shape": _FIELD + """
uniform float more, ratio;
void main() { result = vec4(clamp(0.5 - (away(texture(first, place)) - more * ratio), 0.0, 1.0)); }""",

    # first: what throws the shadow, second: the picture
    "shadow": """
uniform vec2 shift;
uniform vec3 color;
uniform float power;
uniform bool alone;
void main() {
    vec4 c = texture(second, place);
    float dark = clamp(pick(here() - shift).a * power, 0.0, 1.0);
    result = (alone ? pre(color, dark) : c + pre(color, dark) * (1.0 - c.a)) * window();
}""",
}


class Outlines:
    """Part of the EffectDrawer."""

    def _field(self, s, first, reach: float, level: float = 0.5):
        """`reach`: how far from the outline it has to be known, in pixels of the layer."""
        field = self._step("outline_find", s, first, edges=int(s.framed), level=level)
        far = 1
        while far < reach * s.ratio and far < max(s.pixels):
            far *= 2
        while far >= 1:
            field = self._step("outline_spread", s, field, far=far)
            far //= 2
        return self._step("outline_spread", s, field, far=1)  # finds what the passes before have missed

    def _edgelight(self, s, first):
        v, edges = s.v, int(s.framed)  # a cut-out goes on below the picture, so there is no edge
        width, gap, where = v["width"], v["gap"], ("out", "in", "both").index(v["where"])
        begin, end = ((gap, gap + width), (-gap - width, -gap), (gap - width / 2, gap + width / 2))[where]
        into, out, wave, glow = v["feather_in"], v["feather_out"], v["wave"], v["glow"] > 0
        if where == 1:
            end -= out  # fades before it comes to the edge, as nothing is seen after it
            begin = min(begin, end)
        free = 0 if v["wave_on"] == "line" else 2 if where == 1 else 1
        shape = self._blurred(s, first, v["smooth"], v["smooth"], edges) if v["smooth"] > 0 else first
        textured = v["texture"] != "none" and v["tex_amount"] > 0
        reach = max(abs(begin) + into, abs(end) + out) + wave + 3
        reach = max(reach + (v["glow_size"] * 1.6 if glow else 0), reach + v["tex_reach"] * 2 if textured else 0)
        level = max(0.0, 1 + wobble(int(v["seed"]) * 16 + 5, s.run()) * v["flicker"] / 100 * 1.2)
        field = self._field(s, shape, reach, v["level"] / 100)
        line = {"ratio": s.ratio, "begin": begin, "end_": end, "feather_in": into, "feather_out": out,
                "curve": 2 ** ((v["falloff"] - 50) / 25), "wave": wave, "wave_size": v["wave_size"], "free": free,
                "wave_kind": ("smooth", "jagged", "regular").index(v["wave_kind"]), "wave_detail": v["wave_detail"],
                "wave_phase": s.run("wave_speed") + v["evolution"] / 360}
        if glow:
            fill = self._step("edge_fill", s, field, **line)
            far, close = (self._blurred(s, fill, v["glow_size"] * part, v["glow_size"] * part, 1) for part in (1, 0.22))
        if textured:
            own = self._step(
                "edge_texture", s, field, kind=TEXTURES.index(v["texture"]), detail=round(v["tex_detail"]), ratio=s.ratio,
                begin=begin, end_=end, size=v["tex_size"], reach=max(v["tex_reach"], 0.5), amount=v["tex_amount"] / 100 * level,
                contrast=v["tex_contrast"] / 100, phase=s.run("tex_speed") + v["evolution"] / 360, flow=way_of(v["tex_angle"]),
                hot=color_of(v["tex_hot"]), warm=color_of(v["tex_warm"]), cool=color_of(v["tex_cool"]))
            own.use(4)
        if glow:
            far.use(2)
            close.use(3)
        return self._step("edgelight", s, first, field, edges=edges, third=2, fourth=3, fifth=4, where=where, **line, textured=textured,
                          texture_where=("out", "in", "both").index(v["tex_where"]),
                          power=v["strength"] / 100, gain=v["gain"] / 100, alone=v["show"] == "edge",
                          sided=v["sided"] / 100, wide=v["wide"] / 100, toward=way_of(v["angle"]),
                          blend=("normal", "add", "screen", "overlay", "multiply").index(v["blend"]),
                          paint=("color", "two", "out", "across", "around", "own").index(v["paint"]),
                          use_mid=v["use_mid"], size=s.own, along=way_of(v["grad_angle"]), stretch=v["grad_size"] / 100,
                          shift=v["grad_shift"] / 100 + s.run("grad_speed"), glow=v["glow"] / 100 * level,
                          glow_fall=2 ** ((v["glow_fall"] - 50) / 25), glow_where=("out", "in", "both").index(v["glow_where"]),
                          glow_paint=("line", "color", "grad").index(v["glow_paint"]),
                          **{key: color_of(v[key]) for key in ("one", "mid", "two", "glow_one", "glow_two")})

    def _shadow(self, s, first):
        v, edges, shape = s.v, int(s.framed), first
        if v["spread"] > 0:
            field = self._field(s, first, v["spread"] + 3)
            shape = self._step("shadow_shape", s, field, more=v["spread"], ratio=s.ratio)
        shape = self._blurred(s, shape, v["soft"], v["soft"], edges)
        way = way_of(v["angle"])
        return self._step("shadow", s, shape, first, edges=edges, shift=(way[0] * v["distance"], way[1] * v["distance"]),
                          color=color_of(v["color"]), power=v["strength"] / 100, alone=v["alone"])


def grow(kind: str, v: dict) -> float | None:
    """How far these reach beyond the layer. None: not one of them."""
    if kind == "edgelight":
        glow = v["glow_size"] * 1.6 if v["glow"] > 0 and v["glow_where"] != "in" else 0.0
        line = 0.0 if v["where"] == "in" else v["gap"] + v["width"] / (2 if v["where"] == "both" else 1) + v["feather_out"] + v["wave"]
        more = v["tex_reach"] * 1.5 + v["tex_size"] * 0.5 if v["texture"] != "none" and v["tex_where"] != "in" else 0.0
        return max(0.0, line) + max(glow, more) + 2 if line or glow or more else 0.0
    if kind == "shadow":
        return abs(v["distance"]) + v["spread"] + v["soft"] * 1.6 + 1
    return None

