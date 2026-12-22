"""The Roto Brush, shared by the preview and the panel: what is painted, the job
that follows the subject, and how the result gets into the project."""
import dataclasses
import logging

import numpy as np
from PySide6.QtCore import QObject, QTimer, Signal

from app.cache.store import DiskCache
from app.common.timefmt import format_time
from app.engine.player import Player
from app.project.document import Document
from app.project.model import Layer
from app.roto.ahead import EdgesAhead
from app.roto.brain import model_missing
from app.roto.model import BY_HAND, TOUCHED, Masks, Roto
from app.roto.select import Stroke, touched
from app.roto.shown import ShownMasks
from app.roto.store import MaskStore
from app.roto.worker import FollowTask, RotoWorker, StrokeTask, empty_mask, frame_of

log = logging.getLogger("roto")

SHOW_MS = 150
OUTLINE, OVERLAY, MATTE, RESULT = 1, 2, 3, 0
VIEWS = ((OUTLINE, "Outline"), (OVERLAY, "Red overlay"), (MATTE, "Black and white"), (RESULT, "Result"))


class RotoTool(QObject):
    changed = Signal()
    notice = Signal(str)

    def __init__(self, document: Document, player: Player, store: MaskStore, cache: DiskCache, parent=None):
        super().__init__(parent)
        self._document, self._player, self._store = document, player, store
        self.worker = RotoWorker(store, self)
        self.shown = player.masks = ShownMasks(store, player.repaint.emit, cache)
        self.ahead = EdgesAhead(self.shown, lambda layer, seconds: player.segment_for(layer, seconds), self)
        self.active = False
        self.touch_up = False  # paint the mask itself, without the AI
        self.carry = False  # following starts from touched-up frames too
        self.size = 40.0  # of the brush, in pixels of the project's picture
        self.view = OUTLINE
        self.loading = False
        self.job: FollowTask | None = None
        self.thinking: StrokeTask | None = None
        self._waiting: list[tuple[Layer, float, Stroke]] = []
        self._strokes: dict[str, list[Stroke]] = {}  # what led to a mask, as long as the app runs
        self._began = 0.0
        self._following = False
        self._timer = QTimer(self, interval=SHOW_MS)
        self._timer.timeout.connect(self._show)
        self.worker.stroke_done.connect(self._on_stroke)
        self.worker.follow_done.connect(self._on_followed)
        self.worker.failed.connect(self._on_failed)
        self.worker.loading.connect(self._on_loading)
        document.changed.connect(self._refresh)
        document.selection_changed.connect(self._refresh)

    # --- what it works on ---

    @property
    def layer(self) -> Layer | None:
        layer = self._document.layer
        return layer if layer and layer.kind in ("video", "image") else None

    @property
    def roto(self) -> Roto | None:
        return self.layer.roto if self.layer else None

    @property
    def frozen(self) -> bool:
        return bool(self.roto and self.roto.frozen)

    def _moment(self, layer: Layer) -> float:
        """Of the frame on the screen, in source time."""
        if layer.kind == "image":
            return 0.0
        picture = self._player.picture_of(layer)
        return picture.time if picture else layer.footage_at(self._player.position)

    @property
    def here(self) -> int:
        """Number of the mask of the frame on the screen, or -1."""
        layer = self.layer
        return layer.roto.masks.here(self._moment(layer), frame_of(layer)) if layer and layer.roto else -1

    def _refresh(self):
        self.ahead.update(self._document.project, self._player.position)
        if self.active and (not self.layer or self.frozen):
            self.active = False
        self._player.roto_view = (self.layer.id, self.view) if self.active and self.layer else (0, 0)
        self._player.repaint.emit()
        self.changed.emit()

    def _ready(self) -> bool:
        if not self.layer:
            self.notice.emit("Select a video or a picture on the timeline first")
        elif self.frozen:
            self.notice.emit("This cut-out is frozen. Unfreeze it to change it")
        elif model_missing():
            self.notice.emit("The AI model is missing from the bin folder. README.md says how to get it")
        else:
            return True
        return False

    def set_active(self, on: bool):
        if on and not self._ready():
            on = False
        if on:
            self._player.pause()
            self.notice.emit("Paint over the subject. Alt + paint takes something out, Ctrl + drag changes the brush size")
        self.active = on
        self._refresh()

    def set_view(self, view: int):
        self.view = view
        self._refresh()

    def set(self, **values):
        """touch_up, carry or size."""
        for name, value in values.items():
            setattr(self, name, value)
        self.changed.emit()

    # --- painting ---

    def paint(self, stroke: Stroke):
        layer = self.layer
        if not self._ready() or not layer.active(self._player.position):
            return
        if self.job:
            self.notice.emit("Stop tracking first")
            return
        if self.touch_up:
            if not self.thinking:
                self._touch(layer, stroke)
        elif not stroke.add and self.here < 0 and not self.thinking:
            self.notice.emit("There is nothing to take out yet. Paint over the subject first, without Alt")
        else:
            self._waiting.append((layer, self._moment(layer), stroke))
            self._next()

    def _masks(self, layer_id: int) -> Masks:
        layer = self._document.project.layer(layer_id)
        return layer.roto.masks if layer and layer.roto else Masks()

    def _next(self):
        if not self.thinking and self._waiting:
            layer, time, stroke = self._waiting.pop(0)
            masks = self._masks(layer.id)
            index = masks.here(time, frame_of(layer))
            old = masks.ids[index] if index >= 0 else ""
            # The player may have moved on to another picture while this was waiting.
            picture = self._player.picture_of(layer)
            if picture and abs(picture.time - time) > 1e-6:
                picture = None
            self.thinking = StrokeTask(layer, time, picture, [*self._strokes.get(old, ()), stroke], old)
            self.worker.add(self.thinking)
        self.changed.emit()

    def _store_mask(self, label: str, layer: Layer, time: float, name: str, mark: str):
        new = Masks((round(time, 6),), (name,), mark)

        def change(old: Layer) -> Layer:
            roto = old.roto or Roto()  # who paints wants to see it, so it is on
            return old.change(roto=dataclasses.replace(roto, on=True, masks=roto.masks.merged(new, frame_of(old))))
        self._document.change_layers(label, change, layers=[layer])

    def _on_stroke(self, task: StrokeTask, time: float, name: str):
        self.thinking = None
        layer = self._document.project.layer(task.layer.id)
        if layer and layer.path == task.layer.path:
            mask = self._store.load(name)
            if mask is None or not (mask >= 128).any() and not task.old:
                self.notice.emit("The AI found nothing there. Paint over more of the subject")
            else:
                if not task.touch:
                    self._strokes[name] = task.strokes
                self._store_mask("Touch up" if task.touch else "Roto Brush", layer, time, name, task.touch or BY_HAND)
                if layer.kind == "video" and len(self._masks(layer.id).times) == 1:
                    self.notice.emit("Correct it with more strokes, then press Track to carry it through the clip")
        self._next()

    def _touch(self, layer: Layer, stroke: Stroke):
        time = self._moment(layer)
        masks = self._masks(layer.id)
        index = masks.here(time, frame_of(layer))
        mask = self._store.load(masks.ids[index]) if index >= 0 else None
        picture = self._player.picture_of(layer)
        if index < 0 and not picture:  # between two frames, e.g. with Optical Flow: the worker finds out which one it is
            self.thinking = StrokeTask(layer, time, None, [stroke], "", BY_HAND if self.carry else TOUCHED)
            self.worker.add(self.thinking)
            self.changed.emit()
            return
        by_hand = self.carry or index >= 0 and masks.marks[index] == BY_HAND
        try:
            name = self._store.add(touched(empty_mask(layer) if mask is None else mask, stroke))
        except OSError as error:
            self._on_failed(None, str(error))
            return
        self._store_mask("Touch up", layer, masks.times[index] if index >= 0 else time, name, BY_HAND if by_hand else TOUCHED)

    # --- following the subject ---

    def follow(self, *ways: int):
        """1 forward, -1 backward, from the playhead."""
        layer = self.layer
        if self.job or not self._ready() or layer.kind != "video":
            return
        masks = self._masks(layer.id)
        if not masks.times:
            self.notice.emit("Paint over the subject first")
            return
        if self.thinking:
            self.notice.emit("One moment, the last stroke isn't finished yet")
            return
        time = self._moment(layer)
        if masks.here(time, frame_of(layer)) < 0:  # go on from the closest frame that has one
            time = masks.times[int(np.abs(np.array(masks.times) - time).argmin())]
        self._player.pause()
        self._began, self._following = self._player.position, True
        self.job = FollowTask(layer, time, ways)
        self.worker.add(self.job)
        self._timer.start()
        self.changed.emit()

    def stop(self):
        if self.job:
            self.job.stopped.set()

    def _show(self):
        job = self.job
        if not job:
            return
        layer = self._document.project.layer(job.layer.id)
        if not layer or not layer.roto or layer.path != job.layer.path:
            job.stopped.set()
            return
        self.shown.live[layer.id] = layer.roto.masks.merged(job.masks, job.frame)
        if not self._player.paused or self._player.scrubbing:
            self._following = False  # the user wants to see something else
        if self._following and job.place is not None:
            self._player.show_frame(layer.time_showing(job.place))
        self.changed.emit()

    def _on_followed(self, job: FollowTask):
        self._timer.stop()
        self.job = None
        layer, new = self._document.project.layer(job.layer.id), job.masks
        self.shown.live.pop(job.layer.id, None)
        if layer and layer.roto and layer.path == job.layer.path:
            if new.times:
                self._document.change_layers("Track the subject", lambda old: old.change(roto=dataclasses.replace(
                    old.roto, masks=old.roto.masks.merged(new, job.frame))), layers=[layer])
            if self._following:
                self._player.show_frame(self._began)
            if job.lost is not None:
                self.notice.emit(f"Done. The subject was out of sight at {format_time(layer.time_showing(job.lost))}. If that is "
                                 "wrong, paint over it there and track on")
            elif job.stopped.is_set():
                self.notice.emit("Stopped. What was tracked so far stays")
            elif new.times:
                self.notice.emit("Tracked. Where it is wrong, correct a frame and track on from there. Freeze it when it is done")
            else:
                self.notice.emit("Everything up to the next corrected frame was already done")
        self._refresh()

    # --- the result ---

    def change_roto(self, label: str, **values):
        layer = self.layer
        if layer and layer.roto:
            self._document.change_layers(label, lambda old: old.change(roto=dataclasses.replace(old.roto, **values)),
                                         layers=[layer])

    def freeze(self, on: bool):
        if not self.roto or self.job:
            self.changed.emit()
            return
        self.change_roto("Freeze" if on else "Unfreeze", frozen=on)
        if on:
            self._waiting = []
            self.worker.release()
            self.notice.emit("Frozen. Nothing can change it by accident now, and the AI has left the graphics card's memory")

    def delete(self, here: bool = False):
        """The mask of this frame, or the whole cut-out."""
        layer, index = self.layer, self.here
        if not layer or not layer.roto or self.job or not self._ready():
            return
        if here and index >= 0:
            self.change_roto("Delete mask", masks=layer.roto.masks.without(index))
        elif not here:
            self._document.change_layers("Delete the cut-out", lambda old: old.change(roto=None), layers=[layer])

    # --- trouble and the end ---

    def _on_loading(self, on: bool):
        self.loading = on
        self.changed.emit()

    def _on_failed(self, task, detail: str):
        log.warning("The Roto Brush failed: %s", detail)
        self.notice.emit("The Roto Brush could not do that. The log file has the details")
        if isinstance(task, FollowTask):
            self._following = False
            job, notices = task, self.blockSignals(True)  # what there is so far stays; one message is enough
            self._on_followed(job)
            self.blockSignals(notices)
        self.thinking, self._waiting = None, []
        self.changed.emit()

    def close(self):
        self._timer.stop()
        self.stop()
        self.ahead.close()
        self.worker.close()
        self.shown.close()
