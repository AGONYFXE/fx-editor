"""Ties a layer to another one or to a tracked target, and unties it again.

The rule everywhere: at the moment this is done, the layer stays where it is.
Its own numbers change for that, and its keyframes with them."""
import dataclasses

import numpy as np

from app.effects.model import Key
from app.project import space
from app.project.links import SIZES, carried, chain_of, grow_of, leader_of, moment_for, to_project, to_source
from app.project.model import MOVES, TINY, Layer, Link, Project
from app.project.motion import anchor, followed, linked_part, look, parts_of

PLACES = ("x", "y", "scale_x", "scale_y", "rotation")
SPACES = ("x", "y", "z", "scale_x", "scale_y", "turn_x", "turn_y", "rotation")  # the same in 3D space
_TURNS = ("rotation", "turn_x", "turn_y")
_EXACT = {"x": 0.05, "y": 0.05, "z": 0.05, "scale_x": 0.02, "scale_y": 0.02, "rotation": 0.02, "turn_x": 0.02, "turn_y": 0.02}  # for keyframes made from many frames
_MOST = 4000


def _inside(project: Project, layer: Layer, seconds: float) -> float:
    return min(max(seconds, layer.start), max(layer.start, layer.end - project.frame))


def _leader_frame(project: Project, layer: Layer, link: Link, seconds: float) -> np.ndarray:
    """Where the leader is. One that has no size at that moment counts as 100 %,
    or nothing could be placed on it."""
    leader = project.layer(link.layer)
    moment = moment_for(layer.change(link=link), leader, seconds)
    frame, flipped = look(project, leader, moment)
    if abs(np.linalg.det(frame[:2, :2])) < 1e-6:
        turn = np.radians(leader.at(moment).rotation)
        frame = frame.copy()
        frame[:2, :2] = [[np.cos(turn), -np.sin(turn)], [np.sin(turn), np.cos(turn)]]
        flipped = False
    return frame, flipped


def _rested(project: Project, layer: Layer, link: Link, seconds: float) -> Link:
    """A free link that changes nothing at this moment."""
    part = linked_part(project, *_leader_frame(project, layer, link, seconds), link)
    there = space.place_in_space(project, project.layer(link.layer), moment_for(
        layer.change(link=link), project.layer(link.layer), seconds))
    return dataclasses.replace(link, rest=tuple(float(value) for value in part[:2].flat),
                               rest3=tuple(float(value) for value in space.solid_form(there)[:3].flat))


def _with_numbers(layer: Layer, new: Layer, seconds: float, wanted: dict[str, float], fresh) -> Layer:
    """`new` gets these numbers at a moment. Its keyframes change along, except for
    the names in `fresh`, which lose theirs."""
    now = layer.at(seconds)
    for name, value in wanted.items():
        before, keys = getattr(now, name), layer.move_keys(name)
        if name in fresh:
            new = new.with_move(name, (), round(value, 3))
            continue
        more = (value - before + 180) % 360 - 180 if name in _TURNS else value - before
        if abs(more) < 1e-4:
            continue
        low, high = MOVES[name][1:3]
        if not keys:
            new = new.change(**{name: round(min(max(before + more, low), high), 3)})
        elif name in SIZES and abs(before) > 1e-3:
            new = new.with_move(name, tuple(dataclasses.replace(key, value=min(max(key.value * value / before, low), high))
                                            for key in keys))
        else:
            new = new.with_move(name, tuple(dataclasses.replace(key, value=min(max(key.value + more, low), high)) for key in keys))
    return new.settled()


def stay(project: Project, layer: Layer, new: Layer, seconds: float) -> Layer:
    """`new` is the layer with another link or other target to follow. It comes
    back with numbers that put it where `layer` is at this moment."""
    if new.link and new.link.place or layer.link and layer.link.place and new.follow == layer.follow:
        new = new.change(follow=None)  # only one of them can decide
    if layer.in_space:
        return _stay_in_space(project, layer, new, seconds)
    frame, _ = look(project, layer, seconds)
    middle, form = anchor(project.with_layer(new), new, seconds)
    away = (complex(frame[0, 2], frame[1, 2]) - middle) / form
    turn = np.array([[form.real, -form.imag], [form.imag, form.real]])
    angle, across, down = parts_of(np.linalg.inv(turn) @ frame[:2, :2], layer.at(seconds).scale_x < 0)
    wanted = dict(zip(PLACES, (away.real, away.imag, across * 100, down * 100, angle)))
    return _with_numbers(layer, new, seconds, {name: value for name, value in wanted.items() if name not in new.linked_names},
                         layer.linked_names)


