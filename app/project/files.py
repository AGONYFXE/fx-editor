"""Saves and opens project files. They are JSON and hold no video, only where
each file is and what was done with it."""
import dataclasses
import json
import os

from PySide6.QtGui import QColor

from app.effects.library import KINDS as EFFECTS
from app.effects.model import EASE_KEYS, MAX_EFFECTS, Effect, Key
from app.effects.shapes import SHAPES as DRAWN, read_shape
from app.project.comps import everything, fitted, holds, on_every_timeline
from app.project.model import (
    BLEND_KEYS, FALLOFFS, FORMS, KINDS, LIGHTS, MAX_TARGETS, MOVES, PAINTS, SHAPES, STEADY_MODES, TEXT_MOVES, TEXT_ORDERS,
    TEXT_PIECES, Camera, Comp, Follow, Layer, Light, Link, Matter, Project, Solid, Steady, Target, TextStyle, Track)
from app.roto.model import BY_HAND, FOLLOWED, TOUCHED, Masks, Roto
from app.roto.store import folder_of, is_id
from app.timeline.curves import good
from app.timeline.speed import MAX_SPEED, MIN_SPEED, Keyframe

EXTENSION = ".vfxproj"
VERSION = 1


class ProjectError(Exception):
    """The message can be shown to the user."""


def _relative(path: str, folder: str) -> str:
    try:
        return os.path.relpath(path, folder)
    except ValueError:  # another drive
        return ""


def to_text(project: Project, file: str) -> str:
    folder = os.path.dirname(os.path.abspath(file))
    project = project.opened(0)
    data = dataclasses.asdict(project)
    for layer in [*data["layers"], *(layer for comp in data["comps"] for layer in comp["layers"])]:
        for target in layer["targets"]:  # thousands of numbers; one line each instead of one line per number
            target["track"] = {key: " ".join(f"{value:.3f}" if key != "times" else f"{value:.6f}" for value in values)
                               for key, values in target["track"].items()}
        if layer["roto"]:
            masks = layer["roto"]["masks"]
            masks["times"] = " ".join(f"{value:.6f}" for value in masks["times"])
            masks["ids"] = " ".join(masks["ids"])
    paths = dict.fromkeys([*project.media, *(layer.path for layer in everything(project) if layer.path)])
    return json.dumps({"type": "video-fx-project", "version": VERSION, "project": data, "masks": folder_of(file).name,
                       "relative": {path: _relative(path, folder) for path in paths}}, indent=1)


def save_project(project: Project, file: str) -> None:
    """Never leaves a half-written file: a failed save keeps the old one."""
    temp = f"{file}.saving"
    try:
        with open(temp, "w", encoding="utf-8") as stream:
            stream.write(to_text(project, file))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, file)
    except OSError:
        try:
            os.remove(temp)
        except OSError:
            pass
        raise


def _build(kind, values: dict):
    """A dataclass from a dictionary. Unknown names are left out and wrong
    types refused, so a damaged file can't cause trouble later."""
    result = {}
    for field in dataclasses.fields(kind):
        if field.name not in values:
            continue
        value = values[field.name]
        if field.type is float and type(value) is int:
            value = float(value)
        if field.type in (int, float, bool, str) and type(value) is not field.type:
            raise ProjectError("The project file is damaged.")
        if field.type is float and not abs(value) < 1e9:  # also refuses NaN
            raise ProjectError("The project file is damaged.")
        result[field.name] = value
    return kind(**result)


def _target(values: dict) -> Target:
    track = Track(*(tuple(float(value) for value in values["track"][key].split()) for key in ("times", "x", "y")))
    target = _build(Target, {**values, "track": track})
    if (not track.times or len({len(track.times), len(track.x), len(track.y)}) > 1
            or not all(abs(value) < 1e9 for line in (track.times, track.x, track.y) for value in line)
            or any(b <= a for a, b in zip(track.times, track.times[1:]))
            or not 1 <= target.half <= target.search <= 1e5):
        raise ProjectError("The project file is damaged.")
    return target


def _roto(values: dict) -> Roto:
    saved = values["masks"]
    masks = Masks(tuple(float(value) for value in saved["times"].split()), tuple(saved["ids"].split()), str(saved["marks"]))
    if (not len(masks.times) == len(masks.ids) == len(masks.marks) or not all(map(is_id, masks.ids))
            or set(masks.marks) - {FOLLOWED, BY_HAND, TOUCHED} or not all(abs(value) < 1e9 for value in masks.times)
            or any(b <= a for a, b in zip(masks.times, masks.times[1:]))):
        raise ProjectError("The project file is damaged.")
    return _build(Roto, {**values, "masks": masks})


def _bend(values: dict) -> dict:
    """A keyframe's numbers, with its handles as the app keeps them."""
    bend = tuple(float(part) for part in values.get("bend", ()))
    if not good(bend):
        raise ProjectError("The project file is damaged.")
    return {**values, "bend": bend}


