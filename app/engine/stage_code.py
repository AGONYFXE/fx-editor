"""The programs of stage.py for the graphics card."""

_HEAD = """
#version 330
const float PI = 3.14159265;
vec3 to_linear(vec3 c) { return mix(c / 12.92, pow((max(c, 0.0) + 0.055) / 1.055, vec3(2.4)), step(0.04045, c)); }
vec3 to_screen(vec3 c) { return mix(c * 12.92, 1.055 * pow(max(c, 0.0), vec3(1.0 / 2.4)) - 0.055, step(0.0031308, c)); }
float noise(vec2 at) { return fract(52.9829189 * fract(dot(at, vec2(0.06711056, 0.00583715)))); }
"""

_LIGHT = """
uniform int lights;
uniform int l_kind[8], l_fall[8], l_tile[8];  // 0 point, 1 spot, 2 sun, 3 ambient; none, smooth, real
uniform vec3 l_place[8], l_way[8], l_color[8];
uniform vec4 l_more[8], l_fit[8];  // range, edge of the cone, where it begins to fade, softness of shadows
uniform float l_shade[8];
uniform mat3 l_turn[8];
uniform sampler2D shadows;
uniform int grid;

// The place in the shadow map and the distance, or a negative one outside of it.
vec3 on_map(int i, vec3 p) {
    int tile = l_tile[i];
    vec2 at;
    float far;
    if (l_kind[i] == 2) {
        vec3 v = transpose(l_turn[i]) * (p - l_fit[i].xyz);
        at = v.xy / l_fit[i].w;
        far = v.z + l_fit[i].w;
    } else if (l_kind[i] == 1) {
        vec3 v = transpose(l_turn[i]) * (p - l_place[i]);
        far = v.z;
        at = v.xy / max(v.z, 1e-3) * l_fit[i].x;
    } else {
        vec3 v = p - l_place[i], size = abs(v);
        int a = size.x >= size.y && size.x >= size.z ? 0 : size.y >= size.z ? 1 : 2;
        far = size[a];
        at = vec2(v[(a + 1) % 3], v[(a + 2) % 3]) / max(far, 1e-3) * l_fit[i].x;
        tile += a * 2 + (v[a] < 0.0 ? 1 : 0);
    }
    if (max(abs(at.x), abs(at.y)) >= 1.0 || far <= 0.0) return vec3(0.0, 0.0, -1.0);
    return vec3((vec2(tile % grid, tile / grid) + at * 0.5 + 0.5) / float(grid), far);
}

float texel_at(int i, float far) {  // how large a pixel of the shadow map is there
    float side = float(textureSize(shadows, 0).x / grid);
    return 2.0 / side * (l_kind[i] == 2 ? l_fit[i].w : far / l_fit[i].x);
}

vec2 spread(int k, int count, float turn) {
    float a = float(k) * 2.39996323 + turn * 6.2831853;
    return sqrt((float(k) + 0.5) / float(count)) * vec2(cos(a), sin(a));
}

// How much of the light arrives. The samples lie on the surface itself, so that it doesn't shade itself.
float arrives(int i, vec3 p, vec3 n) {
    if (l_tile[i] < 0 || l_shade[i] <= 0.0) return 1.0;
    float texel = texel_at(i, max(on_map(i, p).z, 1.0));
    vec3 q = p + n * texel * 2.0;
    vec3 side = normalize(abs(n.y) < 0.9 ? cross(n, vec3(0.0, 1.0, 0.0)) : cross(n, vec3(1.0, 0.0, 0.0))), up = cross(n, side);
    float soft = l_more[i].w, turn = noise(gl_FragCoord.xy), room = soft + texel * 1.5;
    float sum = 0.0, found = 0.0;
    for (int k = 0; k < 20; k++) {
        vec2 o = spread(k, 20, turn) * room;
        vec3 m = on_map(i, q + side * o.x + up * o.y);
        if (m.z <= 0.0) continue;
        float b = textureLod(shadows, m.xy, 0.0).r;
        if (b < m.z - texel * 1.5) { sum += (m.z - b) / (l_kind[i] == 2 ? 1000.0 : b); found += 1.0; }
    }
    if (found < 0.5) return 1.0;
    float wide = clamp(soft * sum / found, texel * 1.5, room * 2.0);
    float open = 0.0;
    for (int k = 0; k < 40; k++) {
        vec2 o = spread(k, 40, turn) * wide;
        vec3 m = on_map(i, q + side * o.x + up * o.y);
        open += m.z <= 0.0 || textureLod(shadows, m.xy, 0.0).r >= m.z - texel * 1.5 ? 1.0 : 0.0;
    }
    return 1.0 - l_shade[i] * (1.0 - open / 40.0);
}

// The color that reaches a place, and the way to the light.
vec3 reaching(int i, vec3 p, out vec3 way) {
    if (l_kind[i] == 2) { way = -l_way[i]; return l_color[i]; }
    vec3 v = l_place[i] - p;
    float far = max(length(v), 1e-3), power = 1.0;
    way = v / far;
    if (l_fall[i] == 1) power = 1.0 - smoothstep(0.0, 1.0, far / l_more[i].x);
    if (l_fall[i] == 2) { float part = l_more[i].x / max(far, l_more[i].x); power = part * part; }
    if (l_kind[i] == 1) power *= smoothstep(l_more[i].y, l_more[i].z, dot(-way, l_way[i]));
    return l_color[i] * power;
}

// Diffuse and shining light of all lights. A surface that faces a light of 100 % has exactly its own color.
void all_light(vec3 p, vec3 n, vec3 flat_n, vec3 eye_way, vec3 base, float metal, float rough, float gleam, out vec3 plain, out vec3 bright) {
    plain = bright = vec3(0.0);
    vec3 f0 = mix(vec3(0.04), base, metal);
    float a = max(rough * rough, 0.002), a2 = a * a, nv = max(dot(n, eye_way), 1e-3);
    for (int i = 0; i < lights; i++) {
        if (l_kind[i] == 3) { plain += l_color[i] * base * (1.0 - metal); continue; }
        vec3 way, color = reaching(i, p, way);
        float nl = dot(n, way);
        if (nl <= 0.0 || dot(flat_n, way) <= 0.0 || all(equal(color, vec3(0.0)))) continue;
        color *= nl * arrives(i, p, flat_n);
        plain += color * base * (1.0 - metal);
        if (gleam <= 0.0) continue;
        vec3 h = normalize(way + eye_way);
        float nh = max(dot(n, h), 0.0), d = nh * nh * (a2 - 1.0) + 1.0, k = a * 0.5;
        float shape = a2 / (d * d) / (4.0 * mix(nl, 1.0, k) * mix(nv, 1.0, k));
        bright += gleam * color * shape * (f0 + (1.0 - f0) * pow(1.0 - max(dot(h, eye_way), 0.0), 5.0));
    }
}
"""

