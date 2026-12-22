"""Which part of the project the timeline and the graph show. They share one of
these, so they always zoom and scroll together."""
from PySide6.QtCore import QObject, Signal

MARGIN = 10  # room for handles at both ends
SMALLEST = 8  # frames


class TimeView(QObject):
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.left = MARGIN  # where time begins; the timeline has names before it
        self.last = 0.0  # the end of what can be shown
        self.frame = 1 / 30
        self.start = 0.0
        self.end = 0.0

    @property
    def span(self) -> float:
        return self.end - self.start

    @property
    def zoomed(self) -> bool:
        return self.span < self.last - 1e-6

    def set_video(self, last: float, frame: float | None = None) -> None:
        """A different length shows everything again."""
        self.frame = frame or self.frame
        if last != self.last:
            self.last = last
            self.fit()

    def set_length(self, last: float, frame: float) -> None:
        """After an edit: what is zoomed in on stays in place."""
        self.frame = frame
        if abs(last - self.last) > 1e-9:
            zoomed, self.last = self.zoomed, last
            if zoomed and self.start < last:
                self.set_range(self.start, self.end)
                self.changed.emit()
            else:
                self.fit()

    def fit(self) -> None:
        self.start, self.end = 0.0, self.last
        self.changed.emit()

    def set_range(self, start: float, end: float) -> None:
        """Keeps the length if it has to move to stay inside the video."""
        span = min(max(end - start, SMALLEST * self.frame), self.last)
        start = min(max(start, 0.0), self.last - span)
        if (start, start + span) != (self.start, self.end):
            self.start, self.end = start, start + span
            self.changed.emit()

    def zoom(self, factor: float, around: float) -> None:
        """Above 1 zooms in. `around` stays where it is on screen."""
        if self.span <= 0:
            return
        span = min(max(self.span / factor, SMALLEST * self.frame), self.last)
        part = (around - self.start) / self.span
        self.set_range(around - part * span, around - part * span + span)

    def pan(self, seconds: float) -> None:
        self.set_range(self.start + seconds, self.end + seconds)

    def follow(self, before: float, now: float) -> None:
        """Turns the page when the playhead runs out of the visible part."""
        if self.zoomed and self.start <= before <= self.end and not self.start <= now <= self.end:
            start = now - self.span * 0.05
            self.set_range(start, start + self.span)

    # --- places in a widget of some width ---

    def scale(self, width: float) -> float:
        """Pixels per second."""
        return max(1, width - self.left - MARGIN) / self.span if self.span > 0 else 0.0

    def x_at(self, seconds: float, width: float) -> float:
        return self.left + (seconds - self.start) * self.scale(width)

    def time_at(self, x: float, width: float) -> float:
        """Not limited to the project."""
        scale = self.scale(width)
        return self.start + (x - self.left) / scale if scale else 0.0


class SharedView(TimeView):
    """Always shows the same part as another view, but time may begin at
    another place in the widget."""

    def __init__(self, main: TimeView):
        QObject.__init__(self, main)
        self._main = main
        self.left = main.left
        main.changed.connect(self.changed)

    last = property(lambda self: self._main.last)
    frame = property(lambda self: self._main.frame)
    start = property(lambda self: self._main.start)
    end = property(lambda self: self._main.end)

    def fit(self) -> None:
        self._main.fit()

    def set_range(self, start: float, end: float) -> None:
        self._main.set_range(start, end)
