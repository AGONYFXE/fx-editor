"""Makes layers out of files and text."""
import os

from app.engine.stills import text_size
from app.interpolation.plan import even
from app.player.media import MediaInfo, usual_rate
from app.project.comps import everything
from app.project.model import STILL_S, Layer, Project, TextStyle

LARGEST_FIRST = 3840  # a photo of the first layer doesn't make the project larger than this


def adapt_project(project: Project, info: MediaInfo) -> Project:
    """The first picture decides the project's size and the first video its
    frame rate, unless they have been chosen already."""
    standard = Project()
    if project.open:  # a comp has been given its size already
        return project
    pictures = [layer for layer in project.layers if layer.kind in ("video", "image")]
    if not pictures and (project.width, project.height) == (standard.width, standard.height) and info.kind in ("video", "image"):
        scale = min(1.0, LARGEST_FIRST / max(info.width, info.height)) if info.kind == "image" else 1.0
        project = project.with_size(even(round(info.width * scale)), even(round(info.height * scale)))
    if info.kind == "video" and project.rate == standard.rate and not any(layer.kind == "video" for layer in everything(project)):
        project = project.change(rate=min(max(usual_rate(info.rate), 10.0), 240.0))
    return project


def layer_from(info: MediaInfo, project: Project, start: float) -> Layer:
    layer = Layer(id=0, kind=info.kind, name=os.path.basename(info.path), path=info.path,
                  start=project.snap(max(0.0, start)))
    if info.kind == "model":  # its longest side is half as long as the picture is high
        part = min(project.width, project.height) * 0.5 / max(*info.sides, 1e-12)
        width, height, depth = (max(side * part, 0.01) for side in info.sides)
        return layer.change(last=STILL_S, width=max(1, round(width)), height=max(1, round(height)), depth=round(depth, 3), shine=50.0)
    if info.kind != "audio":
        fit = min(project.width / max(info.width, 1), project.height / max(info.height, 1))
        if abs(info.width - project.width) <= 1 and abs(info.height - project.height) <= 1:
            fit = 1.0
        if info.kind == "image":
            fit = min(fit, 1.0)  # a small logo stays small and sharp
        layer = layer.change(width=info.width, height=info.height, scale_x=round(fit * 100, 2),
                             scale_y=round(fit * 100, 2))
    if info.kind == "image":
        return layer.change(last=STILL_S)
    return layer.change(last=info.duration, media_length=info.duration, rate=info.rate,
                        has_sound=info.kind == "audio" or bool(info.audio))


def adjustment_layer(project: Project) -> Layer:
    """As long as everything there is."""
    return Layer(id=0, kind="adjust", name="Adjustment Layer", last=project.duration or STILL_S, width=project.width,
                 height=project.height)


def text_layer(project: Project, start: float) -> Layer:
    style = TextStyle(size=float(max(12, round(min(project.width, project.height) * 0.11))))
    width, height = text_size(style)
    return Layer(id=0, kind="text", name="Text", start=project.snap(start), last=STILL_S, width=width, height=height,
                 text=style)