_COPY = """
#version 330
in vec2 place;
out vec4 result;
uniform sampler2D first;
uniform float part = 1.0;
void main() { result = textureLod(first, place, 0.0) * part; }
"""

# Light on a flat layer, in its own pixels.
_SHEET = _HEAD + _LIGHT + """
in vec2 place;
out vec4 result;
uniform sampler2D first;
uniform mat4 place4;
uniform vec2 buf;
uniform vec3 eye;
uniform bool lit;
uniform float shine, metal, lit_up;
void main() {
    vec4 c = textureLod(first, place, 0.0);
    if (c.a < 1e-4) { result = vec4(0.0); return; }
    vec3 base = to_linear(clamp(c.rgb / c.a, 0.0, 1.0)), color = base;
    if (lit) {
        vec3 p = (place4 * vec4((place - 0.5) * buf, 0.0, 1.0)).xyz;
        vec3 n = normalize(cross(place4[0].xyz, place4[1].xyz)), v = normalize(eye - p), plain, bright;
        if (dot(n, v) < 0.0) n = -n;
        all_light(p, n, n, v, base, metal, 1.0 - 0.9 * shine, shine > 0.0 || metal > 0.0 ? 1.0 : 0.0, plain, bright);
        color = plain + bright;
    }
    result = vec4(clamp(to_screen(max(color + base * lit_up, 0.0)), 0.0, 1.0) * c.a, c.a);
}
"""

