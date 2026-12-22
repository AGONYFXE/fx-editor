"""Ready-made looks: one or more effects with settings. Everything can be
changed afterward, like with effects that were added one by one."""
from typing import NamedTuple

from app.effects.agony_style import AGONY
from app.effects.hard_twitches import HARD, WILD, only_then
from app.effects.library import KINDS, make
from app.effects.model import Effect, Key


class Preset(NamedTuple):
    group: str
    name: str
    tip: str
    effects: tuple[tuple[str, dict], ...]
    since: float | None = None  # one of the user: how long after the beginning of the file it was made

    def made(self, first_id: int) -> tuple[Effect, ...]:
        return tuple(_with(make(kind, first_id + i), values) for i, (kind, values) in enumerate(self.effects))

    @property
    def place(self) -> int:
        """Which of the effects it is about: the one that the group is named after."""
        return next((i for i, (kind, _) in enumerate(self.effects) if self.group.endswith(KINDS[kind].name)), 0)

    @property
    def kind(self) -> str:
        """The effect that this is a version of, also if it brings others along. Looks belong to none."""
        return self.effects[self.place][0] if len(self.effects) == 1 or self.group != "Looks" else ""


def _with(effect: Effect, values: dict) -> Effect:
    for key, value in values.items():
        number = KINDS[effect.kind].param(key).kind == "number" and not isinstance(value, tuple)
        effect = effect.with_value(key, float(value) if number else value)
    return effect


def _one(group: str, kind: str, name: str, tip: str, **values) -> Preset:
    return Preset(group, name, tip, ((kind, values),))


def _look(name: str, tip: str, *effects) -> Preset:
    return Preset("Looks", name, tip, effects)


def _eased(*keys) -> tuple[Key, ...]:
    """Keyframes with the numbers that After Effects has for them: seconds, value,
    and speed and influence before and after."""
    result = []
    for one, two in zip(keys, (*keys[1:], None)):
        bend = ()
        if two:
            long, high = two[0] - one[0], two[1] - one[1]
            bend = (one[5], one[4] * one[5] * long / high, 1 - two[3], 1 - two[2] * two[3] * long / high)
        result.append(Key(one[0], float(one[1]), "linear", bend))
    return tuple(result)


def _steady(*keys) -> tuple[Key, ...]:
    return tuple(Key(time, float(value)) for time, value in keys)


def _turns(*angles) -> tuple[Key, ...]:
    """Another direction in each of the first frames."""
    return _steady(*((i / 60, angle) for i, angle in enumerate(angles)))


def _agony(number: int, tip: str, *effects) -> Preset:
    """From the After Effects presets AGONY - TWITCH 1 to 5: Twitch, S_Shake,
    S_Flicker, Wave Warp and Warp. Curves and times are the same. The plugin
    doesn't say what its units are, so the lengths are as close as they could be."""
    return Preset("Twitch", f"AGONY Twitch {number}", tip, effects)


def _hit(speed, **values) -> tuple[str, dict]:
    parts = {f"{part}_on": False for part in ("slide", "zoom", "light", "color", "blur")}
    return "twitch", {**parts, "slide_on": True, "speed": speed / 2, "decay": 40, "spread": 0, "smear": 100, "split": 0, **values}


def _sway(part, speed) -> tuple[str, dict]:
    return "shake", {"amount": part * 100, "speed": speed, "rough": 0, "move_x": 192, "move_y": 96, "turn": 0, "zoom": 0, "blur": 0}


def _glint(amount) -> tuple[str, dict]:
    return "flicker", {"amount": amount, "speed": 30, "wave": 29, "wave_speed": 7.2}


_GRADE = {"contrast": 22, "shadows": -25, "low_color": "#0b3038", "low": 45}

