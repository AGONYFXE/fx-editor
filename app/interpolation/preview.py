"""Renders the Optical Flow preview of all clips in the background.

A video is divided into pieces of two seconds, or shorter ones where it is
slowed down a lot or the speed changes. Slow parts get more frames for each
second of video, so that enough are left over once they are slowed down.
Finished pieces are kept in the disk cache. The decoders use them where they
exist and the original video everywhere else (see `segment_at`).
"""
import logging
import math
import os
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

import numpy as np
from PySide6.QtCore import QObject, Signal

from app.cache.store import DiskCache, source_key
from app.engine.decoder import Segment
from app.export.encoders import order
from app.export.formats import nvidia_level
from app.export.source import SourceInfo, read_source
from app.interpolation.client import FlowError, FlowWorker
from app.interpolation.plan import PREVIEW_MODEL, color_filter, even, frame_count, make_job, raw_input
from app.timeline.speed import SpeedCurve

log = logging.getLogger("flow")

PIECE_S = 2.0
RENDER_VERSION = 3  # raise this when the picture changes for the same settings
SMALL = 360  # videos this small are not halved
SHARP = 1080  # the sharp preview is at most this high

_ENCODERS = {
    "h264_nvenc": ["-c:v", "h264_nvenc", "-preset", "p3", *nvidia_level("20"), "-bf", "0"],
    "h264_amf": ["-c:v", "h264_amf", "-usage", "transcoding", "-quality", "balanced", "-rc", "cqp",
     "-qp_i", "20", "-qp_p", "20", "-bf", "0"],
    "libx264": ["-c:v", "libx264", "-preset", "veryfast", "-crf", "17", "-bf", "0"],
}


@dataclass(frozen=True)
class FlowClip:
    """A clip that has Optical Flow."""
    id: int
    path: str
    duration: float
    rate: int
    curve: SpeedCurve
    first: float
    last: float
    start: float = 0.0  # on the timeline; earlier clips go first


@dataclass(frozen=True)
class PreviewSettings:
    gpu: int
    helpers: int
    sharp: bool = True


class Piece(NamedTuple):
    start: float
    length: float
    rate: int  # frames per second of original video


class Job(NamedTuple):
    path: str
    piece: Piece


# Frames for each second of video, compared to the target rate. Fixed steps, so
# that small changes of speed can keep using the same pieces.
_FACTORS = (0.25, 0.5, 0.75, 1, 1.5, 2, 3, 4, 6, 8, 10, 12, 16, 20)


def _factor(speed: float) -> float:
    return next((factor for factor in _FACTORS if factor * speed > 0.97), _FACTORS[-1])


def plan_pieces(curve: SpeedCurve, rate: int, start: float, end: float, duration: float) -> list[Piece]:
    """The pieces needed to play from start to end."""
    pieces = []
    first = int(start / PIECE_S)
    for number in range(first, max(first + 1, math.ceil(end / PIECE_S - 0.001))):
        begin = number * PIECE_S
        stop = min(begin + PIECE_S, duration)
        if stop - begin < 0.001:
            break
        speeds = curve.speeds(np.linspace(begin, stop, 41))
        if speeds.max() < speeds.min() * 1.05:
            parts = 1 if _factor(speeds.min()) <= 2 else 4
        else:
            parts = 8
        length = PIECE_S / parts
        for part in range(parts):
            place = begin + part * length
            if stop - place < 0.001 or parts > 1 and (place + length <= start or place >= end):
                continue
            size = min(length, stop - place)
            factor = _factor(curve.speed_at(place + size / 2))
            pieces.append(Piece(place, size, max(1, round(rate * factor))))
    return pieces


def preview_size(source: SourceInfo, sharp: bool) -> tuple[int, int]:
    width, height = source.display_size
    if sharp:
        divide = max(1.0, min(width, height) / SHARP)
    else:
        divide = 2 if min(width, height) > SMALL else 1
    return even(width / divide), even(height / divide)


