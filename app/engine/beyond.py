"""What lies outside of the project's picture. Effects of an adjustment layer
can pull it in, so it has to be drawn as well, as far as there is footage.
Only where that ends, a mirrored or stretched edge is needed."""
import numpy as np

from app.effects.draw import grow
from app.engine.poses import around, fills
from app.project.model import Layer

_FAR = 0.3  # of the longer side of the picture
_FAR_COMP = 0.6  # the same for a comp, whose own effects can move it a lot
_STEP = 32  # pixels, so that the size is not always new
_MOST = 34_000_000  # pixels


def reach_of(effects, area) -> float:
    """How far the effects of an adjustment layer can pull something in, in pixels of the project."""
    reach = sum(max(0.0, grow(kind, values, area, False)) for kind, values in effects if values["mix"] < 100)
    return min(reach, _FAR * max(area))


def footage(layer: Layer, pose, own, effects, area, reach: float, full: bool = False,
            more=(0.0, 0.0, 0.0, 0.0)) -> np.ndarray | None:
    """How much further than the picture a layer goes, to the left, top, right and
    bottom: the largest part without gaps. None if it doesn't even fill the picture.
    `full`: a comp without anything transparent. `more`: how far it goes on around itself."""
    if layer.opacity < 100 or layer.blend != "normal" or layer.kind not in ("video", "image") and not full \
            and not (layer.even_fill and layer.edge_soft <= 0) or any(kind == "mask" and values["mode"] != "none" for kind, values in effects):
        return None
    low = np.array([-own[0], -own[1]]) / 2
    high = -low
    crop = np.array([(layer.crop_left, layer.crop_top), (layer.crop_right, layer.crop_bottom)]) / 100
    low, high = low + crop[0] * own, high - crop[1] * own
    tiles = [values for kind, values in effects if kind == "tile" and values["mix"] <= 0]
    for values in tiles:
        more = np.array([values["out_w"], values["out_h"]]) / 100
        low, high = low * more, high * more
    if not tiles:
        low, high = low - more[:2], high + more[2:]
    frames = [pose.frame] if pose.picture is pose.frame else [pose.frame, pose.picture]
    backs = [(np.linalg.inv(frame), 0.5 / np.hypot(*frame[:2, :2])) for frame in frames]

    def inside(sides, slack: float = 1.0) -> bool:
        corners = around(area, sides)
        # In 3D space what is far away lies closer together, and may lie behind the camera.
        return all((way[2] > 0).all() and ((places := way[:2] / way[2]) >= low[:, None] + edge[:, None] * slack).all() and (places <= high[:, None] - edge[:, None] * slack).all()
                   for way, edge in ((back @ corners, edge) for back, edge in backs))

    def furthest(make) -> np.ndarray:
        best, worst = 0.0, 1.0
        if inside(make(1.0)):
            return make(1.0)
        for _ in range(12):
            half = (best + worst) / 2
            best, worst = (half, worst) if inside(make(half)) else (best, half)
        return make(best)
    if not inside(np.zeros(4), -3.0):  # exactly as large is enough, also if a pixel and a half is missing
        return None
    sides = furthest(lambda part: np.full(4, reach * part))
    for side in range(4):
        step = np.eye(4)[side] * (reach - sides[side])
        sides = furthest(lambda part, base=sides, step=step: base + step * part)
    return sides


def largest(found, area) -> np.ndarray:
    return max(found, key=lambda one: float((area[0] + one[0] + one[2]) * (area[1] + one[1] + one[3])), default=np.zeros(4))


def goes_on(item, pose, own, area) -> bool:
    """Comps that fill the picture don't end at their borders. A smaller one is a picture in the picture and does."""
    layer = item.layer
    return (not item.deep and item.inside is not None and item.mask is None and pose.picture is pose.frame and fills(pose, own, area)
            and max(layer.crop_left, layer.crop_top, layer.crop_right, layer.crop_bottom) <= 0)


def wanted(item, pose, effects, own, area, outer: float) -> np.ndarray:
    """How much more of a comp is needed, across and down, in its own pixels. `outer`:
    how far around the picture something is needed."""
    corners = around(area, (outer,) * 4)
    out = np.max([abs((np.linalg.inv(frame) @ corners)[:2]).max(1) for frame in (pose.frame, *item.trail)], axis=0)
    reach = sum(max(0.0, grow(kind, values, own, False)) for kind, values in effects if values["mix"] < 100)
    need = np.maximum(out - np.array(own) / 2, 0.0) + reach
    return np.minimum(need, _FAR_COMP * max(own)) if need.max() > 1.6 else np.zeros(2)


def padding(sides: list[np.ndarray], size, area) -> tuple[int, int]:
    """Pixels to add left and right, and above and below."""
    most = np.max(sides, axis=0) if sides else np.zeros(4)
    wanted = [max(most[i], most[i + 2]) * size[i] / area[i] for i in (0, 1)]
    if max(wanted) < 0.5:
        return 0, 0
    pads = [int(np.ceil(one / _STEP)) * _STEP if one > 0 else 0 for one in wanted]
    while any(pads) and (size[0] + 2 * pads[0]) * (size[1] + 2 * pads[1]) > max(_MOST, size[0] * size[1]):
        pads = [max(0, pad - _STEP) for pad in pads]
    return tuple(pads)
