"""The Export window: format, quality, method, then Save As."""
import dataclasses
import logging
import os
import threading

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QLabel, QMessageBox, QRadioButton, QVBoxLayout)

from app.common.timefmt import format_time
from app.export.command import ExportRequest, flow_rate
from app.export.encoders import Encoders, describe
from app.export.formats import FORMATS, HARDWARE, QUALITIES, Format
from app.engine.motion_blur import Shutter
from app.export.render import RenderRequest, flow_needed, in_use, plain_layer
from app.export.source import SourceInfo, keyframe_before, read_source
from app.interpolation.plan import EXPORT_MODELS, FlowOptions
from app.engine.sound import Sounds
from app.project.comps import everything, nested
from app.project.model import Project
from app.roto.store import MaskStore
from app.settings.store import Settings
from app.timeline.speed import Remap

log = logging.getLogger("export")

LONG_GIF_S = 20


class _SourceCheck(QObject):
    """Reads the source file in the background; it may be on a slow drive."""
    done = Signal(object, float)  # SourceInfo or None, keyframe time

    def start(self, path: str, start: float):
        threading.Thread(target=self._run, args=(path, start), name="source-check", daemon=True).start()

    def _run(self, path: str, start: float):
        try:
            source = read_source(path)
            result = source, keyframe_before(source, start)
        except Exception:
            log.exception("Could not read %s", path)
            result = None, 0.0
        try:
            self.done.emit(*result)
        except RuntimeError:
            pass  # the window was closed meanwhile


