"""Puts presets on a layer. Like in After Effects, their keyframes begin at the playhead."""
import dataclasses
import math

from app.effects import twitch
from app.effects.library import KINDS
from app.effects.model import Effect
from app.effects.presets import Preset, alike, matching
from app.project.links import to_source
from app.project.model import Layer

_EVOLVING = {"shake": "evolution", "twitch": "evolution", "turbulent": "evolution", "flicker": "phase"}
_SEEDS = 1000
_BEST = 20
_HIT = [i / 60 for i in range(15)]  # the moments that should be strong, in seconds


def placed(preset: Preset, layer: Layer, first_id: int, seconds: float) -> tuple[Effect, ...]:
    """The effects of a preset, beginning at this moment of the project."""
    if not layer.start <= seconds < layer.end:
        seconds = layer.start

    def moved(value):
        if not isinstance(value, tuple):
            return value
        return tuple(dataclasses.replace(key, time=to_source(layer, seconds + key.time)) for key in value)
    result = []
    for effect in preset.made(first_id):
        if preset.since is not None:
            effect = _again(effect, preset, seconds - layer.time_of(0.0))
        elif effect.kind == "twitch" and effect.keys("amount"):  # a short hit: not all seeds have a twitch there
            effect = _hitting(effect, seconds - layer.time_of(0.0))
        result.append(effect.change(values=tuple((name, moved(value)) for name, value in effect.values)))
    return tuple(result)


def _again(effect: Effect, preset: Preset, begin: float) -> Effect:
    """What is random goes the same way as where the user saved it, if keyframes say when that is."""
    name = _EVOLVING.get(effect.kind)
    if not name or not any(isinstance(value, tuple) for _, values in preset.effects for value in values.values()):
        return effect
    speed, value, low = effect.raw("speed"), effect.raw(name), KINDS[effect.kind].param(name).low
    speed = speed[0].value if isinstance(speed, tuple) else speed
    more = (preset.since - begin) * speed * 360

    def moved(number: float) -> float:
        return min(max(number + more, low), -low)
    return effect.with_value(name, tuple(dataclasses.replace(key, value=moved(key.value)) for key in value)
                             if isinstance(value, tuple) else moved(value))


def _hitting(effect: Effect, begin: float) -> Effect:
    """A twitch begins exactly at this moment, with a random seed that makes it and the next ones strong."""
    place = begin * effect.raw("speed")
    effect = effect.with_value("evolution", (math.ceil(place - 1e-6) - place) * 360 + 0.01)
    moments = [(begin + after, {name: effect.at(name, after) for name, _ in effect.values}) for after in _HIT]

    def strength(seed: int, moments, names) -> float:
        return sum(twitch.kick({**v, "seed": seed}, time * v["speed"] + v["evolution"] / 360, name)
                   for time, v in moments for name in names)
    seeds = sorted(range(1, _SEEDS + 1), key=lambda seed: -strength(seed, moments[:1], ("slide",)))[:_BEST]
    return effect.with_value("seed", float(max(seeds, key=lambda seed: strength(seed, moments, ("slide", "zoom", "light")))))


def exchanged(layer: Layer, effect_id: int, preset: Preset, seconds: float) -> tuple[Effect, ...]:
    """All effects of a layer after one of them got another preset. What its
    last preset brought along goes, unless it was changed."""
    effects = list(layer.effects)
    index = next(i for i, effect in enumerate(effects) if effect.id == effect_id)
    first, count, old = index, 1, matching(effects[index])
    if old and len(old.effects) > 1:
        begin = index - old.place
        run = effects[max(0, begin):begin + len(old.effects)] if begin >= 0 else []
        if len(run) == len(old.effects) and all(alike(one, two) for one, two in zip(run, old.made(1))):
            first, count = begin, len(run)
    free = max(effect.id for effect in effects) + 1
    new = list(placed(preset, layer, free, seconds))
    new[preset.place] = new[preset.place].change(id=effect_id, on=effects[index].on)
    return (*effects[:first], *new, *effects[first + count:])