class FlowPreview(QObject):
    changed = Signal()
    failed = Signal(str)

    def __init__(self, cache: DiskCache, parent=None):
        super().__init__(parent)
        self._cache = cache
        self._wake = threading.Condition()
        self._settings: PreviewSettings | None = None
        self._generation = 0
        self._clips: dict[int, FlowClip] = {}
        self._ready: dict[Job, str] = {}
        self._bad: set[Job] = set()
        self._looked: set[Job] = set()  # known to be on disk, or not
        self._wanted: list[Job] = []  # in the order of the timeline
        self._pieces: dict[int, list[Piece]] = {}
        self.stalled = ""  # why rendering stopped early
        self.focus = 0.0  # where the viewer is; rendered first
        self._suspended = False
        self._waits = False  # another cache is working
        self._closing = False
        self._worker: FlowWorker | None = None
        self._thread = threading.Thread(target=self._run, name="flow-preview", daemon=True)
        self._thread.start()

    # --- called by the window ---

    def configure(self, settings: PreviewSettings | None, clips: list[FlowClip] = ()) -> None:
        with self._wake:
            clips = {clip.id: clip for clip in clips} if settings else {}
            if settings != self._settings:
                self._settings = settings
                self._generation += 1
                self._ready, self._bad, self._looked = {}, set(), set()
                self._stop_worker()
            elif clips == self._clips:
                return
            self._clips = clips
            self._pieces = {
                clip.id: plan_pieces(clip.curve, clip.rate, clip.first, clip.last, clip.duration)
                for clip in sorted(clips.values(), key=lambda clip: clip.start)}
            self._wanted = list(dict.fromkeys(
                Job(clips[i].path, piece) for i, pieces in self._pieces.items() for piece in pieces))
            self.stalled = ""
            self._wake.notify()

    def retry(self) -> None:
        """After the cache limit changed."""
        with self._wake:
            self.stalled = ""
            self._wake.notify()

    def forget(self, files: set[str] | None = None) -> bool:
        """Drops pieces whose files are gone: the given ones, or after a look
        on disk. True if there were any."""
        with self._wake:
            gone = [job for job, file in self._ready.items()
                    if (file in files if files is not None else not os.path.exists(file))]
            for job in gone:
                del self._ready[job]
            self._wake.notify()
            return bool(gone)

    def files_in_use(self) -> set[str]:
        with self._wake:
            return {self._ready[job] for job in self._wanted if job in self._ready}

    def segment_at(self, clip_id: int, path: str, seconds: float) -> Segment:
        """Which file has the pictures for a moment of a clip's source."""
        with self._wake:
            begin, end = 0.0, float("inf")
            for piece in self._pieces.get(clip_id, ()):
                file = self._ready.get(Job(path, piece))
                if not file:
                    continue
                stop = piece.start + piece.length
                if piece.start <= seconds + 0.0005 < stop:
                    return Segment(file, piece.start, piece.start, stop, piece.rate)
                if stop <= seconds + 0.0005:
                    begin = max(begin, stop)
                elif piece.start > seconds:
                    end = min(end, piece.start)
            return Segment(path, 0.0, begin, end)

    def look(self, clip_id: int, path: str, times: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """For moments of a clip's source: a number for the file that is used (0: the
        original), and whether a better one is still to come."""
        names, waiting = np.zeros(len(times), np.int64), np.zeros(len(times), bool)
        with self._wake:
            if clip_id not in self._clips:
                return names, ~waiting
            for piece in self._pieces[clip_id]:
                job = Job(path, piece)
                here = (times + 0.0005 >= piece.start) & (times + 0.0005 < piece.start + piece.length)
                if job in self._ready:
                    names[here] = hash(self._ready[job]) or 1
                elif job not in self._bad and not self.stalled:
                    waiting[here] = True
        return names, waiting

    def ready_ranges(self, clip_id: int) -> list[tuple[float, float]]:
        """The parts of a clip's source that are ready, in order."""
        ranges: list[tuple[float, float]] = []
        with self._wake:
            clip = self._clips.get(clip_id)
            for piece in self._pieces.get(clip_id, ()):
                if Job(clip.path, piece) in self._ready:
                    start, end = max(piece.start, clip.first), min(piece.start + piece.length, clip.last)
                    if ranges and start - ranges[-1][1] < 0.001:
                        ranges[-1] = (ranges[-1][0], end)
                    else:
                        ranges.append((start, end))
        return ranges

    def set_suspended(self, suspended: bool) -> None:
        """Leaves the graphics card to an export."""
        with self._wake:
            self._suspended = suspended
            if suspended:
                self._stop_worker()
            self._wake.notify()

    def set_waiting(self, waits: bool) -> None:
        """One cache works at a time: no new piece is begun while another one does."""
        with self._wake:
            if waits != self._waits:
                self._waits = waits
                self._wake.notify()

    def close(self) -> None:
        with self._wake:
            self._closing = True
            self._stop_worker()
            self._wake.notify()
        self._thread.join(3)

    @property
    def suspended(self) -> bool:
        return self._suspended

    @property
    def active(self) -> bool:
        return self._settings is not None and bool(self._clips)

    def ready_fraction(self) -> float:
        with self._wake:
            wanted = self._wanted
            done = sum(job in self._ready or job in self._bad for job in wanted)
            return done / len(wanted) if wanted else 0.0

    # --- shared helpers; call with the lock held ---

    def _next_job(self) -> Job | None:
        if not self._settings or self._suspended or self._waits or self.stalled:
            return None
        missing = [job for job in self._wanted if job not in self._ready and job not in self._bad]
        if len(missing) < 2:
            return next(iter(missing), None)
        # What comes after the playhead goes first.
        places = {Job(self._clips[i].path, piece): self._clips[i].start
                  + self._clips[i].curve.output_length(self._clips[i].first, piece.start + piece.length)
                  for i, pieces in self._pieces.items() for piece in pieces}
        return next((job for job in missing if places[job] > self.focus), missing[0])

    def _stop_worker(self) -> None:
        if self._worker:
            self._worker.kill()
            self._worker = None

    # --- background thread ---

    def _run(self) -> None:
        sources: dict[str, tuple[SourceInfo, list]] = {}
        encoder, encoders = 0, order("h264")
        while True:
            with self._wake:
                while True:
                    if self._closing:
                        return
                    look = [job for job in self._wanted if job not in self._looked] if self._settings else []
                    job = self._next_job()
                    if look or job:
                        break
                    self._wake.wait()
                settings, generation = self._settings, self._generation
            partial: Path | None = None
            current = look[0] if look else job
            try:
                def path_of(which: Job) -> Path:
                    key = source_key(which.path)
                    if which.path not in sources or sources[which.path][1] != key:
                        sources[which.path] = read_source(which.path), key
                    width, height = preview_size(sources[which.path][0], settings.sharp)
                    return self._cache.path_for(
                        which.path, [RENDER_VERSION, *key, PREVIEW_MODEL, width, height, *which.piece], ".mp4")

                if look:
                    found = {}
                    for current in look:
                        path = path_of(current)
                        if self._cache.find(path):
                            found[current] = str(path)
                    with self._wake:
                        if generation != self._generation:
                            continue
                        self._looked.update(look)
                        self._ready.update(found)
                    self.changed.emit()
                    continue
                path, piece = path_of(job), job.piece
                source = sources[job.path][0]
                width, height = preview_size(source, settings.sharp)
                if not self._cache.find(path):
                    if self._cache.disk_almost_full():
                        self._stall(generation, "the disk with the cache is almost full")
                        continue
                    partial = self._cache.partial(path)
                    work = make_job(
                        source, width, height, piece.start,
                        frame_count(piece.start, piece.start + piece.length, piece.rate), piece.rate,
                        [*raw_input(width, height, piece.rate), "-vf", color_filter(source),
                         *_ENCODERS[encoders[encoder]], "-g", str(min(60, max(1, piece.rate // 4))), "-pix_fmt", "yuv420p",
                         "-video_track_timescale", str(piece.rate * 1000), str(partial)])
                    worker = self._get_worker(generation, settings)
                    if worker is None:
                        continue
                    worker.run(work)
                    removed = self._cache.keep(partial, path, self.files_in_use())
                    if removed:
                        self.forget(removed)
                    if self._cache.over_limit:
                        self._stall(generation, "the cache is full. Trim the clips, or raise the limit in Settings")
                with self._wake:
                    if generation == self._generation:
                        self._ready[job] = str(path)
                self.changed.emit()
            except FlowError as error:
                self._remove(partial)
                with self._wake:
                    if generation != self._generation or self._suspended or self._closing:
                        continue  # we stopped it ourselves
                    if error.kind == "encoder" and encoder + 1 < len(encoders):
                        encoder += 1
                        log.warning("Preview encoder failed, trying the next one: %s", error)
                        continue
                    if error.kind != "engine":
                        # For example, sound that goes on after the last picture.
                        log.warning("Preview piece %s skipped: %s", current, error)
                        self._bad.add(current)
                        skipped = True
                    else:
                        log.error("Optical flow preview failed: %s", error)
                        self._settings = None
                        self._stop_worker()
                        skipped = False
                if skipped:
                    self.changed.emit()
                else:
                    self.failed.emit("The AI engine stopped working")
            except Exception:
                log.exception("Optical flow preview failed")
                self._remove(partial)
                with self._wake:  # only this file; the other clips go on
                    if generation == self._generation:
                        bad = [job for job in self._wanted if job.path == current.path]
                        self._bad.update(bad)
                        self._looked.update(bad)
                self.changed.emit()

    def _stall(self, generation: int, reason: str) -> None:
        with self._wake:
            if generation != self._generation:
                return
            self.stalled = reason
        log.warning("Preview stopped: %s", reason)
        self.changed.emit()

    def _get_worker(self, generation: int, settings: PreviewSettings) -> FlowWorker | None:
        with self._wake:
            if generation != self._generation or self._suspended or self._closing:
                return None
            if self._worker is None:
                self._worker = FlowWorker(PREVIEW_MODEL, settings.gpu, settings.helpers)
            return self._worker

    @staticmethod
    def _remove(path: Path | None) -> None:
        if path:
            try:
                os.remove(path)
            except OSError:
                pass
