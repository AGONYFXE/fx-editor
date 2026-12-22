"""What a layer remembers of the Roto Brush. The masks themselves are files in
the MaskStore; here are only their names, so that undo and saving stay quick."""
from bisect import bisect_left, bisect_right
from dataclasses import dataclass

FOLLOWED, BY_HAND, TOUCHED = "012"  # the AI's; a correction to carry on; one for this frame only
LARGEST = 1920  # the longer side of a mask
_GAP_S = 0.12  # between frames of videos with an uneven rhythm


@dataclass(frozen=True)
class Masks:
    """One mask per frame, at the frame's own moment in the source."""
    times: tuple[float, ...] = ()
    ids: tuple[str, ...] = ()
    marks: str = ""

    def __hash__(self):  # the standard one goes through everything every time
        return hash((len(self.times), self.times[:1], self.times[-1:], self.ids[:1], self.ids[-1:]))

    def here(self, time: float, frame: float) -> int:
        """Number of the mask of the frame that is shown at a moment, or -1."""
        index = bisect_right(self.times, time + frame * 0.3) - 1
        return index if index >= 0 and time - self.times[index] < frame * 0.98 else -1

    def pair(self, time: float, frame: float) -> tuple[int, int, float] | None:
        """For a moment between two frames: both, and how far it is to the second."""
        after = bisect_left(self.times, time)
        for index in (after - 1, after):
            if 0 <= index < len(self.times) and abs(self.times[index] - time) <= frame * 0.12:
                return index, index, 0.0
        if not 0 < after < len(self.times):
            index = self.here(time, frame)
            return (index, index, 0.0) if index >= 0 else None
        begin, end = self.times[after - 1], self.times[after]
        if end - begin > max(2.5 * frame, _GAP_S):
            index = self.here(time, frame)
            return (index, index, 0.0) if index >= 0 else None
        return after - 1, after, (time - begin) / (end - begin)

    def merged(self, new: "Masks", frame: float) -> "Masks":
        """The new ones take the place of those at the same moments."""
        near = frame * 0.3
        kept = [entry for entry in zip(self.times, self.ids, self.marks) if not new._has(entry[0], near)]
        entries = sorted([*kept, *zip(new.times, new.ids, new.marks)])
        times, ids, marks = zip(*entries) if entries else ((), (), ())
        return Masks(tuple(times), tuple(ids), "".join(marks))

    def _has(self, time: float, near: float) -> bool:
        index = bisect_left(self.times, time - near)
        return index < len(self.times) and self.times[index] <= time + near

    def without(self, index: int) -> "Masks":
        return Masks(self.times[:index] + self.times[index + 1:], self.ids[:index] + self.ids[index + 1:],
                     self.marks[:index] + self.marks[index + 1:])


@dataclass(frozen=True)
class Roto:
    masks: Masks = Masks()
    background: bool = False  # keep what is around the subject instead
    on: bool = True
    frozen: bool = False


def mask_size(width: int, height: int) -> tuple[int, int]:
    scale = min(1.0, LARGEST / max(width, height, 1))
    return max(1, round(width * scale)), max(1, round(height * scale))