# A sheet as the camera sees it, also while it moves.
_FLAT = """
#version 330
in vec2 place;
out vec4 result;
uniform sampler2D first, scene;
uniform vec2 area, dots, size;
uniform mat3 poses[17], back;
uniform int count;
uniform float near;
void main() {
    vec2 at = place * area, dot = area / dots;
    float far = (back * vec3(at, 1.0)).z;
    far = far > 1e-9 ? 1.0 / far : 1e9;
    float gap = texelFetch(scene, ivec2(gl_FragCoord.xy), 0).r - far, step = fwidth(gap);
    float free = step < 0.05 * far ? clamp((gap + 0.05 + far * 2e-4) / max(step, 1e-6) + 0.5, 0.0, 1.0) : float(gap > -0.05 - far * 2e-4);
    vec4 sum = vec4(0.0);
    for (int i = 0; i < count; i++) {
        mat3 b = back;
        if (count > 1) {
            float t = (float(i) + 0.5) / float(count) * 16.0;
            int k = min(int(t), 15);
            mat3 pose = poses[k] + (poses[k + 1] - poses[k]) * (t - float(k));
            if (abs(determinant(pose)) < 1e-9) continue;
            b = inverse(pose);
        }
        vec3 p = b * vec3(at, 1.0);
        if (p.z <= 1e-9 || p.z > 1.0 / near) continue;
        vec2 own = p.xy / p.z, x = (b[0].xy - own * b[0].z) / p.z * dot.x / size, y = (b[1].xy - own * b[1].z) / p.z * dot.y / size;
        own = own / size + 0.5;
        vec2 edge = clamp(min(own, 1.0 - own) / max(sqrt(x * x + y * y), 1e-9) + 0.5, 0.0, 1.0);
        if (edge.x * edge.y > 0.0) sum += textureGrad(first, clamp(own, 0.0, 1.0), x, y) * edge.x * edge.y;
    }
    result = sum / float(count) * free;
}
"""

# How far away the plane of a sheet is, also next to it.
_PLANE = """
#version 330
in vec2 place;
out vec4 result;
uniform vec2 area;
uniform mat3 back;
void main() {
    float far = (back * vec3(place * area, 1.0)).z;
    result = vec4(far > 1e-9 ? 1.0 / far : 1e9);
}
"""

_SETTLE = """
#version 330
in vec2 place;
out vec4 result;
uniform sampler2D first, depths;
void main() {
    if (textureLod(first, place, 0.0).a < 0.5) discard;
    result = vec4(texelFetch(depths, ivec2(gl_FragCoord.xy), 0).r);
}
"""

# Every point becomes a disk, and what is seen somewhere is all disks that reach there.
_FOCUS = """
#version 330
in vec2 place;
out vec4 result;
uniform sampler2D first, depths;
uniform float focus, aperture, most;
uniform vec2 dots;
const int COUNT = 110;
float disk(vec2 at) { float w = textureLod(depths, at, 0.0).r; return min(aperture * abs(1.0 - focus / max(w, 1.0)), most); }
void main() {
    float own = disk(place), room = max(own, 0.0);
    for (int k = 0; k < 8; k++) room = max(room, disk(place + vec2(cos(float(k) * 0.785), sin(float(k) * 0.785)) * room * 1.1 / dots) * 0.98);
    if (room < 0.4) { result = textureLod(first, place, 0.0); return; }
    room += 0.5;
    float level = log2(max(room * 1.7725 / sqrt(float(COUNT)), 1.0));
    vec4 sum = vec4(0.0);
    float all = 0.0;
    for (int k = 0; k < COUNT; k++) {
        float far = sqrt((float(k) + 0.5) / float(COUNT)) * room, a = float(k) * 2.39996323;
        vec2 at = place + vec2(cos(a), sin(a)) * far / dots;
        float r = max(disk(at), 0.5), part = clamp(r - far + 0.5, 0.0, 1.0) / (r * r);
        if (at.x >= 0.0 && at.y >= 0.0 && at.x <= 1.0 && at.y <= 1.0) sum += textureLod(first, at, level) * part;
        else sum += textureLod(first, clamp(at, 0.0, 1.0), level) * part;
        all += part;
    }
    result = all > 0.0 ? sum / all : textureLod(first, place, 0.0);
}
"""

