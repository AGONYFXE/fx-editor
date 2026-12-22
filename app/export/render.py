"""Exports a project with layers: draws every frame on the graphics card and
hands it to FFmpeg."""
import logging
import math
import os
import queue
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from fractions import Fraction

import moderngl
import numpy as np

from app.common.dependencies import find_ffmpeg_tool
from app.engine.compositor import Compositor
from app.engine.motion_blur import Shutter
from app.engine.frames import Frames, Unreadable
from app.engine.sound import RATE, Sounds, mix
from app.export.command import GIF_MAX_FLOW_RATE, _gif_commands, _container_args
from app.export.encoders import order
from app.export.formats import AUDIO_KBPS, GIF_LEVELS, Format, nvidia_level, video_args
from app.export.job import ExportJob, _Cancelled, _Failed
from app.export.source import read_source
from app.interpolation.client import FlowError, FlowWorker
from app.interpolation.plan import SCALING, FlowOptions, color_filter, even, make_job, raw_input
from app.project.comps import nested
from app.project.model import Layer, Project
from app.roto.shown import ShownMasks
from app.roto.store import MaskStore
from app.timeline.speed import SpeedCurve

log = logging.getLogger("export")

# Nearly lossless, for clips that get new frames before the layers are combined.
_MIDDLE = {"h264_nvenc": ["-preset", "p4", *nvidia_level("12")],
           "h264_amf": ["-usage", "transcoding", "-quality", "quality", "-rc", "cqp", "-qp_i", "12", "-qp_p", "12",
                        "-qp_b", "12"],
           "libx264": ["-preset", "veryfast", "-crf", "12"]}
_SOUND_BLOCK = RATE * 10
_SAME = 0.02  # frames per second


def in_use(project: Project) -> list[Layer]:
    """Layers that can be seen or heard."""
    return [layer for layer in project.layers
            if layer.has_picture and layer.visible and (layer.most("opacity") > 0 or layer.link and layer.link.opacity)
            and not (layer.kind == "light" and layer.most("power") <= 0)
            and (layer.kind != "adjust" or layer.blend != "normal" or any(effect.on for effect in layer.effects))
            or layer.has_sound and layer.audible and layer.loud]


def flow_needed(layer: Layer, project: Project) -> bool:
    """Not if the clip already has enough frames. The same rate does need it:
    recordings often contain repeated frames to replace."""
    return (layer.kind == "video" and layer.flow
            and (layer.rate <= 0 or project.rate > layer.rate * layer.slowest - 0.5))


def plain_layer(project: Project) -> Layer | None:
    """The clip, if the project is nothing but one untouched video, apart from
    cuts and speed. It can be exported straight from its file, which keeps
    everything of the original and allows copying."""
    layers = in_use(project)
    if len(layers) != 1 or layers[0].kind != "video":
        return None
    layer = layers[0]
    standard = (layer.visible and not layer.deep and not layer.moves and not layer.remap and not layer.cut_out and layer.start < project.frame / 2 and layer.blend == "normal" and layer.opacity == 100
                and layer.scale_x == 100 and layer.scale_y == 100 and not layer.rotation % 360
                and not (layer.x or layer.y) and not layer.steady.mode and not layer.follow and not layer.link
                and not any(effect.on for effect in layer.effects)
                and not (layer.crop_left or layer.crop_top or layer.crop_right or layer.crop_bottom)
                and (not layer.has_sound or layer.audible and layer.volume == 100))
    same_size = abs(layer.width - project.width) <= 1 and abs(layer.height - project.height) <= 1
    same_rate = flow_needed(layer, project) or abs(project.rate - layer.rate) <= max(_SAME, layer.rate * 0.005)
    return layer if standard and same_size and same_rate else None


@dataclass(frozen=True)
class RenderRequest:
    project: Project
    sounds: Sounds
    output: str
    format: Format
    quality: int
    flow: FlowOptions | None  # how to make new frames, for the clips that want them
    mute_below: float
    fast: bool = False
    remap: None = None
    masks: MaskStore | None = None  # of the Roto Brush
    shutter: Shutter = Shutter()  # for motion blur
    most: float = 0  # frames per second, if the project has more

    @property
    def length(self) -> float:
        return self.project.frames / self.project.rate

    @property
    def uses_rife(self) -> bool:
        return bool(self.flow and self.flow.use_rife)

    @property
    def rate(self) -> Fraction:
        rate = min(self.project.rate, self.most or self.project.rate)
        if self.format.codec == "gif":
            limit = GIF_MAX_FLOW_RATE if self.flow else GIF_LEVELS[self.quality][0]
            rate = min(rate, limit)
        return Fraction(rate).limit_denominator(1001)

    @property
    def size(self) -> tuple[int, int]:
        width, height = self.project.width, self.project.height
        if self.format.codec == "gif":
            scale = min(1.0, GIF_LEVELS[self.quality][1] / max(width, height))
            return max(1, round(width * scale)), max(1, round(height * scale))
        return even(width), even(height)


