"""The programs that run on the graphics card, one per step of an effect.

All pictures are premultiplied: colors are already multiplied with opacity.
Places are in pixels of the layer, counted from its middle, so an effect looks
the same in a small preview and in a large export."""

HEADER = """
#version 330
in vec2 place;
out vec4 result;
uniform sampler2D first, second;
uniform vec2 target;   // pixels of the result
uniform vec2 buf;      // size of the picture with its margin, in pixels of the layer
uniform vec2 room;     // half the size of what is inside the margin
uniform vec2 room_at;  // its middle
uniform vec2 inner;    // half the size of the picture that the effect belongs to
uniform int edges;     // outside of it: 0 nothing, 1 stretched, 2 mirrored
uniform float time;
uniform int seed;
const float PI = 3.14159265358979;

vec2 here() { return (place - 0.5) * buf; }

vec4 pick(vec2 p) {
    vec2 pixel = buf / vec2(textureSize(first, 0));
    float cover = 1.0;
    p -= room_at;
    if (edges == 2) {
        vec2 q = mod(p / room + 1.0, 4.0);
        p = (mix(q, 4.0 - q, step(2.0, q)) - 1.0) * room;
    }
    if (edges > 0) p = clamp(p, 0.5 * pixel - room, room - 0.5 * pixel);
    p += room_at;
    if (edges == 0) {
        vec2 left = clamp((buf * 0.5 - abs(p)) / pixel + 0.5, 0.0, 1.0);
        cover = left.x * left.y;
    }
    return textureLod(first, p / buf + 0.5, 0.0) * cover;
}

// A stretched or mirrored picture stays inside its borders.
float window() {
    if (edges == 0) return 1.0;
    vec2 left = clamp((room - abs(here() - room_at)) * target / buf + 0.5, 0.0, 1.0);
    return left.x * left.y;
}

vec4 straight(vec4 c) { return c.a > 1e-5 ? vec4(c.rgb / c.a, c.a) : vec4(0.0); }
vec4 pre(vec3 c, float a) { return vec4(c * a, a); }
float luma(vec3 c) { return dot(c, vec3(0.2126, 0.7152, 0.0722)); }
vec3 linear(vec3 c) { return pow(max(c, 0.0), vec3(2.2)); }
vec3 encoded(vec3 c) { return pow(max(c, 0.0), vec3(1.0 / 2.2)); }
mat2 turned(float angle) { float c = cos(angle), s = sin(angle); return mat2(c, s, -s, c); }

// Whole numbers give the same chance on every graphics card.
uint mixed(uvec3 v) {
    uint h = v.x * 374761393u + v.y * 668265263u + v.z * 2147483647u + uint(seed) * 1013904223u;
    h = (h ^ (h >> 13)) * 1274126177u;
    h = (h ^ (h >> 15)) * 2246822519u;
    return h ^ (h >> 16);
}
float chance(ivec3 v) { return float(mixed(uvec3(v)) >> 8) / 8388608.0 - 1.0; }
float corner(ivec3 cell, vec3 away) {
    uint h = (mixed(uvec3(cell)) >> 4) & 15u;
    float u = h < 8u ? away.x : away.y, v = h < 4u ? away.y : (h == 12u || h == 14u) ? away.x : away.z;
    return ((h & 1u) == 0u ? u : -u) + ((h & 2u) == 0u ? v : -v);
}
float noise(vec3 p) {  // about -1 to 1
    ivec3 c = ivec3(floor(p));
    vec3 f = fract(p), s = f * f * f * (f * (f * 6.0 - 15.0) + 10.0);
    vec4 near, far;
    for (int i = 0; i < 4; i++) {
        ivec3 o = ivec3(i & 1, i >> 1, 0);
        near[i] = corner(c + o, f - vec3(o));
        far[i] = corner(c + o + ivec3(0, 0, 1), f - vec3(o) - vec3(0, 0, 1));
    }
    vec4 m = mix(near, far, s.z);
    vec2 n = mix(m.xz, m.yw, s.x);
    return mix(n.x, n.y, s.y);
}
float clouds(vec3 p, float detail) {
    float sum = 0.0, size = 1.0;
    for (int i = 0; i < 8; i++) {
        float part = clamp(detail - float(i), 0.0, 1.0);
        if (part <= 0.0) break;
        sum += noise(p) * size * part;
        p = p * 2.03 + 17.3;
        size *= 0.5;
    }
    return sum;
}
// 0 at the borders of the picture, 1 further inside
uniform float pin;
float pinned(vec2 p) {
    vec2 left = (inner - abs(p)) / (max(pin, 1e-4) * min(inner.x, inner.y));
    return pin <= 0.0 ? 1.0 : smoothstep(0.0, 1.0, clamp(min(left.x, left.y), 0.0, 1.0));
}
"""