def _stay_in_space(project: Project, layer: Layer, new: Layer, seconds: float) -> Layer:
    changed = project.with_layer(new)
    back = np.linalg.inv(space.solid_form(space.along(changed, new, seconds)))
    own = back @ space.place_in_space(project, layer, seconds)
    if np.allclose(own, space.own_place(changed, new, seconds), atol=1e-3):
        return _with_numbers(layer, new, seconds, {}, ())
    now = layer.at(seconds)
    wanted = space.numbers_with_aim(project, now, own, back @ space.along(project, layer, seconds))
    return _with_numbers(layer, new, seconds, {name: float(value) for name, value in wanted.items() if name not in new.linked_names},
                         layer.linked_names)


def attach(project: Project, layer: Layer, follow, seconds: float) -> Layer:
    """Follows something else, or nothing, from now on."""
    return stay(project, layer, layer.change(follow=follow), seconds)


def change_link(project: Project, layer: Layer, seconds: float, free: bool | None = None, **values) -> Layer:
    """Other choices for a link that is there."""
    seconds = _inside(project, layer, seconds)
    free = bool(layer.link.rest) if free is None else free
    link = dataclasses.replace(layer.link, rest=(), rest3=(), **values)
    return stay(project, layer, layer.change(link=_rested(project, layer, link, seconds) if free else link), seconds)


def link_to(project: Project, layer: Layer, leader: Layer, seconds: float) -> Layer:
    """Moves along with the leader from now on. The choices of a link that is
    there already stay, and so do the layer's own place and keyframes."""
    seconds = _inside(project, layer, seconds)
    apart = layer.start >= leader.end - project.frame / 2 or layer.end <= leader.start + project.frame / 2
    link = dataclasses.replace(layer.link or Link(0), layer=leader.id, own_time=apart, after=0.0, rest=(), rest3=(),
                               fit="text" not in (layer.kind, leader.kind))
    if not layer.link or layer.link.rest:
        link = _rested(project, layer, link, seconds)
    return stay(project, layer, layer.change(link=link), seconds)


def same_place(project: Project, layer: Layer, seconds: float) -> Layer:
    """Onto its leader, with the same size and rotation. It can still be moved
    from there. Text keeps its size."""
    leader, seconds = leader_of(project, layer), _inside(project, layer, seconds)
    link = _rested(project, layer, dataclasses.replace(layer.link, rest=()), seconds)
    if layer.in_space:
        there = space.place_in_space(project, leader, moment_for(layer, leader, seconds))
        found = space.numbers_of(project, layer.at(seconds), there)
        names = [name for on, part in ((link.place, ("x", "y", "z")), (link.turn, _TURNS), (
            link.size and link.fit and layer.kind not in ("camera", "light"), SIZES)) if on for name in part]
        grow = grow_of(layer, leader)
        wanted = {name: float(found[name]) * (grow if name in SIZES else 1.0) for name in names}
        return _with_numbers(layer, stay(project, layer, layer.change(link=link), seconds), seconds, wanted, tuple(wanted))
    frame, flipped = _leader_frame(project, layer, link, seconds)
    angle, across, down = parts_of(frame[:2, :2], flipped)
    grow = grow_of(layer, leader) * 100
    wanted = {"x": frame[0, 2] - project.width / 2, "y": frame[1, 2] - project.height / 2} if link.place else {}
    if link.turn:
        wanted["rotation"] = angle
    if link.size and link.fit:
        wanted |= {"scale_x": across * grow, "scale_y": down * grow}
    return _with_numbers(layer, stay(project, layer, layer.change(link=link), seconds), seconds, wanted, tuple(wanted))


def unlinked(project: Project, layer: Layer, seconds: float) -> Layer:
    """Stays where it is at this moment, with the keyframes of its own."""
    if not leader_of(project, layer):
        return layer.change(link=None)
    return stay(project, layer, layer.change(link=None), _inside(project, layer, seconds))


def _thinned(times: np.ndarray, values: np.ndarray, reach: float) -> list[int]:
    """The moments that are enough to draw the same line."""
    keep, parts = {0, len(times) - 1}, [(0, len(times) - 1)]
    while parts:
        a, b = parts.pop()
        if b - a < 2:
            continue
        away = abs(np.interp(times[a:b + 1], times[[a, b]], values[[a, b]]) - values[a:b + 1])
        worst = int(away.argmax())
        if away[worst] > reach:
            keep.add(a + worst)
            parts += [(a, a + worst), (a + worst, b)]
    return sorted(keep)


