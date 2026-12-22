"""Short, hard hits for edits to music. Each begins at the playhead at full
strength: Twitch makes the hit, Shake the impact after it. It fades out, and
"Blend with original" turns it off before and after."""
from app.effects.model import Key

_DROP = (0.12, 0.45, 0.4, 1.0)  # most of it at once, then it settles
_LINGER = (0.35, 0.25, 0.5, 1.0)  # stays strong for a moment first
_FRAME = 1 / 60
_JUST = 1 / 240  # before the frame where it begins, so that this one belongs to it


def _fall(peak: float, long: float, to: float = 0.0, bend=_DROP) -> tuple[Key, ...]:
    return Key(0.0, float(peak), "linear", bend), Key(long, float(to))


def _hits(*hits: tuple[float, float], long: float, to: float = 0.0, left: float = 0.15) -> tuple[Key, ...]:
    """Several: (seconds, strength). In between it falls to a part of the last one."""
    keys = []
    for (time, peak), after in zip(hits, (*hits[1:], None)):
        keys.append(Key(time, float(peak), "linear", _DROP))
        keys.append(Key(after[0] - _FRAME / 2, to + (peak - to) * left) if after else Key(long, float(to)))
    return tuple(keys)


def _later(time: float, calm: float, peak: float, long: float) -> tuple[Key, ...]:
    """Nothing until then."""
    return Key(0.0, float(calm), "hold"), Key(time, float(peak), "linear", _DROP), Key(long, float(calm))


def _steps(*steps: tuple[float, float]) -> tuple[Key, ...]:
    """Jumps from number to number."""
    return tuple(Key(time, float(value), "hold") for time, value in steps)


def _twitch(amount, speed=15, **values) -> tuple[str, dict]:
    """Every chance is used, so that no hit is missing."""
    parts = {f"{part}_on": part == "slide" or any(key == part for key in values) for part in ("slide", "zoom", "light", "color", "blur")}
    return "twitch", {**parts, "amount": amount, "speed": speed, "often": 100, "decay": 35, "spread": 100, "smear": 90, "split": 0,
                      "light_way": "bright", **values}


def _shake(amount, speed=16, **values) -> tuple[str, dict]:
    return "shake", {"amount": amount, "speed": speed, "rough": 60, "move_x": 150, "move_y": 150, "turn": 3, "zoom": 6, "blur": 110,
                     **values}


HARD = (
    ("Slam", "One heavy hit downward that rattles out. 0.6 seconds",
     _twitch(_fall(100, 0.3), 12, slide=340, angle=0, spread=12, light=45),
     _shake(_fall(120, 0.6, bend=_LINGER), size=_fall(128, 0.45, 100))),
    ("Double Tap", "Two hits right after each other. 0.6 seconds",
     _twitch(_hits((0, 90), (0.2, 130), long=0.5), 15, slide=260, split=30),
     _shake(_hits((0, 80), (0.2, 140), long=0.65), size=_hits((0, 114), (0.2, 126), long=0.5, to=100))),
    ("Triple Tap", "Three hits, each harder than the one before. 0.8 seconds",
     _twitch(_hits((0, 60), (0.2, 90), (0.4, 140), long=0.7), 15, slide=260, light=35),
     _shake(_hits((0, 60), (0.2, 90), (0.4, 150), long=0.85), size=_hits((0, 110), (0.2, 118), (0.4, 130), long=0.7, to=100))),
    ("Machine Gun", "Jumps to another place every two frames. 0.7 seconds",
     _twitch(_fall(100, 0.65, bend=_LINGER), 15, slide=320, decay=8, smear=40, split=24),
     _shake(_fall(100, 0.75, bend=_LINGER), 30, style="jerky", move_x=100, move_y=100, blur=30, size=_fall(115, 0.7, 100, _LINGER))),
    ("Earthquake", "Long, heavy rumbling with a hard start. 1.2 seconds",
     _twitch(_fall(100, 0.25), 12, slide=260, blur=14),
     _shake(_fall(150, 1.2, bend=_LINGER), 19, rough=100, move_x=130, move_y=150, turn=4, zoom=7, blur=140,
            size=_fall(125, 1.2, 100, _LINGER))),
    ("Zoom Punch", "Jumps into the picture and shakes back out. 0.6 seconds",
     _twitch(_fall(100, 0.35), 15, slide=90, zoom=45, light=30),
     _shake(_fall(120, 0.6, bend=_LINGER), 17, move_x=80, move_y=80, size=_fall(165, 0.5, 100)),
     ("radial", {"style": "zoom", "amount": _fall(60, 0.3)})),
    ("Whiplash", "Thrown from side to side with long blur. 0.6 seconds",
     _twitch(_fall(100, 0.45, bend=_LINGER), 10, slide=420, angle=90, spread=6, smear=170, split=36),
     _shake(_fall(100, 0.65, bend=_LINGER), 14, move_x=170, move_y=35, turn=3.5, size=_fall(118, 0.6, 100))),
    ("Color Smash", "Hard slides that tear the colors apart. 0.6 seconds",
     _twitch(_fall(100, 0.45), 15, slide=230, split=130, color=35),
     ("split", {"amount": _fall(70, 0.6, bend=_LINGER), "shake": 100, "speed": 20, "smear": 40}),
     _shake(_fall(115, 0.6, bend=_LINGER), size=_fall(120, 0.5, 100))),
    ("Flash Bang", "Overexposed and out of focus for a moment, then shaking. 0.7 seconds",
     _twitch(_fall(100, 0.35), 10, slide=240, light=230, blur=45, decay=60),
     _shake(_fall(130, 0.7, bend=_LINGER), 18, size=_fall(130, 0.5, 100))),
    ("Neck Breaker", "Twists hard around the middle. 0.7 seconds",
     _twitch(_fall(100, 0.3), 12, slide=170, light=25),
     ("lens", {"style": "twirl", "radius": 130, "amount": _hits((0, 48), (0.12, -30), (0.26, 14), long=0.45, left=0)}),
     _shake(_fall(130, 0.7, bend=_LINGER), 13, move_x=80, move_y=80, turn=15, size=_fall(140, 0.6, 100))),
)

