"""A small picture of a 3D model for the lists, made without the graphics card:
many points on its surface, the closest one counts."""
import numpy as np
from PySide6.QtGui import QImage

from app.engine.models import Model
from app.project.space import turned

WIDTH, HEIGHT, FINE = 160, 90, 2
_POINTS = 500_000


def draw_model(model: Model) -> QImage:
    rng, size = np.random.default_rng(1), np.array(model.size) / max(model.size)
    turn = turned(20.0, 30.0, 0.0)[:3, :3]
    parts, total = [], 0.0
    for part in model.parts:
        corners = part.points[part.faces][:, :, :3] * size
        area = np.linalg.norm(np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0]), axis=1)
        parts.append((part, np.cumsum(area)))
        total += float(area.sum())
    places, colors = [], []
    for part, areas in parts:
        count = int(_POINTS * areas[-1] / max(total, 1e-12))
        if not count or areas[-1] <= 0:
            continue
        faces = part.faces[np.minimum(np.searchsorted(areas, rng.random(count) * areas[-1]), len(areas) - 1)]
        a, b = rng.random((2, count, 1))
        turned_over = a + b > 1
        a, b = np.where(turned_over, 1 - a, a), np.where(turned_over, 1 - b, b)
        points = part.points[faces[:, 0]] * (1 - a - b) + part.points[faces[:, 1]] * a + part.points[faces[:, 2]] * b
        color = np.tile(np.array(part.paint.color[:3]), (count, 1))
        if part.paint.image is not None:
            rows, columns = part.paint.image.shape[:2]
            color = color * (part.paint.image[(points[:, 7] % 1 * rows).astype(int) % rows,
                                              (points[:, 6] % 1 * columns).astype(int) % columns, :3] / 255) ** 2.2
        normal = points[:, 3:6] @ turn.T
        normal *= np.where(normal[:, 2:] > 0, -1, 1) / np.maximum(np.linalg.norm(normal, axis=1), 1e-9)[:, None]
        light = 0.25 + 0.85 * np.maximum(normal @ (np.array([-0.5, -0.7, -0.6]) / 1.05), 0)
        places.append((points[:, :3] * size) @ turn.T)
        colors.append(color * light[:, None] + 0.02)
    place, color = np.vstack(places), np.vstack(colors)
    wide, high = WIDTH * FINE, HEIGHT * FINE
    low, top = place.min(0), place.max(0)
    grow = min((wide - 12) / max(top[0] - low[0], 1e-6), (high - 12) / max(top[1] - low[1], 1e-6))
    x = ((place[:, 0] - (low[0] + top[0]) / 2) * grow + wide / 2).astype(int).clip(0, wide - 1)
    y = ((place[:, 1] - (low[1] + top[1]) / 2) * grow + high / 2).astype(int).clip(0, high - 1)
    order = np.argsort(-place[:, 2])  # the closest one comes last and stays
    picture = np.zeros((high, wide, 4), np.float32)
    picture[y[order], x[order], :3] = np.clip(color[order], 0, 1) ** (1 / 2.2)
    picture[y, x, 3] = 1
    picture = picture.reshape(HEIGHT, FINE, WIDTH, FINE, 4).mean((1, 3))
    data = np.ascontiguousarray((picture * 255).round().astype(np.uint8))
    return QImage(data.tobytes(), WIDTH, HEIGHT, WIDTH * 4, QImage.Format_RGBA8888_Premultiplied).copy()
