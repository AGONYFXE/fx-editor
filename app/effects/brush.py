"""What the tools of Liquify do to its mesh. One dab changes what is under the
brush; a stroke is many of them.

A mesh says where each place gets its picture from. So a tool that moves the
picture to the right makes places look further to the left."""
import math

import cv2
import numpy as np

TOOLS = (("warp", "Warp", "Pushes the picture along with the brush"),
         ("turbulence", "Turbulence", "Mixes it up, like flames or clouds"),
         ("twirl", "Twirl Clockwise", "Turns what is under the brush. Alt: the other way"),
         ("twirl_back", "Twirl Counterclockwise", "Turns what is under the brush. Alt: the other way"),
         ("pucker", "Pucker", "Pulls everything to the middle of the brush. Alt: Bloat"),
         ("bloat", "Bloat", "Pushes everything away from the middle of the brush. Alt: Pucker"),
         ("shift", "Shift Pixels", "Moves the picture sideways to the stroke: upward to the left, downward to the right. Alt: the other way"),
         ("reflect", "Reflection", "Mirrors what lies on the left of the stroke onto its right. Alt: the other way"),
         ("clone", "Clone", "Copies the distortion of another place. Alt + click there first"),
         ("restore", "Reconstruction", "Takes the distortion back"))
STEADY = {"turbulence", "twirl", "twirl_back", "pucker", "bloat", "restore"}  # go on while the button is held
_OPPOSITE = {"twirl": "twirl_back", "twirl_back": "twirl", "pucker": "bloat", "bloat": "pucker"}


def dab(mesh: np.ndarray, own, tool: str, at, way, radius: float, pressure: float, turned: bool = False,
        number: int = 0, jitter: float = 70.0, source=(0.0, 0.0)) -> None:
    """Changes `mesh` in place. `at`, `way` (since the last dab) and `radius` are in pixels of the layer, `pressure` is 0 to 1.
    `source`: from the brush to the place that Clone copies."""
    tool = _OPPOSITE.get(tool, tool) if turned else tool
    high, wide = mesh.shape[:2]
    cell = np.array([own[0] / wide, own[1] / high])
    low = np.maximum(np.floor((np.array(at) - radius) / cell), 0).astype(int)
    end = np.minimum(np.ceil((np.array(at) + radius) / cell) + 1, (wide, high)).astype(int)
    if (end <= low).any():
        return
    x, y = np.meshgrid((np.arange(low[0], end[0]) + 0.5) * cell[0] - at[0], (np.arange(low[1], end[1]) + 0.5) * cell[1] - at[1])
    weight = np.clip(1 - (x * x + y * y) / radius ** 2, 0, 1) ** 2
    part = np.s_[low[1]:end[1], low[0]:end[0]]

    def seen(across, down) -> np.ndarray:
        """The mesh at other places, counted from the middle of the brush."""
        return cv2.remap(mesh, ((across + at[0]) / cell[0] - 0.5).astype(np.float32), ((down + at[1]) / cell[1] - 0.5).astype(np.float32),
                         cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    size = np.array(own, float)
    if tool == "restore":
        mesh[part] *= (1 - weight * 0.35 * pressure)[..., None]
        mesh[part][abs(mesh[part]) < 1e-5] = 0
        return
    if tool == "clone":
        mesh[part] += (seen(x + source[0], y + source[1]) - mesh[part]) * (weight * min(1.0, pressure * 0.6))[..., None]
        return
    if tool == "reflect":
        length = math.hypot(*way)
        if length < 1e-6:
            return
        side = np.array([-way[1], way[0]]) / length * (-1 if turned else 1)
        away = np.maximum(x * side[0] + y * side[1], 0.0)
        across, down = -2 * away * side[0], -2 * away * side[1]
        wanted = seen(x + across, y + down) + np.stack([across, down], -1) / size
        mesh[part] += (wanted - mesh[part]) * (np.where(away > 0, weight, 0) * min(1.0, pressure * 0.6))[..., None]
        return
    if tool == "warp":
        strong = math.sqrt(pressure)  # at 100 % the picture stays under the mouse
        across, down = -way[0] * weight * strong, -way[1] * weight * strong
    elif tool == "shift":
        strong = math.sqrt(pressure) * (-1 if turned else 1)
        across, down = -way[1] * weight * strong, way[0] * weight * strong
    elif tool in ("twirl", "twirl_back"):
        turn = weight * 0.16 * pressure * (-1 if tool == "twirl" else 1)
        across, down = x * np.cos(turn) - y * np.sin(turn) - x, x * np.sin(turn) + y * np.cos(turn) - y
    elif tool == "turbulence":
        rough = 3 + round(jitter / 10)
        chance = np.random.default_rng(number).normal(size=(rough, rough, 2)).astype(np.float32)
        noise = cv2.resize(chance, (x.shape[1], x.shape[0]), interpolation=cv2.INTER_CUBIC)
        strong = weight * radius * 0.05 * pressure
        across, down = noise[..., 0] * strong, noise[..., 1] * strong
    else:
        strong = weight * 0.08 * pressure * (1 if tool == "pucker" else -1)
        across, down = x * strong, y * strong
    mesh[part] = seen(x + across, y + down) + np.stack([across, down], -1) / size


def stroke(mesh: np.ndarray, own, tool: str, begin, end, radius: float, pressure: float, **more) -> None:
    """From one place of the mouse to the next one."""
    begin, end = np.array(begin, float), np.array(end, float)
    count = min(max(1, math.ceil(math.dist(begin, end) / (radius * 0.2))), 200)
    way = (end - begin) / count
    for i in range(count):
        dab(mesh, own, tool, begin + way * i, way, radius, pressure, **{**more, "number": more.get("number", 0) + i})


def grid(mesh: np.ndarray, across: int) -> tuple[np.ndarray, np.ndarray]:
    """For showing the mesh: where lines of the picture are now, going across and down. Rows, points and places from 0 to 1."""
    high, wide = mesh.shape[:2]
    down = max(2, round(across * high / wide))
    results = []
    for rows, columns in ((down, across * 4), (down * 4, across)):
        u, v = np.meshgrid(np.linspace(0, 1, columns + 1), np.linspace(0, 1, rows + 1))
        x, y = u, v
        for _ in range(8):  # looks for the place that shows this part of the picture
            push = cv2.remap(mesh, (x * wide - 0.5).astype(np.float32), (y * high - 0.5).astype(np.float32), cv2.INTER_LINEAR,
                             borderMode=cv2.BORDER_REPLICATE)
            x, y = x + (u - push[..., 0] - x) * 0.7, y + (v - push[..., 1] - y) * 0.7
        results.append(np.stack([x, y], -1))
    return results[0], results[1].transpose(1, 0, 2)