WILD = (
    ("Build-Up Slam", "Trembles harder and harder, then hits. The hit comes after 0.5 seconds: begin before the beat",
     _twitch(_later(0.5, 0, 120, 0.85), 12, slide=380, light=70),
     _shake((Key(0.0, 8.0, "linear", (0.6, 0.0, 0.9, 0.5)), Key(0.49, 75.0), Key(0.5, 160.0, "linear", _LINGER), Key(1.2, 0.0)), 22,
            size=(Key(0.0, 100.0, "linear", (0.6, 0.0, 0.9, 0.5)), Key(0.49, 118.0), Key(0.5, 145.0, "linear", _DROP), Key(1.05, 100.0)))),
    ("Negative Strobe", "Frames of the negative between hard jumps. It flashes. 0.6 seconds",
     _twitch(_fall(100, 0.5, bend=_LINGER), 15, slide=250, decay=10, smear=50),
     ("invert", {"what": "gray", "mix": _steps((-_JUST, 100), (0, 0), (1 / 15, 100), (3 / 15, 0), (4 / 15, 100), (6 / 15, 0), (7 / 15, 100))}),
     _shake(_fall(115, 0.65, bend=_LINGER), size=_fall(122, 0.6, 100))),
    ("Shatter Hit", "The picture breaks like glass and snaps back together. 0.7 seconds",
     _twitch(_fall(100, 0.3), 12, slide=220, light=60),
     ("cells", {"size": 260, "push": _fall(170, 0.5, bend=_LINGER), "width": _fall(3, 0.5, bend=_LINGER), "relief": _fall(45, 0.5, bend=_LINGER), "fine": 25, "stretch": 70, "angle": 25}),
     _shake(_fall(130, 0.7, bend=_LINGER), size=_fall(124, 0.55, 100))),
    ("Data Crash", "Blocks jump to other places and the lines tear. 0.6 seconds",
     _twitch(_fall(100, 0.4), 15, slide=200, split=60, decay=10),
     ("mosaic", {"style": "mixed", "size": 320, "filled": 0, "push": _fall(260, 0.5, bend=_LINGER), "share": 45, "swap": 15}),
     ("lines", {"strength": 0, "spacing": 26, "jitter": _fall(90, 0.55, bend=_LINGER), "rate": 20}),
     _shake(_fall(90, 0.6, bend=_LINGER), 24, style="jerky", blur=20, size=_fall(114, 0.55, 100))),
    ("Mirror Jump", "Jumps out to many mirrored pictures and back in. 0.6 seconds",
     ("tile", {"mirror": True, "tile_w": _steps((0, 33.4), (0.1, 50), (0.2, 70), (0.3, 100)),
               "tile_h": _steps((0, 33.4), (0.1, 50), (0.2, 70), (0.3, 100))}),
     _twitch(_hits((0, 70), (0.1, 80), (0.2, 90), (0.3, 130), long=0.5), 10, slide=200, light=35),
     _shake(_hits((0, 70), (0.3, 140), long=0.65, left=0.8), size=_later(0.3, 100, 130, 0.6))),
    ("Heartbeat", "Two deep pulses, like a heart that stops. 0.9 seconds",
     _twitch(_hits((0, 70), (0.25, 110), long=0.6), 8, slide=60, zoom=22, blur=10, decay=60),
     ("lens", {"style": "bulge", "radius": 120, "amount": _hits((0, 26), (0.25, 42), long=0.9, left=0.1)}),
     _shake(_hits((0, 55), (0.25, 95), long=0.9), 12, turn=3, size=_hits((0, 118), (0.25, 132), long=0.9, to=100))),
    ("Liquid Snap", "The picture melts for a moment and snaps into place. 0.7 seconds",
     _twitch(_fall(100, 0.3), 12, slide=200, color=25),
     ("turbulent", {"amount": _fall(230, 0.55, bend=_LINGER), "size": 330, "speed": 9}),
     _shake(_fall(120, 0.7, bend=_LINGER), size=_fall(122, 0.6, 100))),
)


def only_then(effects) -> tuple[tuple[str, dict], ...]:
    """Each works from its first to its last keyframe. The rest of the clip is as if it wasn't there."""
    result = []
    for kind, values in effects:
        times = [key.time for value in values.values() if isinstance(value, tuple) for key in value]
        if not times:  # for the whole clip
            result.append((kind, values))
            continue
        end = max(times)
        result.append((kind, {"mix": _steps((-_JUST, 100), (0, 0), (end, 100)), **values}))
    return tuple(result)
