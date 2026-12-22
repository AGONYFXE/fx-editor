"""Pre-comps: several layers as one. A comp is a timeline of its own inside the
project, and a layer of the kind "comp" shows it. Several layers can show the
same one, so a change in it is seen everywhere.

`Project.opened` gives the project with another of its timelines on the table;
everything that works on a project works on a comp in the same way."""
import dataclasses

from app.project.model import TINY, Comp, Layer, Project
from app.project.ties import let_go


def comp_of(project: Project, comp_id: int) -> Comp | None:
    if comp_id == project.open:
        return Comp(project.open, project.title, project.width, project.height, project.layers)
    return next((comp for comp in project.comps if comp.id == comp_id), None)


def real_comps(project: Project) -> list[Comp]:
    """All but the main timeline, in the order they were made."""
    ids = sorted({project.open, *(comp.id for comp in project.comps)} - {0})
    return [comp_of(project, i) for i in ids]


def nested(project: Project, seen_only: bool = False) -> list[Layer]:
    """The layers of this timeline and of every comp in it, each once.
    `seen_only`: not what is in hidden comps."""
    result, known, waiting = [], {project.open}, [project]
    while waiting:
        view = waiting.pop()
        result += view.layers
        for layer in view.layers:
            if layer.kind == "comp" and layer.comp not in known and (layer.visible or not seen_only):
                known.add(layer.comp)
                waiting.append(project.opened(layer.comp))
    return result


def everything(project: Project) -> list[Layer]:
    """The layers of all timelines, also of comps that aren't used."""
    return [*project.layers, *(layer for comp in project.comps for layer in comp.layers)]


def on_every_timeline(project: Project, change) -> Project:
    """change(layers) gives the new layers of a timeline."""
    return project.change(layers=tuple(change(project.layers)), comps=tuple(
        dataclasses.replace(comp, layers=tuple(change(comp.layers))) for comp in project.comps))


def holds(project: Project, comp_id: int, wanted: int) -> bool:
    """Is a comp the wanted one, or does it contain it at any depth?"""
    seen, waiting = set(), [comp_id]
    while waiting:
        one = waiting.pop()
        if one == wanted:
            return True
        if one in seen:
            continue
        seen.add(one)
        comp = comp_of(project, one)
        waiting += [layer.comp for layer in comp.layers if layer.kind == "comp"] if comp else []
    return False


def way_to(project: Project, via: dict[int, int]) -> list[tuple[int, int]]:
    """The timelines from the main one to the open one, each with the layer that
    shows it. `via`: the layers they were opened with, as one comp can be in several places."""
    homes: dict[int, list[tuple[int, int]]] = {}
    for comp in [comp_of(project, project.open), *project.comps]:
        for layer in comp.layers:
            if layer.kind == "comp":
                homes.setdefault(layer.comp, []).append((comp.id, layer.id))
    way, place = [], project.open
    while place and place not in [one for one, _ in way]:
        found = homes.get(place, [])
        home = next((pair for pair in found if pair[1] == via.get(place)), found[0] if found else (0, 0))
        way.append((place, home[1]))
        place = home[0]
    return [(0, 0), *reversed(way)]


def _as_long(project: Project, layer: Layer) -> Layer:
    """A comp's layer knows its length, size and name. One that shows it to the end still does."""
    if layer.kind != "comp":
        return layer
    view = project.opened(layer.comp)
    length = max(view.duration, project.frame)
    if layer.remap:  # its keyframes decide what is seen, not how long the comp is
        first, last = layer.first, layer.last
        return _comp_look(project, view, layer, length, first, last)
    last = length if layer.last >= layer.media_length - TINY or layer.last > length else layer.last
    first = layer.first if layer.first < last - TINY else max(0.0, last - project.frame)
    return _comp_look(project, view, layer, length, first, last)


def _comp_look(project: Project, view: Project, layer: Layer, length: float, first: float, last: float) -> Layer:
    return layer.change(media_length=length, first=first, last=last, width=view.width, height=view.height, name=view.title,
                        rate=project.rate, has_sound=any(one.has_sound for one in view.layers))


def fitted(project: Project) -> Project:
    """After any change: the layers of comps as long as these are now."""
    if not project.comps:
        return project
    whole, changed = project, False
    for _ in range(len(project.comps) + 1):  # a comp in a comp in a comp
        again = False
        for comp_id in [0, *(comp.id for comp in real_comps(project))]:
            view = whole.opened(comp_id)
            layers = tuple(_as_long(whole, layer) for layer in view.layers)
            if layers != view.layers:
                whole, again, changed = view.change(layers=layers), True, True
        if not again:
            break
    return whole.opened(project.open) if changed else project


def _new_name(project: Project) -> str:
    names, number = {comp.name for comp in real_comps(project)}, 1
    while f"Comp {number}" in names:
        number += 1
    return f"Comp {number}"


def comp_layer(project: Project, comp: Comp, start: float) -> Layer:
    """Looks exactly like the layers did, if the comp is as large as the project."""
    layer = Layer(id=0, kind="comp", name=comp.name, comp=comp.id, start=project.snap(max(0.0, start)), last=project.frame,
                  media_length=project.frame)
    return _as_long(project, layer)


def precomposed(project: Project, ids, seconds: float) -> tuple[Project, Layer]:
    """Puts layers into a comp of their own and shows that in their place."""
    ids = set(ids)
    inner = tuple(layer for layer in project.layers if layer.id in ids)
    place = next(i for i, layer in enumerate(project.layers) if layer.id in ids)
    begin = min(layer.start for layer in inner)
    # Ties to layers that stay outside end here; what they did stays.
    inner = let_go(project, project.change(layers=inner), seconds).layers
    comp = Comp(project.next_id, _new_name(project), project.width, project.height,
                tuple(layer.change(start=max(0.0, layer.start - begin)) for layer in inner))
    rest = tuple(layer for layer in project.layers if layer.id not in ids)
    project = project.change(layers=rest, next_id=project.next_id + 1,
                             comps=tuple(sorted((*project.comps, comp), key=lambda one: one.id)))
    layer = comp_layer(project, comp, begin).change(start=begin)
    return project.add_layer(layer, min(place, len(rest)))


def renamed(project: Project, comp_id: int, name: str) -> Project:
    view = project.opened(comp_id)
    return fitted(view.change(title=name).opened(project.open))