class ExportDialog(QDialog):
    """After exec() returns Accepted, `request` describes the export.

    A project that is one video with nothing but cuts and speed changes is
    exported straight from its file; anything else is drawn frame by frame.
    `options` says how Optical Flow is made, for the clips that have it."""

    def __init__(self, project: Project, sounds: Sounds, encoders: Encoders, settings: Settings, options: FlowOptions,
                 name: str, folder: str, parent=None, masks: MaskStore | None = None):
        super().__init__(parent)
        self.setWindowTitle("Export")
        self.setMinimumWidth(560)
        self.request: ExportRequest | RenderRequest | None = None
        self._masks = masks
        self._project = project
        self._sounds = sounds
        self._name, self._folder = name, folder
        self._encoders = encoders
        self._settings = settings
        layer = self._layer = plain_layer(project)
        wants_flow = any(flow_needed(one, project) for one in nested(project, True) if one.visible)
        self._flow = dataclasses.replace(options, rate=max(1, round(project.rate))) if wants_flow else None
        self._remap = None
        self._start, self._end, self._length = 0.0, project.duration, project.duration
        if layer:
            self._start, self._end = layer.first, layer.last
            self._length = layer.length
            if not layer.curve.is_normal:
                self._remap = Remap(layer.curve, layer.blend_frames, settings.get("mute_below"))
        self._duration = layer.media_length if layer else project.duration
        self._frame = 1 / layer.rate if layer and layer.rate > 0 else project.frame
        self._trimmed = bool(layer) and (self._start > 0.0005 or self._end < self._duration - self._frame / 2)
        self._source: SourceInfo | None = None
        self._source_failed = False
        self._keyframe = 0.0

        self.format_box = QComboBox()
        for kind in FORMATS:
            self.format_box.addItem(kind.label, kind.key)
        self.format_box.setCurrentIndex(max(0, self.format_box.findData(settings.get("export_format"))))
        self.quality_box = QComboBox()
        self.quality_box.addItems(QUALITIES)
        self.quality_box.setCurrentIndex(min(max(settings.get("export_quality"), 0), len(QUALITIES) - 1))

        self.rate_box = QComboBox()
        self.rate_box.addItem(f"Same as the project ({project.rate:.5g} fps)", 0)
        for rate in (60, 30):
            if project.rate > rate + 0.5:
                self.rate_box.addItem(f"{rate} fps" + (" (plays normally on phones)" if rate == 60 else ""), rate)
        self.rate_box.setToolTip("Many phones play videos with more than 60 frames per second in slow motion")
        if project.rate > 60.5:  # only then it is worth remembering
            self.rate_box.setCurrentIndex(max(0, self.rate_box.findData(settings.get("export_rate"))))

        self.exact_button = QRadioButton("Frame-accurate: exact cuts, re-encodes the video")
        self.fast_button = QRadioButton("Fast (no re-encode): nearly instant, cuts may be slightly off")
        self._wants_fast = settings.get("export_fast")  # kept while Fast isn't possible
        self.mode_label = QLabel(wordWrap=True, alignment=Qt.AlignTop)
        # Always leave room for two lines, so the window doesn't jump or cut text off.
        self.mode_label.setMinimumHeight(self.mode_label.fontMetrics().lineSpacing() * 2 + 4)
        self.model_box = QComboBox()
        for model, label in EXPORT_MODELS:
            self.model_box.addItem(label, model)
        self.model_box.setCurrentIndex(max(0, self.model_box.findData(settings.get("flow_model"))))
        self.flow_label = QLabel(wordWrap=True)
        self.encoder_label = QLabel(wordWrap=True)
        count = len(in_use(project))
        self.part_label = QLabel(
            f"{project.width} x {project.height}, {project.rate:.5g} fps, {format_time(project.duration)}"
            + (f", {count} layers" if count != 1 else ""))

        form = QFormLayout()
        form.addRow("Exporting", self.part_label)
        form.addRow("Format", self.format_box)
        form.addRow("Quality", self.quality_box)
        form.addRow("Frame rate", self.rate_box)
        form.addRow("Method", self.exact_button)
        form.addRow("", self.fast_button)
        form.addRow("", self.mode_label)
        self.speed_label = QLabel(wordWrap=True)
        if self._remap:
            form.addRow("Speed", self.speed_label)
        if self._flow:
            form.addRow("Optical Flow", self.flow_label)
            if self._flow.use_rife:
                form.addRow("AI quality", self.model_box)
        form.addRow("Encoder", self.encoder_label)

        buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        self.save_button = buttons.addButton("Save As...", QDialogButtonBox.AcceptRole)
        self.save_button.setDefault(True)
        self.save_button.clicked.connect(self._save_as)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(buttons)

        self.format_box.currentIndexChanged.connect(self._refresh)
        self.rate_box.currentIndexChanged.connect(self._refresh)
        self.fast_button.clicked.connect(lambda: self._choose_method(True))
        self.exact_button.clicked.connect(lambda: self._choose_method(False))
        encoders.ready.connect(self._refresh)
        self._check = _SourceCheck(self)
        self._check.done.connect(self._on_source)
        if layer:
            self._check.start(layer.path, self._start)
        self._refresh()

    @property
    def format(self) -> Format:
        return FORMATS[self.format_box.currentIndex()]

    @property
    def fast(self) -> bool:
        """Fast only counts while it is possible for the chosen format."""
        return self._wants_fast and self._can_copy

    @property
    def _can_copy(self) -> bool:
        return self._layer is not None and self._flow is None and self._remap is None and self._source is not None and self.format.can_copy(self._source)

    def _choose_method(self, fast: bool):
        self._wants_fast = fast
        self._refresh()

    def _on_source(self, source: SourceInfo | None, keyframe: float):
        self._source, self._keyframe = source, keyframe
        self._source_failed = source is None
        self._refresh()

    def _refresh(self):
        source = self._source
        can_copy = self._can_copy
        self.fast_button.setEnabled(can_copy)
        (self.fast_button if self.fast else self.exact_button).setChecked(True)
        self.quality_box.setEnabled(not self.fast)
        self.rate_box.setEnabled(not self.fast and self.format.codec != "gif")  # those have their own
        self.save_button.setEnabled((source is not None or not self._layer) and self._encoders.checked)

        if self._source_failed:
            note = "This file could not be read, so it can't be exported. Details are in the log."
        elif not self._layer:
            note = "The layers are combined, so the video is re-encoded."
            if self._project.rate > 60.5 and self.format.codec != "gif" and not self.rate_box.currentData():
                note += " Many phones play videos with more than 60 fps in slow motion."
            if self.format.codec == "gif" and self._length > LONG_GIF_S:
                note = "GIFs this long get very large. Consider a shorter project."
        elif source is None:
            note = "Checking the video..."
        elif self._remap:
            note = "Fast isn't possible with speed changes, so Frame-accurate is used."
        elif self._flow:
            note = "Fast isn't possible with Optical Flow, so Frame-accurate is used."
        elif not can_copy:
            note = "Fast isn't possible here because the format changes, so Frame-accurate is used."
            same = next((f.label for f in FORMATS if f.can_copy(source)), None)
            if same:
                note += f" To use Fast, choose {same}."
        elif self.fast and self._start - self._keyframe > self._frame / 2:
            note = (f"Fast will start at {format_time(self._keyframe)}, which is "
                    f"{self._start - self._keyframe:.2f} seconds before your Start. The end may be a few frames off.")
        elif self.fast and self._trimmed:
            note = "Fast can start exactly at your Start. The end may be a few frames off."
        elif self.format.codec == "gif" and self._length > LONG_GIF_S:
            note = "GIFs this long get very large. Consider trimming to a few seconds."
        else:
            note = ""
        if not note and self._project.rate > 60.5 and self.format.codec != "gif" and (self.fast or not self.rate_box.currentData()):
            note = "Many phones play videos with more than 60 fps in slow motion."
        self.mode_label.setText(note)

        loses_color = source is not None and (source.hdr or source.ten_bit)
        if self._remap:
            curve = self._remap.curve
            text = f"{curve.speed_at(self._start):g}x" if curve.is_constant else "Speed ramp"
            text += f". The result is {format_time(self._length)} long"
            if loses_color and not self._flow:
                text += ". This is HDR or 10-bit video. It becomes 8-bit, so colors may look different."
            self.speed_label.setText(text)
        if self._flow:
            rate = flow_rate(self._flow.rate, self.format)
            if self.format.codec != "gif":
                rate = min(rate, self.rate_box.currentData() or rate)
            text = f"{rate} fps"
            if rate < self._flow.rate:
                text += " (the limit for GIF)"
            if not self._flow.use_rife and (self._remap or not self._layer):
                text += ". The AI engine isn't available, so frames are blended instead."
            elif not self._flow.use_rife:
                text += ". The AI engine isn't available, so FFmpeg's slower, lower-quality method is used."
            elif loses_color:
                text += ". This is HDR or 10-bit video. It becomes 8-bit, so colors may look different."
            self.flow_label.setText(text)

        if self.fast:
            self.encoder_label.setText(describe("copy"))
        elif not self._encoders.checked:
            self.encoder_label.setText("Checking the graphics card...")
        else:
            encoder = self._encoders.choices(self.format.codec)[0]
            slow = " - graphics cards have no VP9 encoder, so this is slower" if self.format.codec == "vp9" else ""
            if self.format.codec in HARDWARE and encoder not in HARDWARE[self.format.codec] and self._encoders.driver_needed:
                slow = f" - update the NVIDIA driver ({self._encoders.driver_needed} or newer) for much faster exports"
            self.encoder_label.setText(describe(encoder) + slow)

    def _save_as(self):
        kind = self.format
        folder = self._settings.get("export_folder")
        if not os.path.isdir(folder):
            folder = self._folder
        name = f"{self._name} - {'trimmed' if self._trimmed else 'export'}{kind.extension}"
        output, _ = QFileDialog.getSaveFileName(
            self, "Save As", os.path.join(folder, name), f"{kind.label} (*{kind.extension})")
        if output:
            self.accept_output(output)

    def accept_output(self, output: str):
        output = os.path.abspath(output)
        if not output.lower().endswith(self.format.extension):
            output += self.format.extension
            # Windows only asked about the name without the ending.
            if os.path.exists(output) and QMessageBox.question(
                    self, "Export", f"{output}\n\nalready exists. Replace it?") != QMessageBox.Yes:
                return
        used = {layer.path for layer in everything(self._project) if layer.path} | set(self._project.media)
        if os.path.exists(output) and any(os.path.exists(path) and os.path.samefile(output, path) for path in used):
            QMessageBox.warning(self, "Export", "That file is used in this project. Choose another name.")
            return
        self._settings.set("export_folder", os.path.dirname(output))
        self._settings.set("export_format", self.format.key)
        self._settings.set("export_quality", self.quality_box.currentIndex())
        self._settings.set("export_fast", self._wants_fast)
        flow = self._flow
        if flow and flow.use_rife:
            self._settings.set("flow_model", self.model_box.currentData())
            flow = dataclasses.replace(flow, model=self.model_box.currentData())
        most = self.rate_box.currentData() if self.rate_box.isEnabled() else 0
        if self._project.rate > 60.5 and self.rate_box.isEnabled():
            self._settings.set("export_rate", most)
        if not self._layer or most:
            self.request = RenderRequest(
                project=self._project, sounds=self._sounds, output=output, format=self.format,
                quality=self.quality_box.currentIndex(), flow=flow, mute_below=self._settings.get("mute_below"),
                masks=self._masks, shutter=Shutter.of(self._settings), most=most)
            self.accept()
            return
        self.request = ExportRequest(
            source=self._source, output=output, format=self.format, quality=self.quality_box.currentIndex(),
            fast=self.fast, start=self._start, end=self._end, duration=self._duration, frame=self._frame,
            fast_start=self._keyframe, flow=flow, remap=self._remap)
        self.accept()
