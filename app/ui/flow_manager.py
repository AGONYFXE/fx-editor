"""Keeps the Optical Flow preview in step with the project."""
import logging

import numpy as np
from PySide6.QtCore import QObject, QTimer, Signal

from app.cache.store import DiskCache
from app.export.render import flow_needed
from app.interpolation.gpus import Gpus
from app.interpolation.plan import FlowOptions
from app.interpolation.preview import FlowClip, FlowPreview, PreviewSettings
from app.project.comps import nested
from app.project.document import Document
from app.project.model import TINY, Layer, Project
from app.settings.store import Settings
from app.timeline.speed import SpeedCurve

log = logging.getLogger("flow")

SETTLE_MS = 400  # new previews start once the changes stop


def _subtract(ranges: list, holes: list) -> list[tuple[float, float]]:
    for low, high in holes:
        ranges = [part for start, end in ranges for part in ((start, min(end, low)), (max(start, high), end))
                  if part[1] - part[0] > 1e-6]
    return ranges


class FlowManager(QObject):
    changed = Signal()  # the text or the ready parts
    frames_ready = Signal()  # the player can use something new

    def __init__(self, document: Document, settings: Settings, cache: DiskCache, parent=None):
        super().__init__(parent)
        self._document = document
        self._settings = settings
        self.gpus = Gpus(self)
        self.preview = FlowPreview(cache, self)
        self._problem = ""
        self.purging = False
        self._timer = QTimer(self, singleShot=True, interval=SETTLE_MS)
        self._timer.timeout.connect(self.update)
        document.changed.connect(self._timer.start)
        document.selection_changed.connect(self.changed)
        self.gpus.ready.connect(self.update)
        self.preview.changed.connect(self._on_progress)
        self.preview.failed.connect(self._on_failed)
        self.gpus.start_check()

    def options(self) -> FlowOptions:
        return FlowOptions(
            rate=max(1, round(self._document.project.rate)), gpu=self.gpus.choose(self._settings.get("flow_gpu")),
            helpers=min(max(self._settings.get("flow_helpers"), 1), 3), use_rife=self.gpus.available)

    def _layers(self) -> list[Layer]:
        project: Project = self._document.project
        return [layer for layer in nested(project, True) if layer.visible and flow_needed(layer, project)]

    def retry(self) -> None:
        self._problem = ""
        self.update()

    def update(self) -> None:
        """Renders what the project needs now."""
        options, layers = self.options(), self._layers()
        wanted = None
        if layers and options.use_rife and not self._problem and not self.purging:
            wanted = PreviewSettings(options.gpu, options.helpers, self._settings.get("flow_sharp"))
        self.preview.configure(wanted, [
            FlowClip(layer.id, layer.path, layer.media_length, options.rate,
                     SpeedCurve(layer.slowest) if layer.remap else layer.curve, *layer.footage, layer.start) for layer in layers])
        self.frames_ready.emit()
        self.changed.emit()

    def _on_progress(self) -> None:
        self.frames_ready.emit()
        self.changed.emit()

    def _on_failed(self, message: str) -> None:
        self._problem = message
        self.update()

    def ready_parts(self) -> list[tuple[float, float]]:
        """Where on the timeline the preview shows Optical Flow."""
        ready, missing = [], []
        for layer in self._layers():
            if not self._document.project.layer(layer.id):
                continue  # in a comp
            parts = self._parts(layer)
            ready += parts
            missing += _subtract([(layer.start, layer.end)], parts)
        joined: list[tuple[float, float]] = []
        for start, end in _subtract(sorted(ready), missing):
            if joined and start <= joined[-1][1] + 1e-6:
                joined[-1] = joined[-1][0], max(joined[-1][1], end)
            else:
                joined.append((start, end))
        return joined

    def _parts(self, layer: Layer) -> list[tuple[float, float]]:
        ranges, frame = self.preview.ready_ranges(layer.id), self._document.project.frame
        if not layer.remap:
            return [(layer.time_of(start), layer.time_of(end)) for start, end in ranges]
        seconds = np.arange(layer.start, layer.end - TINY, frame)
        places = layer.footage_at(seconds)
        ready = np.zeros(len(seconds) + 2, int)
        for start, end in ranges:
            ready[1:-1] |= (places >= start - 1e-3) & (places < end)
        edges = np.flatnonzero(np.diff(ready))
        return [(layer.start + a * frame, min(layer.start + b * frame, layer.end)) for a, b in zip(edges[::2], edges[1::2])]

    def look(self, project: Project, layer: Layer, seconds: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """For the frame cache: what a layer uses at moments of the project, as
        numbers, and where that is going to get better soon."""
        nothing = np.zeros(len(seconds), np.int64), np.zeros(len(seconds), bool)
        if self._problem or self.gpus.checked and not self.gpus.available:
            return nothing
        if layer.kind == "comp":  # as a whole: one answer for all of it
            comp, names, waiting = project.opened(layer.comp), [], False
            for inner in nested(comp, True):
                if inner.visible and flow_needed(inner, comp):
                    one, more = self.preview.look(inner.id, inner.path, np.arange(*inner.footage, 0.02))
                    names.append(tuple(dict.fromkeys(one.tolist())))
                    waiting = waiting or bool(more.any())
            return nothing[0] + (hash(tuple(names)) if names else 0), nothing[1] | waiting
        return self.preview.look(layer.id, layer.path, layer.footage_at(seconds)) if flow_needed(layer, project) else nothing

    def text(self) -> str:
        project, preview = self._document.project, self.preview
        chosen = self._document.layer
        if not self._layers():
            if chosen and chosen.flow:
                return f"Optical Flow: not needed, this clip already has {chosen.rate:.0f} fps"
            return ""
        if not self.gpus.checked:
            return "Optical Flow: checking the graphics card..."
        if not self.gpus.available:
            return "Optical Flow: AI engine not available. No preview; exports use a slower method"
        if self._problem:
            return f"Optical Flow: no preview. {self._problem}"
        if self.purging:
            return "Optical Flow: purging the cache..."
        if not preview.active:
            return "Optical Flow: preparing preview"
        done = preview.ready_fraction()
        if done >= 1:
            return f"Optical Flow: {project.rate:.5g} fps preview ready"
        if preview.stalled:
            return f"Optical Flow: preview stopped at {int(done * 100)}%, {preview.stalled}"
        if preview.suspended:
            return "Optical Flow: preview waits for the export"
        return f"Optical Flow: preparing preview, {int(done * 100)}%"

    def close(self) -> None:
        self._timer.stop()
        self.preview.close()