_CAST_SHEET = """
#version 330
out vec2 at;
out float far_away;
uniform mat4 seen;
uniform vec2 buf;
uniform float far;
uniform bool even;
void main() {
    at = vec2(gl_VertexID & 1, gl_VertexID >> 1);
    vec4 p = seen * vec4((at - 0.5) * buf, 0.0, 1.0);
    far_away = p.z;
    gl_Position = vec4(p.xy, even ? p.z / far * 2.0 - 1.0 : (p.z * (far + 1.0) - 2.0 * far) / (far - 1.0), p.w);
}
"""

_CAST_MODEL = _CAST_SHEET.replace("uniform vec2 buf;", "in vec3 spot;").replace(
    "at = vec2(gl_VertexID & 1, gl_VertexID >> 1);", "at = vec2(0.5);").replace("vec4((at - 0.5) * buf, 0.0, 1.0)", "vec4(spot, 1.0)")

# What can be seen through partly lets a part of the pixels through, which soft edges mix again.
_CAST = """
#version 330
in vec2 at;
in float far_away;
out vec4 result;
uniform sampler2D first;
uniform float opacity;
uniform bool even;
float noise(vec2 at) { return fract(52.9829189 * fract(dot(at, vec2(0.06711056, 0.00583715)))); }
void main() {
    float alpha = %s * opacity;
    if (alpha < 0.02 || alpha < 0.98 && alpha <= noise(gl_FragCoord.xy)) discard;
    result = vec4(far_away);
}
"""

_MODEL_VERTEX = """
#version 330
in vec3 spot, normal;
in vec2 at;
out vec3 where, upright;
out vec2 uv;
out float far;
uniform mat4 seen, matrix;
uniform mat3 turn;
uniform vec2 area, ends;
void main() {
    vec4 p = seen * vec4(spot, 1.0);
    where = (matrix * vec4(spot, 1.0)).xyz;
    upright = turn * normal;
    uv = at;
    far = p.w;
    gl_Position = vec4(p.xy / area * 2.0 - p.w, (p.w * (ends.y + ends.x) - 2.0 * ends.x * ends.y) / (ends.y - ends.x), p.w);
}
"""