PRESETS = (
    _look("Dark Teal", "Nearly black and white, crisp, with dark teal shadows",
          ("detail", {"amount": 110, "clarity": 55, "grain": 4}), ("hsb", {"saturation": -82}),
          ("correct", {"contrast": 28, "shadows": -20, "fade": 0}),
          ("tint", {"low": "#071416", "high": "#fffaf8", "mix": 35}),
          ("glow", {"radius": 120, "threshold": 72, "exposure": 0.35})),
    _look("Dark Teal, Colors Stay", "The same mood, but skin and brick keep their color",
          ("detail", {"amount": 90, "clarity": 45}), ("correct", {**_GRADE, "saturation": -28}),
          ("glow", {"radius": 120, "threshold": 75, "exposure": 0.3})),
    _look("Red Background", "Black and red with scan lines, for the layer behind a cut-out",
          ("tint", {"low": "#050203", "use_mid": True, "mid": "#4e070b", "high": "#ff2a2a", "contrast": 30, "balance": -42}),
          ("lines", {"spacing": 10, "thick": 45, "strength": 60}), ("glow", {"radius": 90, "threshold": 45, "exposure": 0.4})),
    _look("Gray Background", "The same without the red",
          ("tint", {"low": "#040c0e", "high": "#a9b0b0", "contrast": 35, "balance": -42}),
          ("lines", {"spacing": 10, "thick": 45, "strength": 60})),
    _look("Red Cracks", "Cracked red cells with white lines, for the layer behind a cut-out",
          ("cells", {"style": "colors", "size": 150, "one": "#1c0305", "two": "#e0141e", "width": 5, "rough": 80, "fine": 45,
                     "shine": 45, "reach": 18, "relief": 70, "walk": 0.35, "vary": 45}),
          ("split", {"amount": 4, "style": "out"})),
    _look("Flowing Contours", "Flowing white lines on black with red blocks, for the layer behind a cut-out",
          ("contours", {"count": 22, "waves": 70, "light": 50}),
          ("cells", {"style": "colors", "size": 62, "one": "#8c0b10", "two": "#ff2226", "share": 13, "width": 0, "push": 0,
                     "loose": 100, "stretch": 70, "angle": 25, "relief": 30, "swap": 2}),
          ("split", {"amount": 3, "style": "out"}), ("glow", {"radius": 60, "threshold": 60, "exposure": 0.3})),
    _look("White and Red Outline", "White light from one side, red from the other. For cut-outs",
          ("halo", {"radius": 34, "strength": 95, "line": 2.5})),
    _look("Old Screen", "Scan lines, split colors, torn lines and a rolling band",
          ("split", {"amount": 6, "shake": 60}),
          ("lines", {"spacing": 5, "thick": 50, "strength": 45, "jitter": 3, "band": 35, "flicker": 25}),
          ("glow", {"radius": 80, "threshold": 55, "exposure": 0.4}), ("detail", {"amount": 0, "clarity": 0, "grain": 14})),
    _look("Beat Shake", "Shaking and pulsing light for fast parts",
          ("shake", {"amount": 100, "speed": 6, "move_x": 26, "move_y": 18, "turn": 0.8, "zoom": 2, "blur": 80, "size": 104}),
          ("flicker", {"style": "smooth", "amount": 24, "speed": 7})),

    _agony(1, "Slides, flashes, flicker and a bent picture. 0.9 seconds",
           _hit(34, amount=_eased((0, 120, 0, 0, -5340.0122, 0.0115), (52 / 60, 0, 10.892, 1, 0, 0)), slide=72, slide_count=3,
                angle=_turns(153, 126, 20, 89), light_on=True, light_way="bright", light_count=1,
                light=_steady((0, 150), (16 / 60, 50)), blur_on=True, blur_count=1, blur=_steady((0, 5), (16 / 60, 0))),
           _glint(60), _sway(0.44, 4.9),
           ("lens", {"style": "bulge", "radius": 100, "amount": _eased(
               (0, -30, 0, 0, 5.1317, 0.3336), (27 / 60, 7, 0.0468, 0.857, -771.2158, 0.024), (52 / 60, 0, 0, 0.3333, 0, 0))})),
    _agony(2, "Long slides, flicker and fine waves. 0.6 seconds",
           _hit(12, amount=_eased((0, 135, 0, 0, -13044.247, 0.0182), (33 / 60, 0, -1.6226, 0.9596, 0, 0)), slide=232, slide_count=2.3,
                angle=_turns(-102, -71, 24, 168)),
           _glint(86), _sway(0.44, 9.4),
           ("wave", {"pin": 100, "angle": 90, "height": _eased((0, 315, 0, 0, -23426.0546, 0.0333), (18 / 60, 0, -21.4689, 0.9689, 0, 0)),
                     "width": _eased((0, 12.1, 0, 0, 0, 0.3333), (18 / 60, 1, 0, 0.3333, 0, 0))})),
    _agony(3, "Slides with color splits, blur, flashes and a wavy start. 0.7 seconds",
           _hit(26, amount=_eased((0, 135, 0, 0, -10766.2494, 0.0154), (40 / 60, 0, -10.1093, 0.8334, 0, 0)), slide=116, slide_count=3.2,
                angle=_turns(-122, -56, -273, -184), split=58, light_on=True, light_way="bright", light=23, light_count=5,
                blur_on=True, blur=28, blur_count=0.3),
           _sway(0.9, 4.4),
           ("wave", {"style": "noise", "pin": 100, "angle": 0, "width": 70.5, "height": _steady((0, 300), (8 / 60, 0))})),
    _agony(4, "Slides, zooms, flashes and flicker. 0.8 seconds",
           _sway(0.13, 11.2),
           _hit(15, amount=_eased((0, 100, 0, 0, -9715.3171, 0.0125), (48 / 60, 0, -3.1274, 0.7681, 0, 0)), slide=180, slide_count=2.4,
                angle=_turns(35, 67, 8, 55), zoom_on=True, zoom=34, zoom_count=2.9, light_on=True, light_way="bright",
                light=50, light_count=1),
           _glint(60)),
    _agony(5, "Slides with color splits and flashes that calm down and come back. 1 second",
           _hit(37, amount=_eased((0, 96, 0, 0, -8184.0014, 0.0095), (26 / 60, 0, -3.3928, 0.9147, 2.1235, 1),
                                  (63 / 60, 88, 5873.264, 0.0232, 0, 0)), slide=200, slide_count=0.7,
                angle=_turns(107, 192, 249, 247), split=36, light_on=True, light_way="bright", light=79, light_count=1.1),
           _sway(0.18, 9.3)),

    *(Preset("Agony Style", name, tip, only_then(effects)) for name, tip, *effects in AGONY),
    *(Preset("Hard Twitch", name, tip, only_then(effects)) for name, tip, *effects in HARD),
    *(Preset("Wild Twitch", name, tip, only_then(effects)) for name, tip, *effects in WILD),

    _one("Edge Lighting", "edgelight", "White Stroke", "A clean line around the subject", width=8),
    _one("Edge Lighting", "edgelight", "Thick Sticker Stroke", "Wide and round, like a sticker", width=26, smooth=6),
    _one("Edge Lighting", "edgelight", "Soft White Edge", "Bright at the edge, fading out", width=2, feather_out=26, feather_in=3, falloff=60),
    _one("Edge Lighting", "edgelight", "Offset Line", "A thin line with a gap to the subject", width=3, gap=12, smooth=4),
    _one("Edge Lighting", "edgelight", "Line Only", "The subject disappears, its outline stays", width=5, show="edge"),
    _one("Edge Lighting", "edgelight", "Rim Light", "Light on the subject itself, from the upper left", where="in", width=4, feather_in=22,
         blend="add", sided=100),
    _one("Edge Lighting", "edgelight", "Two-Color Rim", "White light from one side, red from the other", where="in", width=3, feather_in=20,
         blend="screen", paint="two", angle=300),
    _one("Edge Lighting", "edgelight", "Neon Glow", "A white line in red light", width=4, glow=110, glow_size=90, glow_paint="color",
         glow_where="both", glow_fall=45),
    _one("Edge Lighting", "edgelight", "Gradient Glow", "Orange, pink and violet light", width=5, paint="across", one="#ffb020", two="#a030ff",
         use_mid=True, mid="#ff3080", glow=120, glow_size=100),
    _one("Edge Lighting", "edgelight", "Running Colors", "A gradient that runs around the subject", width=10, paint="around",
         one="#ff2020", two="#2060ff", grad_speed=0.6, smooth=3),
    _one("Edge Lighting", "edgelight", "Wavy Stroke", "Flowing waves on the far side", width=10, wave=26, wave_size=45, smooth=3),
    _one("Edge Lighting", "edgelight", "Electric", "A jagged, jumping line with glow", width=3, gap=8, where="both", wave=20, wave_kind="jagged",
         wave_on="line", wave_size=60, wave_detail=3, wave_speed=6, glow=110, glow_size=60, glow_paint="color", glow_one="#2080ff", smooth=4),
    _one("Edge Lighting", "edgelight", "Expanding Line", "A line that leaves the subject and fades. 0.7 seconds", width=5, smooth=8,
         gap=(Key(0.0, 0.0, "linear", (0.1, 0.7, 0.4, 1.0)), Key(0.7, 160.0)), strength=(Key(0.0, 100.0), Key(0.7, 0.0))),
    *(_one("Edge Lighting", "edgelight", f"Lightsaber {name}", "A white-hot core in strong, slightly flickering light", width=9, where="both",
           feather_out=4, feather_in=4, smooth=6, glow=170, glow_size=110, glow_fall=52, glow_paint="grad",
           glow_one=near, glow_two=far, flicker=14, speed=16)
      for name, near, far in (("Blue", "#5aa0ff", "#1030ff"), ("Red", "#ff5040", "#ff0a10"), ("Green", "#70ff70", "#08c020"),
                              ("Purple", "#d080ff", "#7a10ff"))),
    _one("Edge Lighting", "edgelight", "Detailed Fire", "Flames with tongues and sparks that rise from the outline", width=3, feather_out=10,
         paint="out", one="#fff0b8", two="#ff8a18", smooth=4, texture="fire", glow=55, glow_size=130, glow_paint="color", glow_one="#ff4a08",
         flicker=25, speed=9),
    _one("Edge Lighting", "edgelight", "Engulfed in Fire", "Larger flames, also in front of the subject", width=3, feather_out=12, paint="out",
         one="#fff0b8", two="#ff8a18", smooth=4, texture="fire", tex_where="both", tex_reach=170, tex_size=110, tex_contrast=125, glow=80, glow_size=200,
         glow_paint="color", glow_one="#ff3a04", flicker=30, speed=9),
    _one("Edge Lighting", "edgelight", "Blue Fire", "Hot gas flames", width=3, feather_out=8, paint="out", one="#f0fbff", two="#40b0ff",
         smooth=4, texture="fire", tex_hot="#e8fbff", tex_warm="#2f8cff", tex_cool="#1a10b0", tex_reach=80, tex_size=55, tex_speed=1.4,
         glow=70, glow_size=120, glow_paint="color", glow_one="#1a50ff", flicker=15),
    _one("Edge Lighting", "edgelight", "Water", "Flowing water with light on it and drops", width=3, feather_out=3, one="#d8f6ff", smooth=6,
         texture="water", tex_hot="#f4fdff", tex_warm="#48b4e6", tex_cool="#0b4f9c", tex_reach=60, tex_size=65, tex_angle=180, tex_speed=0.9),
    _one("Edge Lighting", "edgelight", "Energy", "Threads of lightning around a bright line", width=4, where="both", smooth=5, glow=110, glow_size=80,
         glow_where="both", glow_paint="color", glow_one="#2a6cff", texture="energy", tex_hot="#ffffff", tex_warm="#70b4ff", tex_cool="#1a3cff",
         tex_where="both", tex_reach=32, tex_size=75, flicker=35, speed=14),
    _one("Edge Lighting", "edgelight", "Dark Energy", "Black and violet smoke with a violet edge", width=3, one="#c070ff", smooth=5, glow=70,
         glow_size=90, glow_paint="color", glow_one="#6a10d8", texture="smoke", tex_hot="#7a30c0", tex_warm="#30104c", tex_cool="#08020e",
         tex_reach=130, tex_size=110),
    _one("Edge Lighting", "edgelight", "Smoke", "Pale smoke that rises from the subject", width=0, texture="smoke", tex_hot="#f2f4f6",
         tex_warm="#a8adb2", tex_cool="#5a6068", tex_reach=150, tex_size=120, tex_speed=0.7),
    _one("Edge Lighting", "edgelight", "Subject's Colors", "The line takes the colors that it touches", width=12, paint="own", gain=160, smooth=3),

    _one("Drop Shadow", "shadow", "Soft Shadow", "Falls to the lower right", distance=22, soft=34),
    _one("Drop Shadow", "shadow", "Hard Shadow", "Without softness, like cut paper", distance=18, soft=0, strength=100),
    _one("Drop Shadow", "shadow", "Dark Edge", "All around, so that the subject stands out", distance=0, soft=50, spread=10, strength=80),
    _one("Drop Shadow", "shadow", "Shadow Only", "For a copy of the clip on a layer of its own", distance=30, soft=30, alone=True),

    _one("Motion Tile", "tile", "Hide Edges", "Mirrored copies all around, so that no border shows", out_w=300, out_h=300, mirror=True),
    _one("Motion Tile", "tile", "Copies Around", "The same picture again on all sides", out_w=300, out_h=300),
    _one("Motion Tile", "tile", "Grid 3 x 3", "Nine small pictures", tile_w=33.34, tile_h=33.34),
    _one("Motion Tile", "tile", "Mirror Wall", "Small mirrored pictures", tile_w=50, tile_h=50, mirror=True),
    _one("Motion Tile", "tile", "Shifted Columns", "Every second column is half a picture lower", tile_w=25, tile_h=25, phase=180),

    _one("Jaws", "jaws", "Black Bars", "Straight bars above and below, see-through between them", teeth="color", height=0, done=76),
    _one("Jaws", "jaws", "Black Bars, Left and Right", "See-through between them", teeth="color", height=0, done=60, angle=90),
    _one("Jaws", "jaws", "Black Teeth", "Black spikes, see-through between them", teeth="color", done=70),
    _one("Jaws", "jaws", "Black Blocks", "Black blocks, see-through between them", teeth="color", done=70, style="block", width=200, height=90),
    _one("Jaws", "jaws", "Black Waves", "Black waves, see-through between them", teeth="color", done=70, style="waves", width=400, height=90),
    _one("Jaws", "jaws", "Bars Over This Clip", "Black bars on top, the clip itself between them", teeth="color", middle="picture",
         height=0, done=76),
    _one("Jaws", "jaws", "Black Stripe", "The other way around: a bar in the middle", teeth="color", invert=True, height=0, done=25),

    _one("Cells", "cells", "Broken Glass", "Large shards that shift the picture", size=230, push=55, width=3, relief=35,
         fine=25, stretch=70, angle=25),
    _one("Cells", "cells", "Shattered Screen", "Many small cracks, most of the picture stays whole", style="lines", size=170,
         width=2.5, fine=90, rough=90, shine=25, strength=75),
    _one("Cells", "cells", "Cracked Red", "Glowing white cracks between black and red", style="colors", size=140, width=5,
         rough=80, shine=55, reach=20, relief=60, vary=40, fine=30),
    _one("Cells", "cells", "Lava", "Dark plates that wander over a glowing crack", style="colors", size=170, one="#0c0403",
         two="#2a0a05", width=9, line="#ff7a1a", shine=90, reach=34, soft=70, rough=100, walk=0.6, relief=40),
    _one("Cells", "cells", "Crystals", "The picture made of plain colored stones", style="flat", size=64, width=0, push=0,
         relief=55, vary=18),
    _one("Cells", "cells", "Stained Glass", "Strong colors in thick black lead", style="flat", size=90, width=8, line="#050505",
         strength=100, push=0, relief=25, vary=30, hues=10),
    _one("Cells", "cells", "Drops", "Small lenses, like rain on a window", style="drops", size=70, width=0, push=0, relief=45,
         loose=100, vary=0),
    _one("Cells", "cells", "Dragon Scales", "Regular, curved scales", style="flat", size=74, loose=12, stretch=80, width=4,
         line="#040607", strength=90, push=0, relief=150, vary=25),
    _one("Cells", "cells", "Honeycomb Shield", "Glowing honeycombs that light up by chance", style="lines", size=120, loose=0,
         width=3, line="#49c8ff", shine=70, reach=16, share=45, swap=5, rough=0),
    _one("Cells", "cells", "Topographic", "Contour lines around every point", style="lines", size=330, rings=9, width=3, rough=60,
         strength=85, walk=0.5),
    _one("Cells", "cells", "Splinters", "Long, thin shards that jump", size=210, stretch=22, angle=35, push=110, width=1.5,
         share=55, swap=8),

    _one("Mosaic", "mosaic", "Pixels", "Large, even pixels", size=26),
    _one("Mosaic", "mosaic", "Old Game", "Pixels with few shades", size=14, levels=5, saturation=30),
    _one("Mosaic", "mosaic", "Red Blocks", "Red blocks that appear in the light parts", size=54, aspect=70, share=35, bright=30,
         duo=100, one="#4a060a", two="#ff2428", swap=5, vary=30),
    _one("Mosaic", "mosaic", "Glitch Blocks", "Blocks of mixed sizes that jump to other places", style="mixed", size=260, filled=0,
         push=140, share=30, swap=9),
    _one("Mosaic", "mosaic", "Mixed Blocks", "Large and small blocks next to each other", style="mixed", size=220, gap=2, vary=12),
    _one("Mosaic", "mosaic", "Glass Tiles", "The picture behind raised glass tiles", size=110, filled=0, push=14, relief=90, gap=3,
         rounded=15),
    _one("Mosaic", "mosaic", "Toy Bricks", "Raised bricks in plain colors", style="bricks", size=64, aspect=50, relief=100, gap=2,
         levels=8, saturation=25),
    _one("Mosaic", "mosaic", "Honeycomb", "Raised six-sided tiles", style="hex", size=52, gap=3, relief=60, vary=12),
    _one("Mosaic", "mosaic", "Low Poly", "Triangles in slightly different shades", style="triangles", size=90, vary=25),
    _one("Mosaic", "mosaic", "Diamonds", "Diamonds with thin gaps", style="diamonds", size=60, aspect=150, gap=2, vary=20, relief=35),
    _one("Mosaic", "mosaic", "LED Wall", "Round lamps on black", style="dots", size=16, gap=2, by_light=25, saturation=40),
    _one("Mosaic", "mosaic", "Newspaper", "Black dots on paper, larger where it is dark", style="dots", size=12, angle=30,
         by_light=-90, duo=100, one="#14110d", two="#3a342c", gap_color="#efe9dc"),
    _one("Mosaic", "mosaic", "Night Vision Dots", "Green dots, larger where it is light", style="dots", size=14, by_light=100,
         duo=100, one="#0b3a16", two="#7dff9a"),

    _one("Keying", "key", "Remove Black", "For fire, smoke, sparks and logos on black", what="dark", tolerance=4, soft=25, clean=80),
    _one("Keying", "key", "Remove White", "For logos and drawings on white", what="light", tolerance=4, soft=20, clean=80),
    _one("Keying", "key", "Green Screen", "Then click the eyedropper and the exact green", color="#20b040"),
    _one("Keying", "key", "Blue Screen", "Then click the eyedropper and the exact blue", color="#2050d0"),

    _one("Transitions", "whip", "Whip: Turns", "Sideways, tilted, up and down, then sharp"),
    _one("Transitions", "whip", "Whip: Sideways", "One fast slide", style="once", turn=0, zoom=0, distance=1400),
    _one("Transitions", "whip", "Whip: Upward", "One fast slide up", style="once", angle=0, turn=0, zoom=0, distance=1000),
    _one("Transitions", "whip", "Whip: Spin", "A fast turn", style="once", distance=0, turn=110, zoom=25, length=260,
         end_length=160),
    _one("Transitions", "whip", "Whip: Zoom", "Flies in and out", style="once", distance=0, turn=0, zoom=160, length=230,
         end_length=140),
    _one("Transitions", "whip", "Whip: Bounce", "Slides in and swings past its place", style="once", turn=8, zoom=0, distance=1200,
         length=420, bounce=90),
    _one("Transitions", "flash", "White Flash", "Full white that fades"),
    _one("Transitions", "flash", "Burned Film", "Overexposed, then normal", what="burn", color="#ffb070", length=260),
    _one("Transitions", "flash", "Negative Frame", "One frame as a negative", what="invert", length=33, fade=0),
)
PRESET_GROUPS = tuple(dict.fromkeys(preset.group for preset in PRESETS))


def presets_of(kind: str) -> tuple[Preset, ...]:
    """Those that a card of this effect offers."""
    return tuple(preset for preset in PRESETS if preset.kind == kind and preset.group != "Looks")


def alike(one: Effect, two: Effect) -> bool:
    """The same settings. Keyframes may be at other times and with another speed of the clip."""
    if one.kind != two.kind:
        return False
    loose = any(isinstance(value, tuple) for _, value in two.values)
    return all(_same(dict(one.values)[name], value) or loose and name in ("seed", "evolution") for name, value in two.values)


def _same(one, two) -> bool:
    if not isinstance(one, tuple) or not isinstance(two, tuple):
        return one == two
    if len(one) != len(two) or any((a.value, a.ease, a.bend) != (b.value, b.ease, b.bend) for a, b in zip(one, two)):
        return False
    long = [(keys[-1].time - keys[0].time) or 1.0 for keys in (one, two)]
    return all(abs((a.time - one[0].time) / long[0] - (b.time - two[0].time) / long[1]) < 0.02 for a, b in zip(one, two))


def matching(effect: Effect) -> Preset | None:
    """The one that an effect still looks like."""
    return next((preset for preset in presets_of(effect.kind) if alike(effect, preset.made(1)[preset.place])), None)