BODIES = {
    "fill": "void main() { result = pick(here()); }",
    "cut": "void main() { result = textureLod(first, place, 0.0) * window(); }",

    "blend": """
uniform float part;
void main() { result = mix(texture(first, place), texture(second, place), part); }""",

    # Shake and Twitch: the sum of many positions is motion blur.
    "move": """
uniform int count;
uniform vec4 moves[32];  // x, y, rotation, zoom
uniform vec2 split;
uniform float gain, shift;
vec4 at(vec2 p) {
    vec4 sum = vec4(0.0);
    for (int i = 0; i < count; i++)
        sum += pick(turned(-moves[i].z) * (p - moves[i].xy) / moves[i].w);
    return sum / float(count);
}
void main() {
    vec2 p = here();
    vec4 c = at(p);
    if (split != vec2(0.0)) {
        vec4 r = at(p - split), b = at(p + split);
        c = vec4(r.r, c.g, b.b, max(c.a, max(r.a, b.a)));
    }
    c.rgb = mix(c.rgb, c.gbr, shift) * gain;
    result = c * window();
}""",

    "flicker": """
uniform float level, amount;
uniform int what;
uniform vec3 color;
void main() {
    vec4 c = texture(first, place);
    if (what == 0) c.rgb *= max(0.0, 1.0 + level * amount);
    else if (what == 1) c *= clamp(1.0 + level * amount, 0.0, 1.0);
    else c.rgb = mix(c.rgb, color * c.a, clamp(level * amount, 0.0, 1.0));
    result = c;
}""",

    "hsb": """
uniform float range, hue, saturation, brightness, width, soft, c_hue, c_saturation;
uniform bool colorize;
vec3 to_hsl(vec3 c) {
    float high = max(c.r, max(c.g, c.b)), low = min(c.r, min(c.g, c.b)), d = high - low, l = (high + low) / 2.0;
    if (d < 1e-5) return vec3(0.0, 0.0, l);
    float h = high == c.r ? (c.g - c.b) / d : high == c.g ? 2.0 + (c.b - c.r) / d : 4.0 + (c.r - c.g) / d;
    return vec3(mod(h * 60.0, 360.0), clamp(d / max(1.0 - abs(2.0 * l - 1.0), 1e-5), 0.0, 1.0), l);
}
vec3 to_rgb(vec3 c) {
    vec3 k = mod(vec3(0.0, 8.0, 4.0) + c.x / 30.0, 12.0);
    float a = c.y * min(c.z, 1.0 - c.z);
    return c.z - a * max(vec3(-1.0), min(min(k - 3.0, 9.0 - k), vec3(1.0)));
}
void main() {
    vec4 c = straight(texture(first, place));
    vec3 from = clamp(c.rgb, 0.0, 1.0), hsl = to_hsl(from);
    float part = 1.0;
    if (range >= 0.0) {
        float away = abs(mod(hsl.x - range + 180.0, 360.0) - 180.0), reach = width / 2.0;
        part = 1.0 - smoothstep(reach * (1.0 - soft * 0.9), reach * (1.0 + soft * 0.9) + 0.5, away);
        part *= smoothstep(0.02, 0.12, hsl.y);
    }
    vec3 to = colorize ? to_rgb(vec3(mod(c_hue, 360.0), c_saturation, hsl.z)) : from;
    vec3 now = to_hsl(to);
    to = to_rgb(vec3(mod(now.x + hue, 360.0), now.yz));
    to = clamp(mix(vec3(luma(to)), to, 1.0 + saturation), 0.0, 1.0);
    to = brightness > 0.0 ? mix(to, vec3(1.0), brightness) : to * (1.0 + brightness);
    result = pre(mix(from, to, part), c.a);
}""",

    "correct": """
uniform float exposure, contrast, highlights, shadows, whites, blacks, gamma, temperature, tint, vibrance, saturation;
uniform float low, mid, high, fade;
uniform vec3 low_color, mid_color, high_color;
vec3 graded(vec3 c, vec3 color, float amount) { return c + (color - luma(color)) * amount; }
void main() {
    vec4 c = straight(texture(first, place));
    vec3 v = c.rgb;
    if (exposure != 0.0 || temperature != 0.0 || tint != 0.0) {
        vec3 white = exp2(vec3(0.55, 0.0, -0.75) * temperature + vec3(0.25, -0.45, 0.25) * tint);
        v = encoded(linear(v) * white / luma(white) * exp2(exposure));
    }
    v += blacks * 0.25 * pow(clamp(1.0 - v, 0.0, 1.0), vec3(3.0));
    v += whites * 0.35 * pow(clamp(v, 0.0, 1.0), vec3(3.0));
    float l = clamp(luma(v), 0.0, 1.0);
    v *= 1.0 + shadows * (shadows > 0.0 ? 1.1 : 0.8) * pow(1.0 - l, 3.0) * smoothstep(0.0, 0.1, l + 0.04);
    v = mix(v, highlights > 0.0 ? 1.0 - (1.0 - v) * 0.45 : v * 0.78, abs(highlights) * smoothstep(0.35, 1.0, l));
    v = (v - 0.5) * (contrast > 0.0 ? 1.0 + contrast * 1.5 : 1.0 + contrast) + 0.5;
    if (gamma != 1.0) v = pow(max(v, 0.0), vec3(1.0 / gamma));
    float gray = luma(v), range = max(v.r, max(v.g, v.b)) - min(v.r, min(v.g, v.b));
    v = mix(vec3(gray), v, max(0.0, 1.0 + saturation + vibrance * (1.0 - clamp(range * 1.6, 0.0, 1.0))));
    l = clamp(luma(v), 0.0, 1.0);
    v = graded(v, low_color, low * (1.0 - smoothstep(0.0, 0.55, l)));
    v = graded(v, mid_color, mid * (1.0 - smoothstep(0.1, 0.5, abs(l - 0.5))));
    v = graded(v, high_color, high * smoothstep(0.45, 1.0, l));
    v = mix(v, v * 0.78 + 0.16, fade);
    result = pre(clamp(v, 0.0, 1.0), c.a);
}""",

    "tile": """
uniform vec2 center, own, tile, whole;
uniform bool mirror, rows;
uniform float phase;
vec4 tiled(vec2 p) {
    vec2 d = (p - center) / (own * tile) + 0.5;
    if (rows) d.x += phase * mod(floor(d.y), 2.0);
    else d.y += phase * mod(floor(d.x), 2.0);
    vec2 number = floor(d), part = d - number;
    if (mirror) part = mix(part, 1.0 - part, mod(number, 2.0));
    return pick((part - 0.5) * own);
}
void main() {
    vec2 p = here(), pixel = buf / target;
    int n = int(clamp(ceil(1.0 / min(tile.x, tile.y) - 0.01), 1.0, 8.0));  // small tiles need more samples
    vec4 sum = vec4(0.0);
    for (int y = 0; y < n; y++) for (int x = 0; x < n; x++)
        sum += tiled(p + ((vec2(x, y) + 0.5) / float(n) - 0.5) * pixel);
    vec2 left = clamp((own * whole * 0.5 - abs(p)) / pixel + 0.5, 0.0, 1.0);
    result = sum / float(n * n) * left.x * left.y;
}""",

    "turbulent": """
uniform int style;
uniform float amount, size, detail, evolution;
uniform vec2 drift;
void main() {
    vec2 p = here();
    vec3 q = vec3((p - drift) / size, evolution);
    vec2 d;
    if (style == 0 || style > 2) d = vec2(clouds(q, detail), clouds(q + vec3(31.7, 57.1, 11.3), detail));
    else {  // along the slopes of the clouds, or around them
        float e = 0.02, middle = clouds(q, detail);
        d = vec2(clouds(q + vec3(e, 0, 0), detail) - middle, clouds(q + vec3(0, e, 0), detail) - middle) / e * 0.22;
        if (style == 1) d = vec2(-d.y, d.x);
    }
    if (style == 3) d.y = 0.0;
    if (style == 4) d.x = 0.0;
    result = pick(p - d * amount * pinned(p)) * window();
}""",

    "wave": """
uniform int style;
uniform float height, width, phase;
uniform vec2 along;
float wave(float q) {
    float f = fract(q);
    if (style == 0) return sin(q * 2.0 * PI);
    if (style == 1) return 1.0 - abs(fract(q + 0.25) * 4.0 - 2.0);
    if (style == 2) return f < 0.5 ? 1.0 : -1.0;
    if (style == 3) return f * 2.0 - 1.0;
    return clamp(noise(vec3(q, 0.37, 0.71)) * 1.6, -1.0, 1.0);
}
void main() {
    vec2 p = here();
    float q = dot(p, along) / width;
    float d = style == 5 ? chance(ivec3(floor(q + 0.5), floor(phase * 8.0), 5)) : wave(q - phase);
    result = pick(p - vec2(-along.y, along.x) * d * height * pinned(p)) * window();
}""",

    "lens": """
uniform int style;
uniform float amount, radius, rings, phase, fringe, size;
uniform vec2 center;
vec2 warp(vec2 d) {
    float r = length(d) / radius;
    if (style == 0) {
        float k = amount > 0.0 ? amount : max(amount * 0.5, -0.9);
        float far = length(inner) / radius;  // the corners stay where they are
        k /= far * far;
        return d * (1.0 + k * r * r) / (1.0 + k * far * far);
    }
    if (r >= 1.0 || r < 1e-5) return d;
    if (style == 1) {
        float from = pow(r, amount > 0.0 ? 1.0 + amount : 1.0 / (1.0 - amount));
        return d * mix(from, r, smoothstep(0.6, 1.0, r)) / r;
    }
    if (style == 2) return turned(-amount * 2.0 * PI * (1.0 - r) * (1.0 - r)) * d;
    return d + d / (r * radius) * sin((r * radius / rings - phase) * 2.0 * PI) * amount * rings * 0.3 * (1.0 - r * r);
}
void main() {
    vec2 d = warp((here() - center) / size);
    vec4 c = pick(center + d);
    if (fringe > 0.0) {
        float more = fringe * 0.06 * length(d) / length(inner);
        vec4 r = pick(center + d * (1.0 - more)), b = pick(center + d * (1.0 + more));
        c = vec4(r.r, c.g, b.b, max(c.a, max(r.a, b.a)));
    }
    result = c * window();
}""",

    "jaws": """
uniform int style;
uniform float open, height, width, soft;
uniform bool slide;
uniform vec2 center, across;
uniform ivec2 shows;  // what the teeth and the opening show: 0 the picture, 1 nothing, 2 the color
uniform vec3 color;
vec4 seen(int what, vec2 p) { return what == 0 ? pick(p) : what == 1 ? vec4(0.0) : vec4(color, 1.0); }
float teeth(float u) {
    float tri = 1.0 - abs(fract(u) * 4.0 - 2.0);  // -1 to 1
    if (style == 1) tri = clamp(tri * 2.2, -1.0, 1.0);
    else if (style == 2) tri = fract(u) < 0.5 ? 1.0 : -1.0;
    else if (style == 3) tri = sin(u * 2.0 * PI);
    return tri * 0.5 * height;
}
void main() {
    vec2 p = here(), d = p - center;
    float away = dot(d, across) - teeth(dot(d, vec2(-across.y, across.x)) / width);
    float border = soft > 0.0 ? soft : min(fwidth(away), 8.0 * buf.x / target.x);
    float cover = clamp((abs(away) - open) / max(border, 1e-4) + (soft > 0.0 ? 0.0 : 0.5), 0.0, 1.0);
    vec2 moved = slide ? p - across * max(open, 0.0) * sign(away) : p;
    result = mix(seen(shows.y, p), seen(shows.x, moved), cover) * window();
}""",

    # --- keying ---

    # How much of each pixel stays: red, and green as it was before the edge is changed.
    "key": """
uniform int what;  // 0 a color, 1 dark, 2 light
uniform vec3 color;
uniform float tolerance, soft, shade;
uniform bool invert;
vec2 tone(vec3 c) { float y = luma(c); return vec2((c.b - y) / 1.8556, (c.r - y) / 1.5748); }
void main() {
    vec3 c = clamp(straight(texture(first, place)).rgb, 0.0, 1.0);
    float y = luma(c), away;
    if (what > 0) away = what == 1 ? y : 1.0 - y;
    else {
        vec2 k = tone(color), t = tone(c);
        float strong = length(k), part = smoothstep(0.04, 0.15, strong);
        vec2 way = strong > 1e-4 ? k / strong : vec2(0.0);
        float along = dot(t, way);  // a purer green than the key color is meant as well
        float tinted = length(vec2(max(0.0, strong - along), length(t - way * along)));
        away = length(vec2(mix(distance(t, k), tinted, part), (y - luma(color)) * mix(1.0, shade, part)));
    }
    float stays = smoothstep(tolerance, tolerance + max(soft, 0.004), away);
    if (invert) stays = 1.0 - stays;
    result = vec4(stays, stays, 0.0, 1.0);
}""",

    "key_thin": """
uniform float thin;
void main() {
    vec2 p = here();
    vec4 m = texture(first, place);
    for (int i = 0; i < 48; i++) {
        float turn = float(i) * 2.39996, far = sqrt((float(i) + 1.0) / 48.0);
        float other = pick(p + vec2(cos(turn), sin(turn)) * far * abs(thin)).r;
        m.r = thin > 0.0 ? min(m.r, other) : max(m.r, other);
    }
    result = m;
}""",

    # first: blurred. Only fades inward, so that nothing of the background comes back.
    "key_fade": """
void main() {
    vec4 m = texture(second, place);
    result = vec4(min(m.r, clamp(texture(first, place).r * 2.0 - 1.0, 0.0, 1.0)), m.gba);
}""",

    "key_cut": """
uniform int what;
uniform vec3 color;
uniform float clean, spill;
uniform bool invert, matte;
void main() {  // second: how much stays
    vec4 from = texture(first, place);
    vec2 stays = texture(second, place).rg;
    if (matte) { result = pre(vec3(stays.r), from.a); return; }
    vec3 c = straight(from).rgb;
    if (!invert) {
        vec3 old = what == 1 ? vec3(0.0) : what == 2 ? vec3(1.0) : color;
        c = mix(c, clamp((c - old * (1.0 - stays.g)) / max(stays.g, 0.05), 0.0, 1.0), clean * step(stays.g, 0.999));
        float y = luma(c), k = luma(color);
        vec2 way = vec2((color.b - k) / 1.8556, (color.r - k) / 1.5748), t = vec2((c.b - y) / 1.8556, (c.r - y) / 1.5748);
        float strong = length(way);
        if (what == 0 && strong > 0.04) {
            way /= strong;
            float along = dot(t, way);
            t -= way * max(0.0, along - length(t - way * along)) * spill * smoothstep(0.04, 0.15, strong);
            c = vec3(y + 1.5748 * t.y, 0.0, y + 1.8556 * t.x);
            c.g = (y - 0.2126 * c.r - 0.0722 * c.b) / 0.7152;
            c = clamp(c, 0.0, 1.0);
        }
    }
    result = pre(c, from.a * stays.r);
}""",

    # --- light ---

    "bright": """
uniform float threshold, smoothness;
void main() {
    vec4 c = vec4(0.0);
    for (int i = 0; i < 4; i++)
        c += textureLod(first, place + (vec2(i & 1, i >> 1) * 2.0 - 1.0) * 0.25 / target, 0.0) / 4.0;
    vec4 s = straight(c);
    float l = max(s.r, max(s.g, s.b));
    float part = threshold <= 0.0 ? 1.0 : smoothstep(threshold - smoothness, threshold + smoothness, l);
    result = vec4(linear(min(s.rgb, 4.0)) * s.a * part, 1.0);
}""",

    "down": """
void main() {
    vec2 s = 0.5 / target;
    vec4 c = textureLod(first, place, 0.0) * 4.0;
    for (int i = 0; i < 4; i++) c += textureLod(first, place + (vec2(i & 1, i >> 1) * 2.0 - 1.0) * s, 0.0) * 3.0;
    result = c / 16.0;
}""",

    "up": """
uniform vec3 gain, weight;
void main() {
    vec2 s = 1.0 / vec2(textureSize(first, 0));
    vec3 c = textureLod(first, place, 0.0).rgb * 4.0;
    for (int i = 0; i < 4; i++) {
        c += textureLod(first, place + (vec2(i & 1, i >> 1) * 2.0 - 1.0) * s, 0.0).rgb;
        vec2 way = i < 2 ? vec2(float(i) * 2.0 - 1.0, 0.0) : vec2(0.0, float(i) * 2.0 - 5.0);
        c += textureLod(first, place + way * s, 0.0).rgb * 2.0;
    }
    result = vec4(c / 16.0 * gain + textureLod(second, place, 0.0).rgb * weight, 1.0);
}""",

    "rays": """
uniform vec2 center;
uniform float reach, decay, part;
void main() {
    vec2 d = here() - center;
    vec3 sum = vec3(0.0);
    float total = 0.0;
    for (int i = 0; i < 12; i++) {
        float x = float(i) * part, w = exp(-decay * x);
        sum += pick(center + d * exp(-reach * x)).rgb * w;
        total += w;
    }
    result = vec4(sum / total, 1.0);
}""",

    "shimmer": """
uniform vec2 center;
uniform float amount, detail;
void main() {
    vec2 d = here() - center;
    float l = length(d), n = noise(vec3(d / max(l, 1e-3) * detail * 0.32, time));
    n += 0.5 * noise(vec3(d / max(l, 1e-3) * detail * 0.75 + 40.0, time * 1.7));
    float part = 1.0 - amount * smoothstep(-0.45, 0.45, n) * smoothstep(0.0, 0.05, l / length(inner));
    result = vec4(texture(first, place).rgb * part, 1.0);
}""",

    "join": """
uniform float exposure, tint, saturation, source, margin;
uniform vec3 color;
uniform int blend;
void main() {
    vec4 c = straight(texture(first, place));
    vec3 light = textureLod(second, place, 0.0).rgb * exposure;
    light = max(mix(vec3(luma(light)), light, saturation), 0.0);
    light = mix(light, luma(light) * linear(color) / max(luma(linear(color)), 0.05), tint);
    if (margin > 0.0) {  // fades out completely before the margin ends
        vec2 left = buf * 0.5 - abs(here());
        light *= smoothstep(0.0, margin * 0.7, min(left.x, left.y));
    }
    float under = c.a * source;
    vec3 base = linear(c.rgb * under), seen = encoded(light);
    vec3 sum = blend == 1 ? base + light : blend == 2 ? max(base, light)
        : 1.0 - (1.0 - min(base, 1.0)) * (1.0 - min(light, 1.0));
    // Light makes a layer less transparent, but never darkens what is below it.
    result = vec4(encoded(sum), clamp(max(under, max(seen.r, max(seen.g, seen.b))), 0.0, 1.0));
}""",

    "edges": """
uniform int style;
uniform float width, strength, threshold, soft;
uniform bool own, invert;
uniform vec3 color, back;
void main() {  // first: smoothed, second: the picture
    vec2 p = here();
    vec2 s = max(vec2(width * 0.5), buf / vec2(textureSize(first, 0)));
    vec4 a = pick(p + vec2(-s.x, -s.y)), b = pick(p + vec2(0, -s.y)), c = pick(p + vec2(s.x, -s.y));
    vec4 d = pick(p + vec2(-s.x, 0)), f = pick(p + vec2(s.x, 0));
    vec4 g = pick(p + vec2(-s.x, s.y)), h = pick(p + vec2(0, s.y)), i = pick(p + s);
    vec4 x = c + 2.0 * f + i - a - 2.0 * d - g, y = g + 2.0 * h + i - a - 2.0 * b - c;
    vec4 m = sqrt(x * x + y * y) / 4.0;
    float edge = max(max(m.r, m.g), max(m.b, m.a)) * strength;
    float line = smoothstep(threshold, threshold + 0.02 + soft * 0.6, edge);
    vec4 from = texture(second, place), plain = straight(from);
    float around = max(from.a, min(1.0, m.a * 4.0));  // lines of text lie partly outside of it
    if (invert) line = 1.0 - line;
    vec3 ink = own ? plain.rgb / max(max(plain.r, max(plain.g, plain.b)), 0.08) : color;
    if (style == 2) result = pre(ink, line * around);
    else result = pre(mix(style == 0 ? back : plain.rgb, ink, line), max(from.a, line * around));
}""",

    # --- blur ---

    "gauss": """
uniform vec2 way;     // one pixel of this picture
uniform float sigma;  // in pixels of this picture
vec4 grab(vec2 at) {
    if (edges > 0) return textureLod(first, at, 0.0);
    vec2 left = clamp((0.5 - abs(at - 0.5)) * vec2(textureSize(first, 0)) + 0.5, 0.0, 1.0);
    return textureLod(first, at, 0.0) * left.x * left.y;
}
void main() {
    vec4 sum = grab(place);
    float total = 1.0;
    int count = int(ceil(sigma * 3.0));
    for (int i = 1; i <= count; i += 2) {  // two pixels with one look between them
        float a = exp(-0.5 * float(i * i) / (sigma * sigma));
        float b = exp(-0.5 * float((i + 1) * (i + 1)) / (sigma * sigma)), w = a + b;
        vec2 o = way * (float(i) + b / max(w, 1e-20));
        sum += (grab(place + o) + grab(place - o)) * w;
        total += 2.0 * w;
    }
    result = sum / total;
}""",

    "streak": """
uniform vec2 way;
void main() {
    vec2 p = here();
    vec4 sum = vec4(0.0);
    for (int i = 0; i < 24; i++) sum += pick(p + way * ((float(i) + 0.5) / 24.0 - 0.5));
    result = sum / 24.0 * window();
}""",

    "radial": """
uniform vec2 center;
uniform float amount, clear;
uniform bool spin;
void main() {
    vec2 p = here(), d = p - center;
    float part = amount * (clear > 0.0 ? smoothstep(clear * 0.6, clear * 1.4, length(d)) : 1.0);
    vec4 sum = vec4(0.0);
    for (int i = 0; i < 24; i++) {
        float x = ((float(i) + 0.5) / 24.0 - 0.5) * part;
        sum += pick(center + (spin ? turned(x) * d : d * exp(x)));
    }
    result = sum / 24.0 * window();
}""",
}