def kept(project: Project, layer: Layer, seconds: float) -> Layer:
    """Without its link, but with the movement it had from it as keyframes.
    With speed ramps the curves between two keyframes can differ a little."""
    chain = chain_of(project, layer)
    if len(chain) < 2:
        return layer.change(link=None)
    linked, result = layer.linked_names, layer.change(link=None)
    free = any(one.link and one.link.rest for one in chain) or layer.in_space
    names = SPACES if layer.in_space else PLACES
    for name in linked:
        if free and name in names:
            continue
        value, keys = carried(project, layer, name)
        times = [to_source(layer, key.time) for key in keys]
        keys = [dataclasses.replace(key, time=time) for key, time in zip(keys, times)]
        keys = [key for i, key in enumerate(keys) if not i or key.time > keys[i - 1].time + TINY]
        result = result.with_move(name, tuple(keys), value)
    if not free:
        last = next((one for one in chain if not (one.link and one.link.place)), chain[-1])
        result = result.change(even=True).settled()
        return result.change(follow=last.follow) if layer.link.place else result

    count = min(max(2, round(layer.length / project.frame) + 1), _MOST)
    begin, end = layer.start, max(layer.start, layer.end - project.frame / 4)
    # Every frame, and every keyframe of the whole chain, so that those are met exactly.
    places, later = [], 0.0
    for one, leader in zip(chain, [*chain[1:], None]):
        places += [to_project(one, key.time) - later for name, keys in one.moves if name in names for key in keys]
        later += moment_for(one, leader, 0.0) if leader else 0.0
    moments = np.unique(np.round([*np.linspace(begin, end, count), *(at for at in places if begin < at < end)], 6))
    frames = np.array([(space.place_in_space if layer.in_space else lambda *asked: look(*asked)[0])(
        project, chain[1], moment_for(layer, chain[1], at)) for at in moments])
    if abs(frames - frames[0]).max() < 1e-6:  # it doesn't move, so the layer's own keyframes are enough
        others = {name: getattr(result, name) for name in linked if name not in names}
        moves = {name: result.move_keys(name) for name in others}
        result = unlinked(project, layer, seconds)
        for name, value in others.items():
            result = result.with_move(name, moves[name], value)
        return result
    rows = []
    for at in moments:
        if layer.in_space:
            found = space.numbers_with_aim(project, layer.at(at), space.place_in_space(project, layer, at),
                                           space.along(project, layer, at))
            rows.append(list(found.values()))
            continue
        frame, flipped = look(project, layer, at)
        angle, across, down = parts_of(frame[:2, :2], flipped)
        rows.append((frame[0, 2] - project.width / 2, frame[1, 2] - project.height / 2, across * 100, down * 100, angle))
    lines, times = np.array(rows).T, np.array([layer.source_at(at) for at in moments])
    link = layer.link
    moved = (*zip(PLACES, (link.place, link.place, link.size, link.size, link.turn)),)
    if layer.in_space:
        moved = [(name, True) for name in found]
    for (name, on), line in zip(moved, lines):
        if not on:
            continue
        line = np.clip(np.degrees(np.unwrap(np.radians(line))) if name in _TURNS else line, *MOVES[name][1:3])
        if np.ptp(line) < _EXACT.get(name, 0.05):
            result = result.with_move(name, (), round(float(line[0]), 3))
        else:
            result = result.with_move(name, tuple(
                Key(float(times[i]), float(line[i])) for i in _thinned(times, line, _EXACT.get(name, 0.05))))
    result = result.settled()
    return result.change(follow=None) if link.place else result


def let_go(before: Project, after: Project, seconds: float) -> Project:
    """Layers whose target or leader is gone in `after` go on as they did."""
    for layer in after.layers:
        if layer.link and not leader_of(after, layer):
            old = before.layer(layer.id)
            after = after.with_layer(kept(before, old if old and old.link == layer.link else layer, seconds))
    for layer in after.layers:
        if layer.follow and not followed(after, layer):
            old = before.layer(layer.id)
            after = after.with_layer(attach(before, old, None, seconds) if old and followed(before, old)
                                     else layer.change(follow=None))
    return after