_MODEL = _HEAD + _LIGHT + """
in vec3 where, upright;
in vec2 uv;
in float far;
out vec4 result;
uniform sampler2D image, surface, bumps, glowing, scene;
uniform ivec4 has;
uniform vec4 base;
uniform vec3 own_glow, eye, glance;
uniform float metal, rough, cut, shine, more_metal, lit_up, clear, fill;
uniform int side;
uniform mat3 camera;

// What a shining surface mirrors: a dark studio with large soft lamps. x to the right, y down, z away.
vec3 studio(vec3 d, float rough) {
    float soft = 0.06 + rough * 0.9, up = -d.y;
    float lamp = smoothstep(0.72 - soft, 0.72 + soft, dot(d, normalize(vec3(-0.55, -0.75, -0.45))));
    float strip = smoothstep(0.10 + soft * 0.8, 0.0, abs(dot(d, normalize(vec3(0.85, 0.1, 0.35))) - 0.82));
    vec3 room = mix(vec3(0.05, 0.05, 0.06), vec3(0.34, 0.36, 0.40), smoothstep(-0.9, 1.0, up));
    return room + vec3(1.5, 1.46, 1.4) * lamp * mix(1.0, 0.45, rough) + vec3(0.7, 0.78, 0.9) * strip * (1.0 - rough);
}

void main() {
    if (texelFetch(scene, ivec2(gl_FragCoord.xy), 0).r < far - 0.05 - far * 2e-4) discard;
    vec4 color = base;
    if (has.x == 1) { vec4 t = texture(image, uv); color *= vec4(to_linear(t.rgb), t.a); }
    if (cut > 0.0) { if (color.a < cut) discard; color.a = 1.0; }
    vec3 v = normalize(eye - where), n = normalize(upright);
    if (side != 0 && (dot(n, v) < 0.0 ? -1 : 1) != side) discard;
    vec3 across = dFdx(where), down = dFdy(where), flat_n = cross(across, down);
    flat_n = dot(flat_n, flat_n) > 0.0 ? normalize(flat_n) : n;
    if (dot(flat_n, v) < 0.0) flat_n = -flat_n;
    if (dot(n, flat_n) < 0.0) n = -n;
    if (has.z == 1) {
        vec2 a = dFdx(uv), b = dFdy(uv);
        vec3 one = cross(down, n), two = cross(n, across);
        vec3 t = one * a.x + two * b.x, s = one * a.y + two * b.y;
        float size = max(dot(t, t), dot(s, s));
        vec3 bump = texture(bumps, uv).xyz * 2.0 - 1.0;
        if (size > 0.0) n = normalize(mat3(t / sqrt(size), s / sqrt(size), n) * bump);
    }
    float m = metal, r = rough;
    if (has.y == 1) { vec4 t = texture(surface, uv); r *= t.g; m *= t.b; }
    m = mix(m, 1.0, more_metal);
    r = shine < 0.5 ? mix(1.0, r, shine * 2.0) : mix(r, 0.03, shine * 2.0 - 1.0);
    vec3 plain, bright;
    all_light(where, n, flat_n, v, color.rgb, m, r, 1.0, plain, bright);
    vec3 f0 = mix(vec3(0.04), color.rgb, m), mirror = camera * reflect(-v, n);
    vec3 edge = f0 + (max(vec3(1.0 - r), f0) - f0) * pow(1.0 - max(dot(n, v), 0.0), 5.0);
    bright += edge * studio(mirror, r) * glance;
    plain += color.rgb * (1.0 - m) * studio(camera * n, 1.0) * fill * glance;
    vec3 glow = own_glow;
    if (has.w == 1) glow *= to_linear(texture(glowing, uv).rgb);
    plain += glow + color.rgb * lit_up;
    float alpha = color.a * (1.0 - clear);
    alpha = clamp(alpha + dot(to_screen(min(bright, 1.0)), vec3(0.33)) * (1.0 - alpha), 0.0, 1.0);
    vec3 all = plain * (color.a * (1.0 - clear) / max(alpha, 1e-4)) + bright / max(alpha, 1e-4);
    all = mix(all, 0.8 + 0.2 * (1.0 - exp(-(all - 0.8) / 0.2)), step(0.8, all));  // bright parts keep their shape
    result = vec4(clamp(to_screen(all), 0.0, 1.0) * alpha, alpha);
}
"""

_FAR_VERTEX = _MODEL_VERTEX.replace("in vec3 spot, normal;\nin vec2 at;", "in vec3 spot;").replace(
    "out vec3 where, upright;\nout vec2 uv;\n", "").replace("    where = (matrix * vec4(spot, 1.0)).xyz;\n    upright = turn * normal;\n    uv = at;\n", "")
_FAR = """
#version 330
in float far;
out vec4 result;
void main() { result = vec4(far); }
"""

_GLOW = _HEAD + """
in vec2 place;
out vec4 result;
uniform sampler2D scene;
uniform vec2 area, middle;
uniform float far, size, power;
uniform vec3 color;
void main() {
    float open = 0.0;
    for (int k = 0; k < 48; k++) {  // as much as is seen of a small disk around it
        float a = float(k) * 2.39996323;
        vec2 at = middle + sqrt((float(k) + 0.5) / 48.0) * size * 0.06 * vec2(cos(a), sin(a));
        open += textureLod(scene, clamp(at / area, 0.0, 1.0), 0.0).r > far ? 1.0 : 0.0;
    }
    float d = length(place * area - middle) / max(size, 1e-3);
    float core = exp(-pow(d / 0.035, 2.0)) * 3.0, ring = 0.045 / (d * d * 14.0 + 0.045), fade = pow(max(1.0 - d, 0.0), 1.5);
    vec3 c = (color + max(color.r, max(color.g, color.b)) * core * 0.4) * (core + ring) * fade * power * open / 48.0;
    c = 1.0 - exp(-max(c, 0.0) * 1.2);
    c += (noise(gl_FragCoord.xy) - 0.5) / 255.0 * step(0.002, c);  // no visible steps in dark colors
    c = max(c, 0.0);
    result = vec4(c, max(c.r, max(c.g, c.b)));
}
"""