def _keys(values: list, accepts, shape: str = "") -> tuple[Key, ...]:
    """Keyframes of an effect or of the layer itself."""
    if shape:
        keys = tuple(dataclasses.replace(_build(Key, {**_bend(key), "value": 0.0}), value=read_shape(shape, key["value"])) for key in values)
    else:
        keys = tuple(_build(Key, _bend(key)) for key in values)
    if (not keys or not all(accepts(key.value) and key.ease in EASE_KEYS for key in keys)
            or any(b.time <= a.time for a, b in zip(keys, keys[1:]))):
        raise ProjectError("The project file is damaged.")
    return keys


def _moves(values: list) -> tuple:
    saved = dict(values)
    if set(saved) - set(MOVES):
        raise ProjectError("The project file is damaged.")
    return tuple((name, _keys(saved[name], lambda value, low=low, high=high: low <= value <= high))
                 for name, (_, low, high, *_) in MOVES.items() if name in saved)


def read_effect(values: dict) -> Effect:
    """Settings that a later version of the effect added get their standard."""
    kind = EFFECTS.get(values["kind"])
    if not kind:
        raise ProjectError("This project uses an effect that this version of the app does not have.")
    saved, result = dict(values["values"]), []
    for param in kind.params:
        value = saved.get(param.key, param.default)
        if isinstance(value, list):
            shape = param.kind if param.kind in DRAWN else ""
            value, fine = _keys(value, param.accepts, shape), param.kind == "number" or bool(shape)
        elif isinstance(value, dict):
            value, fine = read_shape(param.kind, value), param.kind in DRAWN
        else:
            value = float(value) if param.kind == "number" and type(value) is int else value
            fine = param.accepts(value)
        if not fine:
            raise ProjectError("The project file is damaged.")
        result.append((param.key, value))
    return _build(Effect, {**values, "values": ()}).change(values=tuple(result))


def _link(values: dict) -> Link:
    rest = tuple(float(value) for value in values.get("rest", ()))
    if rest and (len(rest) != 6 or not all(abs(value) < 1e9 for value in rest)
                 or abs(rest[0] * rest[4] - rest[1] * rest[3]) < 1e-9):
        raise ProjectError("The project file is damaged.")
    rest3 = tuple(float(value) for value in values.get("rest3", ()))
    if rest3 and (len(rest3) != 12 or not all(abs(value) < 1e9 for value in rest3)):
        raise ProjectError("The project file is damaged.")
    return _build(Link, {**values, "rest": rest, "rest3": rest3})


def _colors(*names: str) -> bool:
    return all(QColor(name).isValid() for name in names)


def _in_space(values: dict) -> dict:
    """What layers of 3D space and solids have, checked."""
    solid = _build(Solid, values["solid"]) if values.get("solid") else None
    light = _build(Light, values["light"]) if values.get("light") else None
    camera = _build(Camera, values["camera"]) if values.get("camera") else None
    matter = _build(Matter, values.get("matter") or {})
    if (solid and not (solid.shape in dict(SHAPES) and solid.paint in dict(PAINTS) and _colors(solid.color, solid.second)
                       and 3 <= solid.points <= 60)
            or light and not (light.kind in dict(LIGHTS) and light.falloff in dict(FALLOFFS) and _colors(light.color))
            or matter.color and not _colors(matter.color)
            or any((values["kind"] == kind) != (thing is not None) for kind, thing in (
                ("solid", solid), ("light", light), ("camera", camera)))
            or values["kind"] == "model" and not (values.get("path") or values.get("form") in dict(FORMS))):
        raise ProjectError("The project file is damaged.")
    return {"solid": solid, "light": light, "camera": camera, "matter": matter}


# Earlier versions didn't check the others, so a project may hold anything there.
_CHECKED = [name for name in list(MOVES)[list(MOVES).index("z"):]]