class RenderJob(ExportJob):
    def __init__(self, request: RenderRequest, encoders: list[str], parent=None):
        super().__init__(request, encoders, parent)
        self._folder = None
        self._middles: dict[int, str] = {}  # clips with new frames, by layer
        self._simple = False  # the AI engine failed
        self._masks = ShownMasks(request.masks) if request.masks else None

    def _run(self) -> None:
        try:
            with tempfile.TemporaryDirectory(prefix="videoplayer_", ignore_cleanup_errors=True) as folder:
                self._folder = folder
                super()._run()
        except Exception:
            log.exception("Export failed")
            self.failed.emit("The video could not be exported.")
        finally:
            if self._masks:
                self._masks.close()

    def _check(self) -> None:
        with self._lock:
            if self._cancel:
                raise _Cancelled

    def _export_with(self, encoder: str, partial: str, temp: str) -> None:
        request = self.request
        remade = [(layer, method) for layer in nested(request.project, True) if (method := self._method(layer))]
        total = request.length + 3 * sum(layer.length for layer, _ in remade) or 1
        done = 0.0
        for layer, _ in remade:
            part = 3 * layer.length / total
            if layer.id not in self._middles:  # kept when another encoder is tried
                self._make_middle(layer, done, part)
            done += part
        sound = self._write_sound(temp) if request.format.audio else None
        self._check()
        if request.format.codec == "gif":
            middle = os.path.join(temp, "frames.mkv")
            self._draw(["-c:v", "ffv1", "-pix_fmt", "bgr0", middle], None, done, (1 - done) * 0.7)
            commands = _gif_commands(request, ["-i", middle], request.rate, [], partial, os.path.join(temp, "palette.png"))
            for index, command in enumerate(commands):
                self._run_pass(command, done + (1 - done) * (0.7 + 0.15 * index), (1 - done) * 0.15, index == 1)
            return
        encode = ["-map", "0:v:0", "-vf", f"scale=out_color_matrix=bt709:out_range=tv:{SCALING},format=yuv420p,setsar=1,"
                  "setparams=range=tv:colorspace=bt709:color_primaries=bt709:color_trc=bt709",
                  *video_args(encoder, request.quality, False)]
        if request.format.extension == ".avi":
            encode += ["-bf", "0"]  # AVI can't store reordered frames properly
        if sound:
            encode += ["-map", "1:a:0", "-c:a", request.format.audio, "-b:a", f"{AUDIO_KBPS[request.quality]}k"]
        self._draw([*encode, *_container_args(request), partial], sound, done, 1 - done)

    # --- clips that get new frames first ---

    def _method(self, layer: Layer) -> str:
        if layer.kind != "video" or not layer.visible:
            return ""
        if self.request.flow and flow_needed(layer, self.request.project):
            return "rife" if self.request.uses_rife and not self._simple else "blend"
        return "blend" if layer.blend_frames and not layer.flow and layer.slowest < 1 - 1e-6 else ""

    def _make_middle(self, layer: Layer, offset: float, share: float) -> None:
        source = read_source(layer.path)
        width, height = (even(size) for size in source.display_size)
        rate = Fraction(self.request.project.rate).limit_denominator(1001)
        first, last = layer.footage
        curve = SpeedCurve(layer.slowest) if layer.remap else layer.curve  # it is put in order when the layers are drawn
        count = max(1, math.ceil(curve.output_length(first, last) * rate - 0.01))
        table = None if curve.is_normal else curve.table(first, last)
        path = os.path.join(self._folder, f"clip{layer.id}.mp4")
        flow, encoder, encoders = self.request.flow, 0, order("h264")
        while True:
            method = self._method(layer)
            name = encoders[encoder]
            options = _MIDDLE[name]
            job = make_job(source, width, height, first, count, rate,
                           [*raw_input(width, height, rate), "-vf", color_filter(source), "-c:v", name, *options,
                            "-pix_fmt", "yuv420p", "-g", "60", "-video_track_timescale",
                            str(rate.numerator * 100), path], method, table)
            log.info("Making new frames for %s: %s", layer.name, method)
            with self._lock:
                if self._cancel:
                    raise _Cancelled
                worker = self._process = FlowWorker(flow.model, flow.gpu, flow.helpers) if method == "rife" \
                    else FlowWorker("", 0, 0)
            try:
                worker.run(job, lambda ready, all: self.progress.emit(offset + share * ready / all, -1.0))
                self._middles[layer.id] = path
                return
            except FlowError as error:
                self._check()
                if error.kind == "encoder" and encoder + 1 < len(encoders):
                    encoder += 1
                elif error.kind == "engine" and method == "rife":
                    log.error("RIFE failed, continuing without it: %s", error)
                    self._simple = True
                    self.flow_fell_back.emit()
                else:
                    raise _Failed(str(error)) from error
            finally:
                worker.kill()
                with self._lock:
                    self._process = None

    # --- sound ---

    def _write_sound(self, temp: str) -> str | None:
        request, project = self.request, self.request.project
        if not any(layer.has_sound and layer.audible and layer.loud for layer in project.layers):
            return None
        request.sounds.complete(project, request.mute_below, lambda: self._cancel)
        self._check()
        path, total = os.path.join(temp, "sound.raw"), round(request.length * RATE)
        with open(path, "wb") as file:
            for begin in range(0, total, _SOUND_BLOCK):
                self._check()
                block = mix(project, request.sounds, begin / RATE, min(_SOUND_BLOCK, total - begin), request.mute_below)
                file.write((block * 32767).astype(np.int16).tobytes())
        return path

    # --- pictures ---

    def _draw(self, encode: list[str], sound: str | None, offset: float, share: float) -> None:
        request, project = self.request, self.request.project
        rate, (width, height) = request.rate, request.size
        frames = max(1, math.ceil(request.length * rate - 0.01))
        tool = find_ffmpeg_tool("ffmpeg")
        if tool is None:
            raise _Failed("ffmpeg.exe is missing from the bin folder")
        command = [str(tool), "-hide_banner", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgba",
                   "-s", f"{width}x{height}", "-r", str(rate), "-i", "pipe:0"]
        if sound:
            command += ["-f", "s16le", "-ar", str(RATE), "-ac", "2", "-i", sound]
        command += encode
        log.info("Running: %s", subprocess.list2cmdline(command))
        errors = tempfile.TemporaryFile()
        with self._lock:
            if self._cancel:
                raise _Cancelled
            process = self._process = subprocess.Popen(
                command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=errors,
                env={**os.environ, "SVT_LOG": "1"},
                creationflags=subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS)
        # Drawing goes on while FFmpeg takes the previous frames.
        full: queue.Queue = queue.Queue()
        empty: queue.Queue = queue.Queue()
        for _ in range(3):
            empty.put(bytearray(width * height * 4))
        broken = threading.Event()

        def write():
            while (buffer := full.get()) is not None:
                if not broken.is_set():
                    try:
                        process.stdin.write(buffer)
                    except (OSError, ValueError):
                        broken.set()
                empty.put(buffer)

        writer = threading.Thread(target=write, name="export-writer", daemon=True)
        writer.start()
        # With fewer frames each one lasts longer, and so does its motion blur.
        longer = 1.0 if request.format.codec == "gif" else max(1.0, float(project.rate / rate))
        shutter = request.shutter._replace(angle=request.shutter.angle * longer, phase=request.shutter.phase * longer)
        layers = Frames(self._masks, self._middles, shutter=shutter)
        context = moderngl.create_context(standalone=True, require=330)
        compositor = Compositor(context)
        started = time.monotonic()
        try:
            for number in range(frames):
                if broken.is_set() or self._cancel:
                    break
                # Between two frames of the project, its frame that has begun counts.
                seconds = math.floor(float(number / rate) * project.rate + 0.01) / project.rate
                compositor.compose((width, height), (project.width, project.height), layers.items(project, seconds))
                buffer = empty.get()
                compositor.read_into(buffer)
                full.put(buffer)
                if number % 8 == 7 or number == frames - 1:
                    ready, elapsed = (number + 1) / frames, time.monotonic() - started
                    self.progress.emit(offset + share * ready, elapsed * (1 - ready) / ready if elapsed > 1 else -1.0)
        except BaseException as error:
            process.kill()
            if isinstance(error, Unreadable):
                raise _Failed(str(error)) from error
            raise
        finally:
            full.put(None)
            writer.join()
            compositor.release()
            context.release()
            layers.close(3)
            try:
                process.stdin.close()
            except OSError:
                pass
            code = process.wait()
            with self._lock:
                self._process = None
            errors.seek(0)
            detail = errors.read().decode("utf-8", "replace").strip()[-2000:]
            errors.close()
        self._check()
        if code or broken.is_set():
            raise _Failed(detail or f"FFmpeg stopped with code {code}")
