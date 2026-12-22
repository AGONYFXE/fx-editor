"""The twitches of AGONY's edits, measured frame by frame: one frame of hard black
and white with bars, then the picture comes in from the side, smeared, and locks
in place three frames later. No random part, they always go the same way."""
from app.effects.model import Key

_F = 1 / 30  # the edits have 30 frames per second
_JUST = 1 / 240  # before a frame, so that this one belongs to it


def _path(center: float, *steps: float) -> tuple[Key, ...]:
    """Where the middle of the picture is, frame by frame, as distance from its place."""
    return tuple(Key(i * _F, center + step) for i, step in enumerate((*steps, 0.0)))


def _snap(strength=1.0, side=1.0, from_frame=0):
    """In from the side, with smear. Mirrored copies fill the edges."""
    still = (0.0,) * from_frame
    across = [step * strength * side for step in (20, 14, 5.5, 0.4)]
    down = [step * strength for step in (-7, -6, -5, -0.9)]
    smear = [step * strength for step in (200, 230, 70, 12)]
    return (("tile", {"mirror": True, "out_w": 300, "out_h": 300, "x": _path(50, *still, *across), "y": _path(50, *still, *down)}),
            ("directional", {"angle": 90 - 18 * side, "amount": _path(0, *still, *smear)}))


def _only(*frames: tuple[int, int]) -> dict:
    """On from one frame until before another."""
    keys = [Key(-_JUST, 100.0, "hold")]
    for first, last in frames:
        keys += [Key(first * _F - (_JUST if first else 0), 0.0, "hold"), Key(last * _F - _JUST, 100.0, "hold")]
    return {"mix": tuple(keys)}


def _flash(inverted: bool, *frames: tuple[int, int]):
    low, high = ("#ffffff", "#000000") if inverted else ("#000000", "#ffffff")
    return (("tint", {"low": low, "high": high, "contrast": 260, "balance": -10 if inverted else 15, **_only(*frames)}),
            ("lines", {"style": "dark" if inverted else "light", "color": "#ffffff", "spacing": 34, "thick": 48,
                       "strength": 45 if inverted else 100, "soft": 10, **_only(*frames)}))


def _tear(strength=1.0, from_frame=0):
    """Rows ripped out sideways, that heal."""
    still = (0.0,) * from_frame
    return tuple(("lines", {"strength": 0, "spacing": spacing, "seed": seed, "rate": 30,
                            "jitter": _path(0, *still, *(step * strength for step in steps))})
                 for spacing, seed, steps in ((90, 3, (420, 300, 90, 20)), (9, 8, (240, 260, 80, 0))))


AGONY = (
    ("Scan Flash", "One frame of hard black and white with bars, then the picture smears in from the right and locks. It flashes. 4 frames",
     *_snap(), *_flash(False, (0, 1))),
    ("Scan Flash Inverted", "The same with a hard negative, from the left. It flashes. 4 frames",
     *_snap(side=-1), *_flash(True, (0, 1))),
    ("Scan Flash Heavy", "Thrown in from far outside, with a short shake after it. It flashes. 0.4 seconds",
     *_snap(1.9), ("shake", {"amount": (Key(0.0, 110.0, "linear", (0.35, 0.25, 0.5, 1.0)), Key(0.4, 0.0)), "speed": 15, "rough": 50,
                             "move_x": 110, "move_y": 70, "turn": 1.5, "zoom": 3, "blur": 110,
                             "size": (Key(0.0, 114.0), Key(0.4, 100.0))}), *_flash(True, (0, 1))),
    ("Smear Snap", "Only the smeared slide into place, no flash. 4 frames", *_snap(0.9)),
    ("Pixel Tear", "Rows of the picture rip out sideways and heal. 4 frames", *_snap(0.35), *_tear()),
    ("Scan Tear", "The flash first, then the rows rip out and heal. It flashes. 5 frames",
     *_snap(0.5), *_tear(0.9, 1), *_flash(False, (0, 1))),
    ("Negative Stutter", "Smears in as a negative, which comes back two more times. It flashes. 0.5 seconds",
     *_snap(1.15), ("invert", {"what": "gray", **_only((0, 2), (5, 7), (13, 15))})),
    ("Slow Float", "The calm drift between the hits. Goes on for the whole clip",
     ("shake", {"amount": 100, "speed": 1.25, "rough": 0, "style": "smooth", "move_x": 45, "move_y": 25, "turn": 0.3, "zoom": 0.6,
                "blur": 30, "size": 106})),
)
