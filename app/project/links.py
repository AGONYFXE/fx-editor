"""Who leads whom among layers, and the numbers that go along a link.

A link is live: nothing is copied, so a change of the leader is seen at once.
There are two kinds:
  free    the layer moves along with its leader, and keeps a position, size,
          rotation and keyframes of its own on top of that
  locked  it is exactly where the leader is; its own numbers stay unused
`motion` turns this into places, `ties` makes and ends links."""
import dataclasses

from app.effects.model import Key
from app.project.model import MOVES, Layer, Project

SIZES = ("scale_x", "scale_y")


def leader_of(project: Project, layer: Layer) -> Layer | None:
    return project.layer(layer.link.layer) if layer.link else None


def chain_of(project: Project, layer: Layer) -> list[Layer]:
    """The layer, its leader, the leader's leader and so on."""
    result = [layer]
    while (leader := leader_of(project, result[-1])) and leader.id not in [one.id for one in result]:
        result.append(leader)
    return result


def led_by(project: Project, layer: Layer) -> list[Layer]:
    return [other for other in project.layers if other.link and other.link.layer == layer.id]


def leads_to(project: Project, layer: Layer | None, wanted: int) -> bool:
    """Does a layer depend on another one, by links or by following targets?"""
    seen, open_ones = set(), [layer]
    while open_ones:
        one = open_ones.pop()
        if not one or one.id in seen:
            continue
        if one.id == wanted:
            return True
        seen.add(one.id)
        open_ones += [project.layer(tie.layer) for tie in (one.link, one.follow) if tie]
    return False


def may_link(project: Project, layer: Layer, leader: Layer) -> bool:
    """Not to itself, and to nothing that depends on it in turn."""
    return layer.has_picture and leader.has_picture and not leads_to(project, leader, layer.id)


def moment_for(layer: Layer, leader: Layer, seconds: float) -> float:
    """The moment of the leader that counts."""
    return leader.start + seconds - layer.start + layer.link.after if layer.link.own_time else seconds


def grow_of(layer: Layer, leader: Layer) -> float:
    """What makes both equally large in the picture, although their files differ."""
    if not layer.link.fit or min(layer.width, layer.height, leader.width, leader.height) < 1:
        return 1.0
    return min(leader.width / layer.width, leader.height / layer.height)


# --- keyframes along a link ---

def to_project(layer: Layer, time: float) -> float:
    """Source time to project time, also beyond the ends of the file."""
    inside = time if layer.endless else min(max(time, 0.0), layer.reach)
    return layer.time_of(inside) + (time - inside) / layer.curve.speed_at(inside)


def to_source(layer: Layer, seconds: float) -> float:
    low, high = layer.extent
    inside = min(max(seconds, low), high)
    time = layer.source_at(inside)
    return time + (seconds - inside) * layer.curve.speed_at(time)


def carried(project: Project, layer: Layer, name: str, seen: tuple[int, ...] = ()) -> tuple[float, list[Key]]:
    """A number that is copied along links, and its keyframes with their times in project time."""
    leader = leader_of(project, layer)
    if not leader or name not in layer.linked_names or leader.id == layer.id or leader.id in seen:
        return getattr(layer, name), [dataclasses.replace(key, time=to_project(layer, key.time))
                                      for key in layer.move_keys(name)]
    value, keys = carried(project, leader, name, (*seen, layer.id))
    grow = grow_of(layer, leader) if name in SIZES else 1.0
    later = moment_for(layer, leader, 0.0)
    low, high = MOVES[name][1:3]
    return min(max(value * grow, low), high), [
        dataclasses.replace(key, time=key.time - later, value=min(max(key.value * grow, low), high)) for key in keys]
