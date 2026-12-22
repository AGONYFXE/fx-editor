"""Everything that the Add menu and the Add tab can make, and how it starts out."""
from typing import NamedTuple

from app.project.model import STILL_S, Camera, Layer, Light, Matter, Project, Solid
from app.project.space import standard_zoom

RED, DARK = "#e02433", "#1d1d22"


class Thing(NamedTuple):
    key: str
    name: str
    icon: str
    tip: str


TOOLS = (
    Thing("adjust", "Adjustment Layer", "adjust",
          "Its effects change everything below it.\nAlso works as a null object: link other layers to it and they move along"),
    Thing("text", "Text", "text", "A new text. Type it in the Inspector"),
    Thing("precompose", "Pre-compose Selected", "comp", "The selected layers become one, which can be opened again"))
SOLIDS = (
    Thing("full", "Full Frame", "solid_full", "One color behind or over everything"),
    Thing("circle", "Circle", "solid_circle", "A circle. Invert in the Inspector makes it a round hole"),
    Thing("box", "Rectangle", "solid_box", "A rectangle"),
    Thing("rounded", "Rounded Rectangle", "solid_rounded", "A rectangle with round corners"),
    Thing("triangle", "Triangle", "solid_triangle", "A triangle, or any other polygon"),
    Thing("star", "Star", "solid_star", "A star with as many tips as you want"),
    Thing("ring", "Ring", "solid_ring", "A circle with a hole"),
    Thing("line", "Line", "solid_line", "A line, as thick as you want"),
    Thing("gradient", "Gradient", "solid_gradient", "Two colors that fade into each other, over the whole picture"))
SPACE = (
    Thing("light", "Light Source", "light", "Lights models and all layers with the 3D box ticked, with shadows, glow and rays"),
    Thing("camera", "Camera", "camera", "Moves through all layers with the 3D box ticked"),
    Thing("cube", "Cube", "cube", "A 3D cube"), Thing("sphere", "Sphere", "sphere", "A 3D ball"),
    Thing("cylinder", "Cylinder", "cylinder", "A 3D cylinder"), Thing("plane", "Plane", "plane", "A flat 3D floor"))
WHOLE = ("adjust", "full", "gradient", "light", "camera")  # as long as everything there is


def _solid(project: Project, thing: Thing) -> Layer:
    size = round(min(project.width, project.height) * 0.4)
    width, height, solid, more = size, size, Solid(color=RED), {}
    if thing.key in ("full", "gradient"):
        width, height, solid = project.width, project.height, Solid(color=DARK)
        if thing.key == "gradient":
            solid = Solid(paint="linear", color=RED, second="#170505")
    elif thing.key in ("box", "rounded"):
        width, solid = round(size * 1.6), Solid("box", color=RED)
        more = {"round": 30.0} if thing.key == "rounded" else {}
    elif thing.key == "triangle":
        width, height, solid = round(size * 1.1547), size, Solid("polygon", color=RED)
    elif thing.key == "star":
        solid, more = Solid("star", color=RED, points=5), {"inner": 45.0}
    elif thing.key == "ring":
        solid, more = Solid("ring", color=RED), {"inner": 75.0}
    elif thing.key == "line":
        width, height, solid = round(size * 1.8), max(4, round(size * 0.02)), Solid("line", color=RED)
        more = {"round": 100.0}
    else:
        solid = Solid("circle", color=RED)
    return Layer(id=0, kind="solid", name=thing.name, last=STILL_S, width=width, height=height, solid=solid).change(**more)


def _space(project: Project, thing: Thing) -> Layer:
    size, zoom = min(project.width, project.height), round(standard_zoom(project), 1)
    if thing.key == "camera":  # everything looks as before
        return Layer(id=0, kind="camera", name="Camera", width=200, height=200, camera=Camera(), z=-zoom, cam_zoom=zoom, focus=zoom,
                     aperture=round(size * 0.03, 1))
    if thing.key == "light":  # at the top left in front of everything, where it can be seen and taken hold of
        near = 1 - size * 0.5 / zoom
        return Layer(id=0, kind="light", name="Light", width=200, height=200, light=Light(), x=float(round(-project.width * 0.3 * near)),
                     y=float(round(-project.height * 0.32 * near)), z=float(round(-size * 0.5)), range=float(size * 2), shade_soft=round(size * 0.05, 1), flare_size=float(round(size * 0.5)),
                     rays_size=float(round(size * 1.4)))
    side = round(size * 0.35)
    layer = Layer(id=0, kind="model", name=thing.name, last=STILL_S, form=thing.key, width=side, height=side, depth=float(side), shine=50.0,
                  matter=Matter(color="#c9c4c0"), turn_x=20.0, turn_y=30.0)
    if thing.key == "plane":
        return layer.change(width=side * 3, height=side * 3, depth=side * 3.0, turn_y=0.0)
    return layer.change(turn_y=0.0) if thing.key == "cylinder" else layer


def thing_of(key: str) -> Thing | None:
    return next((thing for thing in (*TOOLS, *SOLIDS, *SPACE) if thing.key == key), None)


def make_thing(project: Project, key: str, start: float) -> Layer:
    """A solid, camera, light or simple model."""
    thing = thing_of(key)
    layer = _solid(project, thing) if thing in SOLIDS else _space(project, thing)
    if key in WHOLE:
        return layer.change(last=project.duration or STILL_S)
    return layer.change(start=project.snap(max(0.0, start)))


def has_space(project: Project) -> bool:
    """Is there anything that a camera or light could change?"""
    return any(layer.in_space and layer.drawn for layer in project.layers)
