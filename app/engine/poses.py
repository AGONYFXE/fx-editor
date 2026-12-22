"""Small sums with places in the project's picture."""
import numpy as np

from app.project.motion import Pose


def around(area, sides=(0.0, 0.0, 0.0, 0.0)) -> np.ndarray:
    """The corners of the picture, or of one that goes further to the left, top, right and bottom."""
    left, top, right, bottom = -sides[0], -sides[1], area[0] + sides[2], area[1] + sides[3]
    return np.array([(left, right, left, right), (top, top, bottom, bottom), (1, 1, 1, 1)], float)


def shifted(pose: Pose, across: float, down: float) -> Pose:
    if not across and not down:
        return pose
    move = np.array([[1, 0, across], [0, 1, down], [0, 0, 1.0]])
    frame = move @ pose.frame
    return Pose(frame, frame if pose.picture is pose.frame else move @ pose.picture)


def fills(pose: Pose, own, area) -> bool:
    """Does it cover the whole picture?"""
    places = np.linalg.inv(pose.frame) @ around(area)
    grown = np.hypot(*pose.frame[:2, :2])
    return all((abs(places[i]) <= own[i] / 2 + 1.5 / grown[i]).all() for i in (0, 1))