# The air itself shines where the light gets through.
_RAYS = _HEAD + _LIGHT + """
in vec2 place;
out vec4 result;
uniform sampler2D scene;
uniform vec2 area, shift;
uniform float zoom, power, reach;
uniform mat3 turn;
uniform vec3 eye;
const int COUNT = 80;
float through(vec3 p) {
    if (l_tile[0] < 0) return 1.0;
    vec3 m = on_map(0, p);
    return m.z <= 0.0 || textureLod(shadows, m.xy, 0.0).r >= m.z - 1.0 ? 1.0 : 0.0;
}
void main() {
    vec3 way = turn * vec3((place * area - shift) / zoom, 1.0);  // one step is one pixel of distance
    float longer = length(way), end = textureLod(scene, place, 0.0).r, sum = 0.0, start = noise(gl_FragCoord.xy);
    way /= longer;
    end *= longer;
    if (l_kind[0] == 2) {
        end = min(end, reach * 3.0);
        for (int k = 0; k < COUNT; k++) sum += through(eye + way * end * (float(k) + start) / float(COUNT));
        sum *= 0.5 / float(COUNT) * end / (reach * 3.0) * (0.25 + 0.75 * pow(max(dot(way, -l_way[0]), 0.0), 4.0));
    } else {
        float near = dot(l_place[0] - eye, way);
        float off = max(length(eye + way * near - l_place[0]), reach * 0.006), room = sqrt(max(reach * reach - off * off, 0.0));
        float a = max(near - room, 1.0) - near, b = min(near + room, end) - near;
        if (b > a && off < reach) {
            float one = atan(a / off), two = atan(b / off);
            for (int k = 0; k < COUNT; k++) {
                float t = off * tan(mix(one, two, (float(k) + start) / float(COUNT)));
                vec3 p = eye + way * (near + t);
                float far = length(vec2(off, t)) / reach, part = pow(max(1.0 - far, 0.0), 1.5);
                if (l_kind[0] == 1) part *= smoothstep(l_more[0].y, l_more[0].z, dot(normalize(p - l_place[0]), l_way[0]));
                if (part > 0.0) sum += part * through(p);
            }
            sum *= (two - one) / off / float(COUNT) * reach * 0.028 * (l_kind[0] == 1 ? 2.0 : 1.0);
        }
    }
    vec3 c = 1.0 - exp(-max(l_color[0], 0.0) * sum * power);
    result = vec4(c, max(c.r, max(c.g, c.b)));
}
"""

_SMOOTH = """
#version 330
in vec2 place;
out vec4 result;
uniform sampler2D first;
uniform vec2 dots;
void main() {
    vec4 sum = vec4(0.0);
    for (int y = -2; y <= 2; y++) for (int x = -2; x <= 2; x++) sum += textureLod(first, place + vec2(x, y) / dots, 0.0);
    result = sum / 25.0;
}
"""

PROGRAMS = {"copy": (None, _COPY), "sheet": (None, _SHEET), "flat": (None, _FLAT), "plane": (None, _PLANE), "settle": (None, _SETTLE),
            "focus": (None, _FOCUS), "glow": (None, _GLOW), "rays": (None, _RAYS), "smooth": (None, _SMOOTH),
            "cast_sheet": (_CAST_SHEET, _CAST % "textureLod(first, at, 0.0).a"), "cast_model": (_CAST_MODEL, _CAST % "1.0"),
            "model": (_MODEL_VERTEX, _MODEL), "far_model": (_FAR_VERTEX, _FAR)}
