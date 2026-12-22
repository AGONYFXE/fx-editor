"""Draws effects on the graphics card: every layer with effects goes through
them by itself, before it is put on top of the layers below."""
import math
from dataclasses import dataclass, field

import moderngl

from app.effects.cutting import BODIES as CUTTING_BODIES, Cutting, grow as grow_liquify
from app.effects.library import KINDS
from app.effects.model import chance, wobble
from app.effects.outlines import BODIES as OUTLINE_BODIES, Outlines, grow as grow_outline
from app.effects.patterns import (
    BODIES as MORE_BODIES, Patterns, color_of as _color, grow as grow_more, way_of as _way)
from app.effects.rates import KEYS as RATES, extra
from app.effects.shaders import BODIES, HEADER
from app.effects.twitch import PARTS as TWITCHES, kick, slot

_EDGES = {"off": 0, "repeat": 1, "mirror": 2}
_ALL = {**BODIES, **MORE_BODIES, **OUTLINE_BODIES, **CUTTING_BODIES}
_SHUTTER_S = 1 / 30  # motion blur of 100 %


def _half(size: tuple[int, int]) -> tuple[int, int]:
    return tuple(max(1, (n + 1) // 2) for n in size)


@dataclass
class Sheet:
    """What an effect works on."""
    own: tuple[float, float]  # size of the layer
    buf: tuple[float, float]  # the same with a margin for what spills over
    pixels: tuple[int, int]  # size of the picture that is worked on
    ratio: float  # its pixels per pixel of the layer
    time: float  # seconds on the timeline since the beginning of the file
    solid: bool  # a full picture whose edges can be filled, unlike text
    into: float = 0.0  # seconds since the clip began
    left: float = 1e9  # until it ends
    framed: bool = False  # a video with a mask: its subject may touch the borders
    below: bool = False  # an adjustment layer, or a comp that goes on around itself: there can be footage outside
    beyond: tuple[float, float, float, float] = (0.0,) * 4  # how far footage goes on around it: left, top, right, bottom
    tiled: tuple[float, float] | None = None  # half the size of what Motion Tile has filled
    spilled: bool = False  # something has used the margin
    v: dict = field(default_factory=dict)

    def run(self, key: str = "speed", time: float | None = None) -> float:
        """How far something has come that moves with a speed, or the number of
        times for a frequency. Right also while that has keyframes."""
        return (self.time if time is None else time) * self.v[key] + self.v.get("+" + key, 0.0)

    @property
    def room(self) -> tuple[float, float]:
        """Half the size of what there is, around `room_at`."""
        if self.tiled:
            return self.tiled
        if self.below:
            return tuple((self.own[i] + self._gone(i) + self._gone(i + 2)) / 2 for i in (0, 1))
        width, height = self.buf if self.spilled else self.own
        return width / 2, height / 2

    def _gone(self, side: int) -> float:
        return min(self.beyond[side], (self.buf[side % 2] - self.own[side % 2]) / 2)

    @property
    def room_at(self) -> tuple[float, float]:
        if self.tiled or not self.below:
            return 0.0, 0.0
        return tuple((self._gone(i + 2) - self._gone(i)) / 2 for i in (0, 1))

    @property
    def inner(self) -> tuple[float, float]:
        return (self.own[0] / 2, self.own[1] / 2) if self.below else self.room

    @property
    def center(self) -> tuple[float, float]:
        return (self.v["x"] / 100 - 0.5) * self.own[0], (self.v["y"] / 100 - 0.5) * self.own[1]

    @property
    def edges(self) -> int:
        if not self.solid:
            return 0
        return int(self.v["repeat"]) if "repeat" in self.v else _EDGES[self.v["edges"]]


class EffectDrawer(Patterns, Outlines, Cutting):
    """Lives in one OpenGL context."""

    def __init__(self, context: moderngl.Context, vertex: str):
        self._context = context
        self._vertex = vertex
        self._programs: dict[str, tuple[moderngl.Program, moderngl.VertexArray]] = {}
        self._free: list[moderngl.Framebuffer] = []
        self._taken: list[moderngl.Framebuffer] = []
        self._used: set[int] = set()  # since the last tidy()
        self._begin_cutting()

    # --- pictures to draw into ---

    def target(self, size: tuple[int, int]) -> moderngl.Framebuffer:
        size = tuple(size)
        found = next((target for target in self._free if target.size == size), None)
        if found:
            self._free.remove(found)
        else:
            texture = self._context.texture(size, 4, dtype="f2")
            texture.repeat_x = texture.repeat_y = False
            texture.filter = (moderngl.LINEAR, moderngl.LINEAR)
            found = self._context.framebuffer([texture])
        self._taken.append(found)
        self._used.add(id(found))
        return found

    def keep_only(self, *textures: moderngl.Texture) -> None:
        """The others can be used again."""
        wanted = {texture.glo for texture in textures}
        self._free += [t for t in self._taken if t.color_attachments[0].glo not in wanted]
        self._taken = [t for t in self._taken if t.color_attachments[0].glo in wanted]

    def tidy(self) -> None:
        """At the end of a frame. Lets go of what this frame did not need."""
        self.keep_only()
        for target in [t for t in self._free if id(t) not in self._used]:
            self._free.remove(target)
            self._drop(target)
        self._used.clear()
        self._tidy_cutting()

    @staticmethod
    def _drop(target: moderngl.Framebuffer) -> None:
        target.color_attachments[0].release()
        target.release()

    def release(self) -> None:
        self._tidy_cutting(True)
        for target in self._free + self._taken:
            self._drop(target)
        for program, mesh in self._programs.values():
            mesh.release()
            program.release()
        self._free, self._taken, self._programs = [], [], {}

    # --- steps ---

    def _step(self, name: str, sheet: Sheet, first, second=None, into=None, **values) -> moderngl.Texture:
        if name not in self._programs:
            program = self._context.program(vertex_shader=self._vertex, fragment_shader=HEADER + _ALL[name])
            self._programs[name] = program, self._context.vertex_array(program, [])
        program, mesh = self._programs[name]
        size = tuple(into or sheet.pixels)
        values = {"first": 0, "second": 1, "buf": sheet.buf, "room": sheet.room,
                  "room_at": sheet.room_at, "inner": sheet.inner, "edges": 0, "time": sheet.time,
                  "seed": int(sheet.v.get("seed", 0)), "pin": 0.0, "target": size, **values}
        for key, value in values.items():
            if key in program:  # the card leaves out what a step has no use for
                program[key].value = value
        target = self.target(size)
        target.use()
        first.use(0)
        (second or first).use(1)
        mesh.render(moderngl.TRIANGLES, 3)
        return target.color_attachments[0]

    def apply(self, texture: moderngl.Texture, sheet: Sheet, effects: list[tuple[str, dict]]) -> moderngl.Texture:
        """Effects and their settings at this moment, from the first to the last."""
        done = 0
        for number, (kind, values) in enumerate(effects):
            if values["mix"] >= 100 or number < done:
                continue
            if kind == "mask":  # those right after each other work together
                done = next((i for i in range(number, len(effects)) if effects[i][0] != "mask"), len(effects))
                texture = self._masked(sheet, texture, [one for _, one in effects[number:done]])
                self.keep_only(texture)
                continue
            sheet.v = values
            before = texture
            texture = getattr(self, "_" + kind)(sheet, texture)
            if kind == "tile":
                sheet.tiled = tuple(min(sheet.buf[i], sheet.own[i] * values[key] / 100) / 2 for i, key in enumerate(("out_w", "out_h")))
            if sheet.buf != sheet.own and not sheet.below and grow(kind, values, sheet.own, sheet.solid) > 0:
                sheet.spilled = True
            if values["mix"] > 0 and texture is not before:
                texture = self._step("blend", sheet, texture, before, part=values["mix"] / 100)
            self.keep_only(texture)
        return texture

    # --- motion ---

    def _shake(self, s: Sheet, first):
        v, amount = s.v, s.v["amount"] / 100
        seed = int(v["seed"]) * 16

        rates = [v[key] / 100 for key in ("rate_x", "rate_y", "rate_turn", "rate_zoom")]

        def one(number: int, time: float) -> float:
            place = (s.run(time=time) + v["evolution"] / 360) * rates[number]
            if v["style"] == "jerky":
                value = chance(seed + number, math.floor(place))
            elif v["style"] == "wave":
                value = math.sin((place / 2 + number * 0.21) * 2 * math.pi)
            else:
                value = wobble(seed + number, place)
            return value + wobble(seed + 8 + number, place * 2.7) * v["rough"] / 100 * 0.6

        def move(time: float):
            return (one(0, time) * v["move_x"] * amount, one(1, time) * v["move_y"] * amount,
                    math.radians(one(2, time) * v["turn"] * amount),
                    max(0.05, (1 + one(3, time) * v["zoom"] / 100 * amount) * v["size"] / 100))

        span = v["blur"] / 100 * _SHUTTER_S
        moves = [move(s.time + (i / 31 - 0.5) * span) for i in range(32)] if span > 0 else [move(s.time)]
        return self._move(s, first, moves)

    def _move(self, s: Sheet, first, moves, split=(0.0, 0.0), gain=1.0, shift=0.0):
        reach = math.hypot(*s.own) / 2
        ranges = [max(m[i] for m in moves) - min(m[i] for m in moves) for i in range(4)]
        if (ranges[0] + ranges[1] + reach * (ranges[2] + ranges[3])) * s.ratio < 0.3:
            moves = moves[len(moves) // 2:][:1]  # too little to see
        return self._step("move", s, first, edges=s.edges, count=len(moves),
                          moves=moves + [(0.0, 0.0, 0.0, 1.0)] * (32 - len(moves)), split=split, gain=gain, shift=shift)

    def _twitch(self, s: Sheet, first):
        v, seed = s.v, int(s.v["seed"]) * 64
        place = s.run() + v["evolution"] / 360
        kicks = {name: kick(v, place, name) for name in TWITCHES}
        turn = slot(v, place, "slide")
        way = _way(v["angle"] + chance(seed + 32, turn) * v["spread"] * 1.8 + (180 if chance(seed + 33, turn) < 0 else 0))
        slide, split = kicks["slide"] * v["slide"], kicks["split"] * v["split"]
        zoom = 1 + kicks["zoom"] * v["zoom"] / 100
        smear = slide * v["smear"] / 100
        moves = [(way[0] * (slide + smear * (i / 31 - 0.5)), way[1] * (slide + smear * (i / 31 - 0.5)), 0.0, zoom)
                 for i in range(32)]
        light = {"bright": 1.6, "dark": -0.7}.get(v["light_way"])
        if light is None:
            light = 1.6 if chance(seed + 34, slot(v, place, "light")) > -0.3 else -0.7
        gain = 1 + kicks["light"] * v["light"] / 100 * light
        shift = min(1.0, kicks["color"] * v["color"] / 100)
        result = first
        if slide or split or zoom != 1 or gain != 1 or shift:
            result = self._move(s, first, moves, (way[0] * split, way[1] * split), max(0.0, gain), shift)
        blur = kicks["blur"] * v["blur"]
        return self._blurred(s, result, blur, blur, min(1, s.edges))

    def _flicker(self, s: Sheet, first):
        v = s.v
        place = s.run() + v["phase"] / 360
        if v["style"] == "random":
            level = chance(int(v["seed"]) * 16, math.floor(place))
        elif v["style"] == "smooth":
            level = max(-1.0, min(1.0, wobble(int(v["seed"]) * 16, place) * 1.2))
        elif v["style"] == "wave":
            level = math.cos(place * 2 * math.pi)
        else:
            level = 1.0 if (place + 1e-6) % 1 < v["share"] / 100 else -1.0
        way = "bright" if v["what"] == "color" else v["way"]
        level = {"both": level, "dark": (level - 1) / 2, "bright": (level + 1) / 2}[way]
        level = level * v["amount"] / 100 + math.cos(s.run("wave_speed") * 2 * math.pi) * v["wave"] / 100
        return self._step("flicker", s, first, level=level, amount=1.0, color=_color(v["color"]),
                          what=("light", "alpha", "color").index(v["what"]))

    # --- keying ---

    def _key(self, s: Sheet, first):
        v, edges = s.v, int(s.solid)
        shared = {"what": ("color", "dark", "light").index(v["what"]), "color": _color(v["color"]), "invert": v["invert"]}
        stays = self._step("key", s, first, **shared, tolerance=v["tolerance"] / 100, soft=v["soft"] / 100, shade=v["shade"] / 100)
        if abs(v["thin"]) * s.ratio > 0.05:
            stays = self._step("key_thin", s, stays, thin=v["thin"], edges=edges)
        if v["feather"] > 0:
            stays = self._step("key_fade", s, self._blurred(s, stays, v["feather"], v["feather"], edges), stays)
        return self._step("key_cut", s, first, stays, **shared, clean=v["clean"] / 100, spill=v["spill"] / 100,
                          matte=v["view"] == "matte")

    # --- color ---

    def _hsb(self, s: Sheet, first):
        v = s.v
        return self._step("hsb", s, first, range=-1.0 if v["range"] == "all" else float(v["range"]), hue=v["hue"],
                          saturation=v["saturation"] / 100, brightness=v["brightness"] / 100, width=v["width"],
                          soft=v["soft"] / 100, colorize=v["colorize"], c_hue=v["c_hue"],
                          c_saturation=v["c_saturation"] / 100)

    def _correct(self, s: Sheet, first):
        v = s.v
        percent = ("contrast", "highlights", "shadows", "whites", "blacks", "temperature", "tint", "vibrance",
                   "saturation", "low", "mid", "high", "fade")
        return self._step("correct", s, first, exposure=v["exposure"], gamma=v["gamma"],
                          **{key: v[key] / 100 for key in percent},
                          **{key: _color(v[key]) for key in ("low_color", "mid_color", "high_color")})

    # --- distortion ---

    def _tile(self, s: Sheet, first):
        v = s.v
        return self._step("tile", s, first, edges=1, room=(s.own[0] / 2, s.own[1] / 2), room_at=(0.0, 0.0), own=s.own,
                          center=s.center, tile=(v["tile_w"] / 100, v["tile_h"] / 100), whole=(v["out_w"] / 100, v["out_h"] / 100),
                          mirror=v["mirror"], rows=v["rows"], phase=v["phase"] / 360)

    def _turbulent(self, s: Sheet, first):
        v = s.v
        return self._step("turbulent", s, first, edges=s.edges, amount=v["amount"] * v["size"] / 200, size=v["size"],
                          style=("turbulent", "twist", "bulge", "across", "down").index(v["style"]), detail=v["detail"],
                          evolution=s.run() + v["evolution"] / 360, drift=(v["drift_x"], v["drift_y"]),
                          pin=v["pin"] / 100)

    def _wave(self, s: Sheet, first):
        v = s.v
        return self._step("wave", s, first, edges=s.edges, height=v["height"], width=v["width"],
                          style=("sine", "triangle", "square", "saw", "noise", "glitch").index(v["style"]),
                          along=_way(v["angle"]), phase=s.run() + v["phase"] / 360, pin=v["pin"] / 100)

    def _lens(self, s: Sheet, first):
        v = s.v
        return self._step("lens", s, first, edges=s.edges, amount=v["amount"] / 100, center=s.center,
                          style=("lens", "bulge", "twirl", "ripple").index(v["style"]),
                          radius=v["radius"] / 100 * s.own[1], rings=v["rings"], phase=s.run() + v["phase"] / 360,
                          fringe=v["fringe"] / 100, size=v["size"] / 100)

    def _jaws(self, s: Sheet, first):
        v = s.v
        shows = [v["teeth"], v["middle"]][::-1 if v["invert"] else 1]
        if s.below and "color" in shows:
            shows = ["picture" if one == "below" else one for one in shows]  # that is what is below
        if shows == ["picture", "picture"] or v["done"] <= 0 and shows[0] == "picture":
            return first
        (x, y), (nx, ny), (w, h) = s.center, _way(v["angle"]), s.inner
        reach = max(abs((sx * w - x) * nx + (sy * h - y) * ny) for sx in (-1, 1) for sy in (-1, 1))
        reach += v["height"] / 2 + v["soft"] + 4 / s.ratio
        return self._step("jaws", s, first, center=(x, y), across=(nx, ny), open=reach * v["done"] / 100 if v["done"] > 0 else -1e6,
                          shows=tuple(("picture", "below", "color").index(one) for one in shows), color=_color(v["color"]),
                          height=v["height"], width=v["width"], soft=v["soft"], slide=v["slide"],
                          style=("spikes", "robo", "block", "waves").index(v["style"]))

    # --- light ---

    def _bright(self, s: Sheet, first):
        """Only the bright parts, half as large."""
        return self._step("bright", s, first, into=_half(s.pixels), threshold=s.v["threshold"] / 100,
                          smoothness=max(s.v["smooth"] / 100 * 0.5, 0.005))

    def _join(self, s: Sheet, first, light, exposure: float):
        v = s.v
        return self._step("join", s, first, light, margin=(s.buf[0] - s.own[0]) / 2, exposure=exposure,
                          tint=v["tint"] / 100, color=_color(v["color"]),
                          saturation=v.get("saturation", 100) / 100, source=v["source"] / 100,
                          blend=("screen", "add", "lighten").index(v["blend"]))

    def _glow(self, s: Sheet, first):
        """Many sizes of blur on top of each other fall off like real light."""
        v = s.v
        level = self._bright(s, first)
        # A picture that is squeezed while it is blurred has a stretched glow.
        squeeze = 2 ** (v["aspect"] / 100 * 3)
        wanted = [max(4, round(n * k)) for n, k in zip(level.size, (min(1, 1 / squeeze), min(1, squeeze)))]
        while any(have > want for have, want in zip(level.size, wanted)):
            level = self._step("down", s, level, into=[
                max(want, (have + 1) // 2) if have > want else have for have, want in zip(level.size, wanted)])
        levels = [level]
        top = math.log2(max(v["radius"], 2))
        finest = math.log2(s.ratio) - 1  # the level that an octave belongs to, in a smaller preview
        while len(levels) < top + finest + 1 and min(levels[-1].size) > 2:
            levels.append(self._step("down", s, levels[-1], into=_half(levels[-1].size)))
        weights = [[0.0] * 3 for _ in levels]
        for octave in range(1, math.ceil(top) + 1):
            part = 2 ** ((top - octave) * (v["falloff"] / 100 - 0.5) * 1.6) * min(1.0, top - octave + 1)
            place = min(max(0.0, octave + finest), len(levels) - 1)
            for channel, lean in enumerate((1, 0, -1)):
                own = part * 2 ** ((octave / top - 0.5) * lean * v["fringe"] / 100 * 5)
                for index, share in ((math.floor(place), 1 - place % 1), (math.ceil(place), place % 1)):
                    weights[index][channel] += own * share
        totals = [sum(weight[channel] for weight in weights) for channel in range(3)]
        weights = [tuple(value / total for value, total in zip(weight, totals)) for weight in weights]
        light, gain = levels[-1], weights[-1]
        for level, weight in zip(reversed(levels[:-1]), reversed(weights[:-1])):
            light, gain = self._step("up", s, light, level, level.size, gain=gain, weight=weight), (1.0, 1.0, 1.0)
        return self._join(s, first, light, v["exposure"] * 1.5)

    def _rays(self, s: Sheet, first):
        v = s.v
        light = self._bright(s, first)
        reach = -math.log(1 - min(v["length"], 99) / 100)
        for part in (1 / 12, 1 / 144, 1 / 1728):
            light = self._step("rays", s, light, into=light.size, center=s.center, reach=reach, part=part,
                               decay=v["decay"] / 100 * 8)
        if v["shimmer"] > 0:
            light = self._step("shimmer", s, light, into=light.size, center=s.center, amount=v["shimmer"] / 100,
                               detail=v["detail"], time=s.run() + v["evolution"] / 360)
        return self._join(s, first, light, v["exposure"])

    # --- lines and blur ---

    def _edges(self, s: Sheet, first):
        v = s.v
        smooth = self._blurred(s, first, v["clean"], v["clean"], 1)
        return self._step("edges", s, smooth, first, edges=1 if s.solid else 0,
                          style=("lines", "over", "alpha").index(v["style"]), width=v["width"],
                          strength=v["strength"] / 100, threshold=v["threshold"] / 100, soft=v["soft"] / 100,
                          own=v["own"], invert=v["invert"], color=_color(v["color"]), back=_color(v["back"]))

    def _blur(self, s: Sheet, first):
        v = s.v
        return self._blurred(s, first, v["amount"] * (v["ways"] != "down"), v["amount"] * (v["ways"] != "across"),
                             s.edges)

    def _blurred(self, s: Sheet, first, across: float, down: float, edges: int):
        sigmas = [amount / 2 * s.ratio for amount in (across, down)]  # in pixels of the picture
        if max(sigmas) < 0.05:
            return first
        inside = int(bool(edges) and s.buf != s.own and not s.spilled)  # the borders stay sharp
        result = self._step("fill", s, first, edges=1) if inside else first
        # Strong blur is made on a smaller picture, where it looks the same.
        size = list(result.size)
        while any(sigma > 6 and n > 8 for sigma, n in zip(sigmas, size)):
            for i in (0, 1):
                if sigmas[i] > 6 and size[i] > 8:
                    new = (size[i] + 1) // 2
                    sigmas[i] *= new / size[i]
                    size[i] = new
            result = self._step("down", s, result, into=size)
        for i in (0, 1):
            if sigmas[i] >= 0.05:
                way = (1 / size[0], 0.0) if i == 0 else (0.0, 1 / size[1])
                result = self._step("gauss", s, result, into=size, way=way, sigma=sigmas[i], edges=edges)
        return self._step("cut", s, result, edges=inside) if inside or tuple(size) != s.pixels else result

    def _directional(self, s: Sheet, first):
        if s.v["amount"] <= 0:
            return first
        x, y = (part * s.v["amount"] for part in _way(s.v["angle"]))
        result = self._step("streak", s, first, way=(x, y), edges=s.edges)
        return self._step("streak", s, result, way=(x / 24, y / 24), edges=s.edges)

    def _radial(self, s: Sheet, first):
        v = s.v
        if v["amount"] <= 0:
            return first
        amount = math.radians(v["amount"]) if v["style"] == "spin" else v["amount"] / 100
        for part in (1, 1 / 24):
            first = self._step("radial", s, first, center=s.center, amount=amount * part, spin=v["style"] == "spin",
                               clear=v["clear"] / 100 * s.own[1] / 2, edges=s.edges)
        return first


def spread(effects: list[tuple[str, dict]], own: tuple[float, float], solid: bool) -> float:
    """How far all of them together can reach. After a mask there is no full picture any more."""
    result = 0.0
    for kind, values in effects:
        result += grow(kind, values, own, solid)
        solid = solid and not (kind == "mask" and values["mode"] != "none")
    return result


def grow(kind: str, v: dict, own: tuple[float, float], solid: bool) -> float:
    """How far an effect can reach beyond the layer, in pixels of the layer."""
    large = max(own)
    if solid and (v.get("repeat") or v.get("edges", "off") != "off"):
        return 0.0
    more = grow_more(kind, v, own, solid)
    if more is None:
        more = grow_outline(kind, v)
    if more is not None:
        return more
    if kind == "shake":
        return (v["amount"] / 100 * ((v["move_x"] + v["move_y"]) * 1.7
                                     + large * (math.radians(v["turn"]) + v["zoom"] / 100))
                + large * max(0.0, v["size"] / 100 - 1) / 2)
    if kind == "twitch":
        return v["amount"] / 100 * (v["slide"] * (1 + v["smear"] / 200) + v["split"] + v["blur"] * 1.5
                                    + large * v["zoom"] / 200)
    if kind == "tile":
        return max(0.0, own[0] * (v["out_w"] - 100) / 200, own[1] * (v["out_h"] - 100) / 200)
    if kind == "turbulent":
        return abs(v["amount"]) * v["size"] / 200 * 1.5
    if kind == "wave":
        return abs(v["height"])
    if kind == "lens":
        return large * 0.4
    if kind == "liquify":
        return grow_liquify(v, own)
    if kind == "jaws":
        return large if v["slide"] else 0.0
    if kind == "glow":
        return v["radius"] * 2.5 * 2 ** (abs(v["aspect"]) / 100)
    if kind == "rays":
        length = min(v["length"], 95) / 100
        return large * length / (1 - length) / 2 + large * 0.05
    if kind == "blur":
        return v["amount"] * 1.6
    if kind == "directional":
        return v["amount"] * 0.55
    if kind == "radial":
        return large * min(1.0, v["amount"] / 150)
    return 4.0 if kind == "edges" else 0.0


def values_at(layer, seconds: float) -> list[tuple[str, dict]]:
    """The effects of a layer that are on, with their settings at a moment of the project."""
    time, result = layer.source_at(seconds), []
    masks = [effect for effect in layer.effects if effect.kind == "mask"]
    for effect in layer.effects:
        if effect.on:
            values = {param.key: effect.at(param.key, time) for param in KINDS[effect.kind].params}
            values |= {"+" + key: extra(effect.keys(key), layer, seconds, time) for key in RATES if effect.keys(key)}
            values.setdefault("mix", 0.0)
            if effect.kind == "liquify" and values["freeze"] != "none" and int(values["freeze"]) <= len(masks):
                mask = masks[int(values["freeze"]) - 1]
                values["frozen"] = {param.key: mask.at(param.key, time) for param in KINDS["mask"].params}
            if values["mix"] < 100:  # or the clip would go through the graphics card for nothing
                result.append((effect.kind, values))
    return result
