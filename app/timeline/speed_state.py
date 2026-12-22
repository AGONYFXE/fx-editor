"""The speed of the selected clip, shared by the controls and the graph.

Every clip has its own keyframes. This shows those of the selected clip and
writes changes back into the project, so that they can be undone."""
import dataclasses

from PySide6.QtCore import QObject, Signal

from app.project.document import Document
from app.project.model import Layer
from app.timeline.speed import Keyframe, SpeedCurve, clamp_speed


class SpeedState(QObject):
    changed = Signal()  # the curve, or another clip
    selection_changed = Signal()

    def __init__(self, document: Document, parent=None):
        super().__init__(parent)
        self._document = document
        self._shown: Layer | None = None
        self.selected = -1
        document.changed.connect(self._refresh)
        document.selection_changed.connect(self._refresh)

    @property
    def layer(self) -> Layer | None:
        """The selected clip, if it has a speed."""
        layer = self._document.layer
        return layer if layer and not layer.endless else None

    @property
    def speed(self) -> float:
        return self.layer.speed if self.layer else 1.0

    @property
    def ramp(self) -> bool:
        return bool(self.layer and self.layer.ramp)

    @property
    def keys(self) -> tuple[Keyframe, ...]:
        return self.layer.keys if self.layer else ()

    @property
    def curve(self) -> SpeedCurve:
        return self.layer.curve if self.layer else SpeedCurve()

    @property
    def selected_key(self) -> Keyframe | None:
        return self.keys[self.selected] if self.ramp and 0 <= self.selected < len(self.keys) else None

    @property
    def shown_keys(self) -> list[int]:
        """Numbers of the keyframes inside the clip. After splitting, the halves
        also keep those of the other half, to play exactly as before."""
        layer = self.layer
        if not layer or not layer.ramp:
            return []
        return [i for i, key in enumerate(layer.keys) if layer.first - 1e-6 <= key.time <= layer.last + 1e-6]

    def key_time(self, index: int) -> float:
        """Where a keyframe is on the timeline."""
        return self.layer.time_of(self.keys[index].time)

    def _refresh(self) -> None:
        layer, before = self.layer, self._shown
        if layer == before:
            return
        self._shown = layer
        if not (layer and before and layer.id == before.id) or self.selected >= len(layer.keys):
            self.selected = -1
        self.changed.emit()
        self.selection_changed.emit()

    def _write(self, label: str, merge: str = "", selected: int | None = None, **values) -> None:
        layer = self.layer
        if selected is not None:
            self.selected = selected
        if layer:
            self._document.change_layers(label, lambda old: old.change(**values), merge, [layer])
        self.selection_changed.emit()

    def set_ramp(self, on: bool) -> None:
        """The first time, the ramp gets a keyframe at both ends of the clip."""
        layer = self.layer
        if not layer:
            return
        keys = layer.keys
        if on and not keys:
            end = layer.source_at(layer.end - self._document.project.frame)
            keys = (Keyframe(layer.first, layer.speed),)
            if end > layer.first:
                keys += (Keyframe(end, layer.speed),)
        self._write("Speed ramp", selected=-1, ramp=on, keys=keys)

    def set_speed(self, speed: float, merge: str = "") -> None:
        """For the selected keyframe, or the whole clip without a ramp."""
        if not self.ramp:
            self._write("Speed", merge, speed=clamp_speed(speed))
        elif self.selected_key:
            key = self.selected_key
            self.change_selected(key.time, speed, key.ease, merge=merge)

    def select(self, index: int) -> None:
        if index != self.selected:
            self.selected = index
            self.selection_changed.emit()

    def add(self, source_time: float, frame: float) -> None:
        """A new keyframe on the line, at the speed that is already there."""
        curve = self.curve
        before = [key for key in self.keys if key.time <= source_time]
        ease = before[-1].ease if before else True
        key = Keyframe(source_time, curve.speed_at(source_time), ease)
        curve, index = SpeedCurve(curve.speed, self.keys).with_key(key, gap=frame * 0.9)
        self._write("Add keyframe", keys=curve.keys, selected=index)

    def change_selected(self, source_time: float, speed: float, ease: bool, frame: float = 0.001,
                        merge: str = "") -> None:
        if self.selected_key:
            curve, index = self.curve.with_key(Keyframe(source_time, speed, ease), self.selected, frame)
            self._write("Change keyframe", merge, keys=curve.keys, selected=index)

    def place_selected(self, seconds: float, speed: float | None = None, merge: str = "") -> None:
        """Moves the selected keyframe to a moment on the timeline. Its place and
        speed change how long the footage before it takes, so the matching
        source time has to be searched for."""
        layer, key = self.layer, self.selected_key
        if not layer or not key:
            return
        frame = self._document.project.frame
        speed = key.speed if speed is None else clamp_speed(speed)
        others, curve = layer.keys[:self.selected] + layer.keys[self.selected + 1:], layer.curve
        low = max([layer.first, *(k.time + 0.001 for k in others if k.time < key.time)])
        high = min([layer.last, *(k.time - 0.001 for k in others if k.time > key.time)])
        wanted = min(max(seconds, layer.start), max(layer.start, layer.end - frame) if key.time < layer.last else layer.end)

        def time_at(place: float) -> float:
            keys = tuple(sorted((*others, dataclasses.replace(key, time=place, speed=speed)), key=lambda k: k.time))
            return layer.start + SpeedCurve(curve.speed, keys).output_length(layer.first, place)

        if low >= high or time_at(low) >= wanted:
            place = low
        elif time_at(high) <= wanted:
            place = high
        else:
            for _ in range(26):
                place = (low + high) / 2
                if time_at(place) < wanted:
                    low = place
                else:
                    high = place
        self.change_selected(place, speed, key.ease, 0.001, merge)

    def delete_selected(self) -> None:
        if self.selected_key:
            curve = self.curve.without_key(self.selected)
            self._write("Delete keyframe", speed=curve.speed, keys=curve.keys,
                        selected=min(self.selected, len(curve.keys) - 1))
