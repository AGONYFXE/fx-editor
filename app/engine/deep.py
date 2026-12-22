"""What the graphics card has to know about a layer in 3D space at one moment."""
from typing import NamedTuple

import numpy as np

from app.engine.motion_blur import Shutter, deep_trail
from app.project import space
from app.project.model import Layer, Project
from app.project.motion import steady_of
from app.project.space import LightNow, View


class Deep(NamedTuple):
    view: View
    place: np.ndarray  # from its own pixels, counted from its middle, to space
    steady: np.ndarray | None = None  # what stabilizing does to its picture
    trail: tuple[np.ndarray, ...] = ()  # for motion blur: 4 x 4, from its own pixels to the screen
    light: LightNow | None = None  # for a light that is seen itself

    def same(self, other: "Deep | None") -> bool:
        return (other is not None and self.view == other.view and self.light == other.light and np.array_equal(self.place, other.place)
                and (self.steady is other.steady or self.steady is not None and other.steady is not None
                     and np.array_equal(self.steady, other.steady))
                and len(self.trail) == len(other.trail) and all(map(np.array_equal, self.trail, other.trail)))

    @property
    def seen(self) -> np.ndarray:
        return through(self.view.matrix, self.view.zoom, self.view.area) @ self.place


def through(matrix: np.ndarray, zoom: float, area) -> np.ndarray:
    """From space to the screen: x and y in pixels times the distance, and twice the distance."""
    return np.array([[zoom, 0, area[0] / 2, 0], [0, zoom, area[1] / 2, 0], [0, 0, 1.0, 0], [0, 0, 1.0, 0]]) @ matrix


def glows(layer: Layer, seconds: float) -> bool:
    """Can the light itself be seen?"""
    if layer.kind != "light" or layer.light.kind == "ambient":
        return False
    now = layer.at(seconds)
    return (now.flare > 0 and layer.light.kind != "sun" or now.rays > 0) and now.power > 0 and now.opacity > 0


def is_seen(layer: Layer, seconds: float) -> bool:
    """Does it need to be drawn at this moment?"""
    return layer.visible and layer.active(seconds) and (layer.drawn or glows(layer, seconds))


def deep_of(project: Project, layer: Layer, seconds: float, shutter: Shutter, known: list) -> Deep | None:
    """`known`: an empty list, the same for all layers of the timeline at this moment."""
    if not layer.in_space:
        return None
    if not known:
        known.append(space.view_of(project, seconds))
    view, place = known[0], space.place_in_space(project, layer, seconds)
    if layer.kind == "light":
        return Deep(view, place, light=next((one for one in view.lights if one.id == layer.id), None))
    trail = deep_trail(project, layer, seconds, shutter)
    return Deep(view, place, steady_of(layer, seconds), tuple(
        through(*space.camera_matrix(project, at), view.area) @ space.place_in_space(project, layer, at) for at in trail))


def tied(layer: Layer) -> bool:
    """Does its look depend on the other layers in space? They hide each other and throw shadows."""
    return layer.in_space and layer.kind != "adjust"
