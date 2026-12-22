"""Places on the selected layer and on the screen, for tools that work in the
preview. On the layer they go from 0 to 1, from its top left corner."""
import numpy as np
from PySide6.QtCore import QPointF


class Places:
    """At one moment; make a new one after anything has moved."""

    def __init__(self, area, layer):
        project, rect = area.project, area.canvas.picture_rect()
        self.size = (project.width, project.height) if layer.kind == "model" else (max(layer.width, 1), max(layer.height, 1))
        shown = np.array([[rect.width() / project.width, 0, rect.left()], [0, rect.height() / project.height, rect.top()], [0, 0, 1.0]])
        if layer.kind == "model":  # its effects see the whole picture
            own = np.diag([*self.size, 1.0])
        else:
            t = area.transform(layer)
            own = np.array([[t.m11(), t.m21(), t.m31()], [t.m12(), t.m22(), t.m32()], [t.m13(), t.m23(), t.m33()]]) @ np.array(
                [[self.size[0], 0, -self.size[0] / 2], [0, self.size[1], -self.size[1] / 2], [0, 0, 1.0]])
        self._to = shown @ own
        self.possible = abs(np.linalg.det(self._to)) > 1e-9
        self._back = np.linalg.inv(self._to) if self.possible else np.eye(3)
        middle = self.many([(0.5, 0.5), (0.51, 0.5), (0.5, 0.51)])
        # Pixels of the screen for the whole layer, across and down.
        self.wide, self.high = (max(float(np.hypot(*(middle[i] - middle[0]))) * 100, 1e-6) for i in (1, 2))

    @staticmethod
    def _through(matrix, places) -> np.ndarray:
        places = np.asarray(places, float).reshape(-1, 2)
        found = places @ matrix[:, :2].T + matrix[:, 2]
        return found[:, :2] / np.where(abs(found[:, 2:]) < 1e-9, 1e-9, found[:, 2:])

    def many(self, places) -> np.ndarray:
        return self._through(self._to, places)

    def screen(self, x: float, y: float) -> QPointF:
        return QPointF(*map(float, self.many([(x, y)])[0]))

    def own(self, place: QPointF) -> np.ndarray:
        return self._through(self._back, [(place.x(), place.y())])[0]
