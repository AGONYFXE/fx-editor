"""What is going on with the tracking targets of the selected clip. The preview
and the controls both show this and change things through it."""
import dataclasses

from PySide6.QtCore import QObject, QTimer, Signal

from app.common.timefmt import format_time
from app.engine.player import Player
from app.project.document import Document
from app.project.model import MAX_TARGETS, Layer, Target, Track
from app.project.motion import shown_time
from app.tracking.job import TrackJob

SHOW_MS = 120
TARGET_MIME = "application/x-videoplayer-target"


class Tracking(QObject):
    changed = Signal()
    notice = Signal(str)

    def __init__(self, document: Document, player: Player, parent=None):
        super().__init__(parent)
        self._document, self._player = document, player
        self.placing = False  # the next click in the preview drops a target
        self._selected = 0
        self.job: TrackJob | None = None
        self._live: dict[int, Track] = {}
        self._began = 0.0
        self._following = False
        self._timer = QTimer(self, interval=SHOW_MS)
        self._timer.timeout.connect(self._show)
        document.changed.connect(self._on_project)
        document.selection_changed.connect(self._on_selection)

    # --- targets ---

    @property
    def layer(self) -> Layer | None:
        layer = self._document.layer
        return layer if layer and layer.kind == "video" else None

    @property
    def selected(self) -> int:
        """The target the buttons work on; 0 means all of them."""
        return self._selected if self.layer and self.layer.target(self._selected) else 0

    def select(self, target_id: int):
        if target_id != self._selected:
            self._selected = target_id
            self.changed.emit()

    def set_placing(self, on: bool):
        if on and self.job:
            on = False
        if on != self.placing:
            self.placing = on
            if on:
                self._player.pause()
                self.notice.emit("Click something in the preview, best a corner or a small detail. Esc cancels")
        self.changed.emit()

    def add(self, layer: Layer, x: float, y: float, merge: str = "") -> int:
        """Drops a target on a place of a clip. 0 if there are too many."""
        self.set_placing(False)
        if self.job:
            return 0
        if len(layer.targets) >= MAX_TARGETS:
            self.notice.emit(f"A clip can have {MAX_TARGETS} targets")
            return 0
        number = max((target.id for target in layer.targets), default=0) + 1
        half = round(min(max(layer.width * 0.018, 10.0), 60.0), 1)
        time = layer.footage_at(self._player.position)
        target = Target(number, Track((time,), (round(x, 2),), (round(y, 2),)), half, round(half * 2.8, 1))
        self._document.select([layer.id])
        self._document.change_layers("Add target", lambda old: old.change(targets=(*old.targets, target)), merge, [layer])
        self._selected = 0  # tracking does all of them, unless one is picked
        self.notice.emit(f"Target {number} is set. Track Clip follows it through the clip")
        self.changed.emit()
        return number

    def change(self, label: str, layer: Layer, target: Target, merge: str = ""):
        self._document.change_layers(label, lambda old: old.change(targets=tuple(
            target if other.id == target.id else other for other in old.targets)), merge, [layer])

    def move(self, layer: Layer, target: Target, x: float, y: float, merge: str = ""):
        """Corrects the place at the playhead; the rest of the track stays."""
        time = shown_time(layer, self._player.position, target.track.arrays[0])
        here = Track((time,), (round(x, 2),), (round(y, 2),))
        track = target.track.merged(here, self._frame(layer)) if target.tracked else here
        self.change("Move target", layer, dataclasses.replace(target, track=track), merge)

    def delete(self):
        """The picked target, or all."""
        layer = self.layer
        if layer and not self.job:
            picked = self.selected
            self._document.change_layers("Delete target", lambda old: old.change(
                targets=tuple(target for target in old.targets if picked and target.id != picked)), layers=[layer])

    def shown(self, target: Target) -> Target:
        """With what the running job has found so far."""
        track = self._live.get(target.id)
        return dataclasses.replace(target, track=self._joined(target, track)) if track else target

    @staticmethod
    def _frame(layer: Layer) -> float:
        return 1 / layer.rate if layer.rate > 0 else 1 / 30

    def _joined(self, target: Target, new: Track) -> Track:
        return target.track.merged(new, self.job.frame) if target.tracked else new

    # --- tracking ---

    def start(self, *ways: int):
        """1 tracks forward, -1 backward, from the playhead."""
        layer = self.layer
        if not layer or self.job:
            return
        targets = [target for target in layer.targets if self.selected in (0, target.id) or not target.tracked]
        if not targets:
            self.notice.emit("Add a target first")
            return
        self.set_placing(False)
        self._player.pause()
        self._began, self._following = self._player.position, True
        self.job = TrackJob(layer, targets, self._player.position, ways, self)
        self.job.finished.connect(self._on_finished)
        self.job.start()
        self._timer.start()
        self.changed.emit()

    def stop(self):
        if self.job:
            self.job.stop()

    def close(self):
        job, self.job = self.job, None
        self._timer.stop()
        if job:
            job.stop()
            job.join()

    def _show(self):
        job = self.job
        if not job:
            return
        self._live = job.tracks()
        layer = self._document.project.layer(job.layer.id)
        if not self._player.paused or self._player.scrubbing:
            self._following = False  # the user wants to see something else
        if self._following and layer and job.place is not None:
            self._player.show_frame(layer.time_showing(job.place))
        self.changed.emit()

    def _on_project(self):
        if self.job:
            layer = self._document.project.layer(self.job.layer.id)
            if not layer or layer.path != self.job.layer.path:
                self.job.stop()
        self.changed.emit()

    def _on_selection(self):
        self._selected = 0
        self.changed.emit()

    def _on_finished(self):
        job = self.job
        if not job or self.sender() is not job:
            return
        self._timer.stop()
        layer = self._document.project.layer(job.layer.id)
        if layer and layer.path == job.layer.path and job.found:
            targets = tuple(dataclasses.replace(target, track=self._joined(target, job.found[target.id]))
                            if target.id in job.found else target for target in layer.targets)
            self._document.end_merge()
            self._document.change_layers("Track", lambda old: old.change(targets=targets), layers=[layer])
        self.job, self._live = None, {}
        job.deleteLater()
        if layer:
            lost = min(job.lost.items(), key=lambda entry: entry[1], default=None)
            if self._following:
                self._player.show_frame(layer.time_showing(lost[1]) if lost else self._began)
            if job.problem:
                self.notice.emit("This clip could not be tracked. The log file has the details")
            elif lost:
                self.notice.emit(f"Target {lost[0]} was lost at {format_time(layer.time_showing(lost[1]))}. Drag it back "
                                 "to its place here and track on, or leave it")
            elif job.plain:
                self.notice.emit(f"Done, but target {min(job.plain)} is on a plain area or a straight edge and may "
                                 "slide. A corner works better")
            else:
                self.notice.emit("Tracked. Now choose how to stabilize, or let another layer follow the target")
        self.changed.emit()