def _layer(values: dict, find) -> Layer:
    text = _build(TextStyle, values["text"]) if values.get("text") else None
    keys = tuple(_build(Keyframe, _bend(key)) for key in values.get("keys", []))
    targets = tuple(_target(target) for target in values.get("targets", []))
    steady = _build(Steady, values.get("steady") or {})
    follow = _build(Follow, values["follow"]) if values.get("follow") else None
    link = _link(values["link"]) if values.get("link") else None
    effects = tuple(read_effect(effect) for effect in values.get("effects", []))
    layer = _build(Layer, {**values, "text": None, "keys": (), "targets": (), "effects": (), "steady": steady,
                           "follow": follow, "link": link, "moves": (), "roto": None, "remap": (), **_in_space(values)}).change(
        remap=_keys(values["remap"], lambda value: 0 <= value < 1e9) if values.get("remap") else (),
        roto=_roto(values["roto"]) if values.get("roto") else None,
        text=text, keys=keys, targets=targets, effects=effects, moves=_moves(values.get("moves", []))).settled()
    speeds = [layer.speed, *(key.speed for key in keys)]
    if (layer.kind not in KINDS or layer.blend not in BLEND_KEYS or layer.last <= layer.first or layer.start < 0
            or not all(MIN_SPEED <= speed <= MAX_SPEED for speed in speeds)
            or any(b.time <= a.time for a, b in zip(keys, keys[1:]))
            or not all(MOVES[name][1] <= getattr(layer, name) <= MOVES[name][2] for name in _CHECKED)
            or steady.mode not in STEADY_MODES or not 0.05 <= steady.smooth <= 60
            or len(targets) > MAX_TARGETS or len({target.id for target in targets}) < len(targets)
            or len(effects) > MAX_EFFECTS or len({effect.id for effect in effects}) < len(effects)
            or (layer.kind == "text") != (text is not None) or (layer.kind == "comp") != (layer.comp > 0)
            or text and not (QColor(text.color).isValid() and QColor(text.outline_color).isValid())
            or text and not (text.appear in dict(TEXT_MOVES) and text.vanish in dict(TEXT_MOVES)
                             and text.piece in dict(TEXT_PIECES) and text.order in dict(TEXT_ORDERS)
                             and 0.01 <= text.appear_s <= 600 and 0.01 <= text.vanish_s <= 600
                             and 0 <= text.overlap <= 100 and 0 <= text.travel <= 1000)
            or layer.kind in ("video", "audio", "comp") and not 0 <= layer.first < layer.last <= layer.reach + 1e-3
            or layer.remap and layer.endless):
        raise ProjectError("The project file is damaged.")
    return layer.change(path=find(layer.path)) if layer.path else layer


def load_project(file: str) -> Project:
    try:
        with open(file, encoding="utf-8") as stream:
            data = json.load(stream)
    except OSError as error:
        raise ProjectError("The project file could not be read.") from error
    except ValueError as error:
        raise ProjectError("This is not a project file, or it is damaged.") from error
    if not isinstance(data, dict) or data.get("type") != "video-fx-project":
        raise ProjectError("This is not a project file.")
    if data.get("version") != VERSION:
        raise ProjectError("This project was made with a newer version of the app.")
    folder = os.path.dirname(os.path.abspath(file))
    try:
        relative = data.get("relative", {})

        def find(path: str) -> str:
            """Beside the project first, so a moved folder still works."""
            beside = os.path.normpath(os.path.join(folder, relative[path])) if relative.get(path) else ""
            return beside if beside and os.path.isfile(beside) else path

        values = data["project"]
        layers = tuple(_layer(layer, find) for layer in values["layers"])
        comps = tuple(_build(Comp, {**comp, "layers": ()}) for comp in values.get("comps", []))
        comps = tuple(dataclasses.replace(comp, layers=tuple(_layer(layer, find) for layer in saved["layers"]))
                      for comp, saved in zip(comps, values.get("comps", [])))
        project = _build(Project, {**values, "layers": (), "media": (), "comps": ()}).change(
            layers=layers, comps=tuple(sorted(comps, key=lambda comp: comp.id)), media=tuple(find(str(path)) for path in values["media"]))
    except ProjectError:
        raise
    except (KeyError, TypeError, AttributeError, ValueError) as error:
        raise ProjectError("The project file is damaged.") from error
    layers, numbers = everything(project), {comp.id for comp in comps}
    ids = [*(layer.id for layer in layers), *(comp.id for comp in comps)]
    if not (2 <= project.width <= 16384 and 2 <= project.height <= 16384 and 1 <= project.rate <= 240
            and len(set(ids)) == len(ids) and project.open == 0 and min(ids, default=1) > 0
            and all(2 <= comp.width <= 16384 and 2 <= comp.height <= 16384 for comp in comps)
            and all(layer.comp in numbers for layer in layers if layer.kind == "comp")
            and not any(holds(project, layer.comp, comp.id) for comp in comps for layer in comp.layers if layer.kind == "comp")):
        raise ProjectError("The project file is damaged.")
    return fitted(project.change(next_id=max([project.next_id, *(i + 1 for i in ids)])))


def masks_folder(file: str) -> str:
    """The one that the project file names."""
    try:
        with open(file, encoding="utf-8") as stream:
            return str(json.load(stream).get("masks", ""))
    except (OSError, ValueError, AttributeError):
        return ""


def missing_files(project: Project) -> list[str]:
    paths = dict.fromkeys([*(layer.path for layer in everything(project) if layer.path), *project.media])
    return [path for path in paths if not os.path.isfile(path)]


def replace_file(project: Project, old: str, new: str) -> Project:
    def swap(path: str) -> str:
        return new if path == old else path
    project = project.change(media=tuple(dict.fromkeys(swap(path) for path in project.media)))
    return on_every_timeline(project, lambda layers: [layer.change(path=swap(layer.path)) for layer in layers])
