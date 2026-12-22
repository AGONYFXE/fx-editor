"""Everything of a layer that can have keyframes, seen in one way: its speed,
its own numbers (position, opacity...) and the numbers of its effects. The
graph works with these and doesn't need to know where they are kept."""
from typing import NamedTuple

from app.effects.library import KINDS
from app.effects.model import Key, value_at
from app.effects.shapes import SHAPES
from app.project.model import MOVES, Layer
from app.timeline.speed import MAX_SPEED, MIN_SPEED, Keyframe, clamp_speed

Id = tuple  # ("speed",), ("remap",), ("move", "x") or ("effect", 3, "amount")
SPEED: Id = ("speed",)
REMAP: Id = ("remap",)
# These are drawn with the same scale, so that they can be compared.
_FAMILIES = {"x": "place", "y": "place", "scale_x": "size", "scale_y": "size", "crop_left": "crop", "crop_right": "crop",
             "z": "place", "aim_x": "aim", "aim_y": "aim", "aim_z": "aim", "anchor_x": "anchor", "anchor_y": "anchor",
             "anchor_z": "anchor", "rotation": "turn", "turn_x": "turn", "turn_y": "turn",
             "crop_top": "crop", "crop_bottom": "crop", "mask_feather": "edge", "mask_smooth": "edge", "mask_grow": "edge"}


class Channel(NamedTuple):
    id: Id
    name: str
    low: float
    high: float
    unit: str
    decimals: int
    family: str

    @property
    def shape(self) -> bool:
        """The outline of a mask or a mesh: it has keyframes, but no curve."""
        return self.family in SHAPES

    def text(self, value) -> str:
        if self.shape:
            return str(value)
        return (f"{value:.{self.decimals}f}".rstrip("0").rstrip(".") if self.decimals else f"{value:.0f}") + self.unit


def channels(layer: Layer | None) -> list[Channel]:
    """What has keyframes, in the order of the panels. Speed is always there
    for clips that have one."""
    if not layer:
        return []
    result = [] if layer.endless else [Channel(SPEED, "Speed", MIN_SPEED, MAX_SPEED, "x", 2, "speed")]
    if layer.remap:
        result.append(Channel(REMAP, "Time Remap", 0.0, max(layer.media_length, 0.0), " s", 3, "remap"))
    for name, _ in layer.moves:
        if name in layer.linked_names:
            continue  # they have no effect now
        label, low, high, unit, decimals = MOVES[name]
        if layer.even and name in ("scale_x", "scale_y"):
            if name == "scale_y":
                continue  # it follows
            label = "Scale"
        result.append(Channel(("move", name), label, low, high, unit, decimals, _FAMILIES.get(name, name)))
    for effect in layer.effects:
        kind = KINDS[effect.kind]
        for param in kind.params:
            if effect.keys(param.key):
                result.append(Channel(("effect", effect.id, param.key), f"{kind.name}: {param.name}", param.low, param.high,
                                      param.suffix, param.decimals, param.kind if param.kind in SHAPES else f"{effect.id} {param.key}"))
    return result


def keys_of(layer: Layer, channel: Id) -> tuple[Key, ...]:
    if channel == SPEED:
        return tuple(Key(key.time, key.speed, "hold" if key.hold else "ease" if key.ease else "linear", key.bend)
                     for key in layer.keys) if layer.ramp else ()
    if channel == REMAP:
        return layer.remap
    if channel[0] == "move":
        return layer.move_keys(channel[1])
    effect = next((effect for effect in layer.effects if effect.id == channel[1]), None)
    return effect.keys(channel[2]) if effect else ()


def with_keys(layer: Layer, channel: Id, keys: tuple[Key, ...]) -> Layer:
    """Without any keyframes left, it keeps the value of the last one."""
    old = keys_of(layer, channel)
    if channel == SPEED:
        new = tuple(Keyframe(key.time, clamp_speed(key.value), key.ease == "ease", key.bend, key.ease == "hold")
                    for key in keys)
        return layer.change(keys=new) if new or not old else layer.change(keys=(), speed=clamp_speed(old[-1].value))
    if channel == REMAP:
        return layer.with_remap(keys)
    if channel == ("move", "scale_x") and layer.even:
        return layer.with_scale(keys, None if keys or not old else old[-1].value)
    if channel[0] == "move":
        return layer.with_move(channel[1], keys, None if keys or not old else old[-1].value)
    value = keys or (old[-1].value if old else None)
    return layer if value is None else layer.change(effects=tuple(
        effect.with_value(channel[2], value) if effect.id == channel[1] else effect for effect in layer.effects))


def value_of(layer: Layer, channel: Id, time: float) -> float:
    """At a moment of the original file."""
    if channel == SPEED:
        return layer.curve.speed_at(time)
    return value_at(keys_of(layer, channel), time)
