"""The open project: its current state, what is selected, undo and redo."""
from typing import Callable, NamedTuple

from PySide6.QtCore import QObject, Signal

from app.project.comps import comp_layer, comp_of, fitted, holds, precomposed, way_to
from app.project.model import TINY, Layer, Project
from app.project.ties import let_go

MAX_UNDO = 300


class Step(NamedTuple):
    label: str
    project: Project
    selection: tuple[int, ...]


class Document(QObject):
    changed = Signal()
    selection_changed = Signal()
    history_changed = Signal()
    replaced = Signal()  # by another project

    def __init__(self, parent=None):
        super().__init__(parent)
        self.project = Project()
        self.selection: tuple[int, ...] = ()  # the last one is the one the panels show
        self._undo: list[Step] = []
        self._redo: list[Step] = []
        self._merge = ""
        self._saved = self.project
        self.now: Callable[[], float] = lambda: 0.0  # the playhead
        self._via: dict[int, int] = {}  # the layers that comps were opened with

    # --- history ---

    def reset(self, project: Project, saved: bool = True) -> None:
        self.project, self.selection, self._via = project, (), {}
        self._undo, self._redo, self._merge = [], [], ""
        self._saved = project.opened(0) if saved else None
        self._announce(True)
        self.replaced.emit()

    @property
    def dirty(self) -> bool:
        return self._saved is None or self.project.opened(0) != self._saved

    def mark_saved(self) -> None:
        self._saved = self.project.opened(0)
        self._merge = ""
        self.history_changed.emit()

    @property
    def undo_label(self) -> str:
        return self._undo[-1].label if self._undo else ""

    @property
    def redo_label(self) -> str:
        return self._redo[-1].label if self._redo else ""

    def edit(self, label: str, project: Project, selection: tuple[int, ...] | None = None, merge: str = "") -> None:
        """One undo step. Edits in a row with the same `merge` word, such as
        one drag of the mouse, become a single step."""
        if project != self.project:
            if project.open == self.project.open:
                project = let_go(self.project, project, self.now())
            project = fitted(project)
            if not (merge and merge == self._merge):
                self._undo.append(Step(label, self.project, self.selection))
                del self._undo[:-MAX_UNDO]
            elif project == self._undo[-1].project:  # back where the drag began: nothing happened
                self._undo.pop()
                merge = ""
            self._redo.clear()
            self._merge = merge
            self.project = project
            self._set_selection(self.selection if selection is None else selection)
            self._announce()
        elif selection is not None:
            self.select(selection)

    def end_merge(self) -> None:
        """The mouse was released: the next edit is a new step."""
        self._merge = ""

    def undo(self) -> None:
        self._travel(self._undo, self._redo)

    def redo(self) -> None:
        self._travel(self._redo, self._undo)

    def _travel(self, source: list[Step], target: list[Step]) -> None:
        if source:
            step = source.pop()
            target.append(Step(step.label, self.project, self.selection))
            elsewhere = step.project.open != self.project.open
            # Numbers are never used twice, also not after an undo.
            self.project = step.project.change(next_id=max(step.project.next_id, self.project.next_id))
            self._merge = ""
            self.selection = tuple(i for i in self.selection if self.project.layer(i))  # it may be another timeline
            self._set_selection(step.selection)
            self._announce(elsewhere)

    def _announce(self, selection: bool = False) -> None:
        self.changed.emit()
        if selection:
            self.selection_changed.emit()
        self.history_changed.emit()

    # --- comps ---

    @property
    def way(self) -> list[tuple[int, int]]:
        """From the main timeline to the open one, with the layers that show them."""
        return way_to(self.project, self._via)

    def open_comp(self, comp_id: int, layer_id: int = 0) -> None:
        """Puts another timeline on the table. That changes nothing in the project."""
        if comp_id == self.project.open or not comp_of(self.project, comp_id):
            return
        shown = [layer for timeline, layer in self.way if timeline]  # on the way back, its layer is selected
        if layer_id:
            self._via[comp_id] = layer_id
        self._merge = ""
        self.project, self.selection = self.project.opened(comp_id), ()
        self.selection = tuple(i for i in shown if self.project.layer(i))[:1]
        self._announce(True)

    def precompose(self) -> Layer | None:
        if not self.selection:
            return None
        project, layer = precomposed(self.project, self.selection, self.now())
        self.edit("Pre-compose", project, (layer.id,))
        return self.project.layer(layer.id)

    def comps_to_add(self) -> list:
        """Those that don't contain the open one."""
        return [comp for comp in self.project.comps if comp.id and not holds(self.project, comp.id, self.project.open)]

    def add_comp(self, comp_id: int, start: float, row: int = 0) -> Layer:
        return self.add(comp_layer(self.project, comp_of(self.project, comp_id), start), "Add comp", row)

    # --- selection ---

    def _set_selection(self, ids) -> None:
        ids = tuple(i for i in ids if self.project.layer(i))
        if ids != self.selection:
            self.selection = ids
            self.selection_changed.emit()

    def select(self, ids) -> None:
        self._merge = ""
        self._set_selection(tuple(ids))

    @property
    def selected(self) -> list[Layer]:
        return [self.project.layer(i) for i in self.selection]

    @property
    def layer(self) -> Layer | None:
        """The layer that the Inspector and the graph show."""
        return self.project.layer(self.selection[-1]) if self.selection else None

    # --- edits ---

    def change_layers(self, label: str, change, merge: str = "", layers=None) -> None:
        """change(layer) returns the new layer."""
        project = self.project
        for layer in self.selected if layers is None else layers:
            project = project.with_layer(change(layer))
        self.edit(label, project, merge=merge)

    def set_values(self, label: str, merge: str = "", **values) -> None:
        self.change_layers(label, lambda layer: layer.change(**values), merge)

    def add(self, layer: Layer, label: str = "Add layer", row: int = 0) -> Layer:
        """Into a row; what is there moves down."""
        project, layer = self.project.add_layer(layer, min(max(row, 0), len(self.project.layers)))
        self.edit(label, project, (layer.id,))
        return layer

    def delete_selected(self) -> None:
        gone = set(self.selection)
        self.edit("Delete", self.project.change(
            layers=tuple(layer for layer in self.project.layers if layer.id not in gone)), ())

    def duplicate_selected(self) -> None:
        project, made = self.project, []
        for layer in self.selected:
            index = next(i for i, other in enumerate(project.layers) if other.id == layer.id)
            project, copy = project.add_layer(layer, index)
            made.append(copy.id)
        if made:
            self.edit("Duplicate", project, tuple(made))

    def split(self, seconds: float) -> bool:
        """Splits the selected layers at a moment, or all of them without a
        selection. The right halves end up selected."""
        project, made = self.project, []
        frame = project.frame
        for layer in self.selected or project.layers:
            if layer.start + frame / 2 < seconds < layer.end - frame / 2:
                left, right = layer.split(seconds, 0)
                project = project.with_layer(left)
                index = next(i for i, other in enumerate(project.layers) if other.id == layer.id)
                project, right = project.add_layer(right, index)
                made.append(right.id)
        if made:
            self.edit("Split", project, tuple(made))
        return bool(made)

    def trim(self, edge: str, seconds: float) -> bool:
        """Moves one edge of the selected layers to a moment. False if that
        would leave nothing of one of them."""
        frame = self.project.frame
        layers = self.selected
        for layer in layers:
            if edge == "start" and seconds > layer.end - frame + TINY or edge == "end" and seconds < layer.start + frame - TINY:
                return False
        self.change_layers("Trim", lambda layer: layer.trim_start(seconds, frame) if edge == "start"
                           else layer.trim_end(seconds, frame))
        return bool(layers)

    def reorder(self, layer_id: int, index: int, merge: str = "") -> None:
        layers = [layer for layer in self.project.layers if layer.id != layer_id]
        layers.insert(min(max(index, 0), len(layers)), self.project.layer(layer_id))
        self.edit("Reorder layers", self.project.change(layers=tuple(layers)), merge=merge)
