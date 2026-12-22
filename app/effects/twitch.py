"""When a twitch happens, and how strong it is. Only the settings, the random
seed and the time decide, so that an export looks like the preview."""
import math

from app.effects.model import chance

# Each has its own luck: what can happen, and the part of the settings it belongs to
PARTS = {"slide": "slide", "split": "slide", "zoom": "zoom", "light": "light", "color": "color", "blur": "blur"}


def slot(v: dict, place: float, part: str) -> int:
    """The number of the chance that it is at. `place` counts the chances at the top frequency."""
    return math.floor(place * v[part + "_rate"] / 100)


def kick(v: dict, place: float, name: str) -> float:
    """How strongly something takes part at this moment, often 0."""
    part, number = PARTS[name], list(PARTS).index(name)
    if not v[part + "_on"]:
        return 0.0
    seed, here, rate = int(v["seed"]) * 64, slot(v, place, part), v[part + "_rate"] / 100
    share = v["often"] / 100
    if v[part + "_count"] > 0:  # so many per second
        share = v[part + "_count"] / max(v["speed"] * rate, 1e-6)
    if (chance(seed + number, here) + 1) / 2 >= share:
        return 0.0
    gone = place * rate - here
    level = (1 - gone) ** (v["decay"] / 100 * 6)
    if v["ease_in"] > 0:
        level *= min(1.0, gone / (v["ease_in"] / 200))
    return (0.4 + 0.6 * abs(chance(seed + 16 + number, here))) * level * max(0.0, v["amount"]) / 100
