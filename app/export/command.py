"""Builds the FFmpeg commands for an export."""
import math
import os
from dataclasses import dataclass
from fractions import Fraction

from app.export.formats import AUDIO_KBPS, GIF_LEVELS, Format, video_args
from app.export.source import SourceInfo
from app.interpolation.plan import (
    SAMPLE_RATE, FlowOptions, color_filter, even, frame_count, make_job, make_sound_job, raw_input)
from app.timeline.speed import Remap

GIF_MAX_FLOW_RATE = 30
MAX_PLAIN_RATE = 240


@dataclass(frozen=True)
class ExportRequest:
    source: SourceInfo
    output: str
    format: Format
    quality: int  # index into QUALITIES
    fast: bool  # copy without re-encoding
    start: float
    end: float
    duration: float
    frame: float
    fast_start: float = 0.0  # the keyframe a Fast export starts at
    flow: FlowOptions | None = None  # optical flow, if it is on
    remap: Remap | None = None  # speed changes, if there are any

    @property
    def length(self) -> float:
        if self.remap:
            return self.remap.curve.output_length(self.start, self.end)
        return self.end - (self.fast_start if self.fast else self.start)

    @property
    def uses_rife(self) -> bool:
        return self.flow is not None and self.flow.use_rife

    @property
    def uses_helper(self) -> bool:
        return self.uses_rife or self.remap is not None


def _seconds(value: float) -> str:
    return f"{max(value, 0.0):.6f}"


def _next_frame(seconds: float, frame: float) -> float:
    """The first frame boundary at or after a time, as the player shows it."""
    return math.ceil(seconds / frame - 0.01) * frame


def _whole_frames(request: ExportRequest) -> tuple[float, float]:
    """Start and end, lined up with the frames."""
    return (_next_frame(request.start, request.frame),
            min(_next_frame(request.end, request.frame), request.duration))


def _input(request: ExportRequest) -> list[str]:
    args = []
    if request.fast:
        begin = request.fast_start
        if begin > 0:
            # Slightly early, so rounding can't skip the keyframe. "-copypriorss 0"
            # below then drops everything before this point, sound included.
            begin -= 0.0005
            args += ["-ss", _seconds(begin)]
        if request.end < request.duration - request.frame / 4:
            args += ["-t", _seconds(request.end - begin)]
    else:
        # A quarter of a frame early on both sides, so that rounding can't
        # drop the first frame or let in one after the end.
        # A typed time can fall between frames, so line up with the frames first.
        begin = max(0.0, _next_frame(request.start, request.frame) - request.frame / 4)
        if begin > 0:
            args += ["-ss", _seconds(begin)]
        if request.end < request.duration - request.frame / 4:
            args += ["-t", _seconds(_next_frame(request.end, request.frame) - request.frame / 4 - begin)]
    return args + ["-i", request.source.path]


def _container_args(request: ExportRequest) -> list[str]:
    args = ["-sn", "-dn", "-map_chapters", "-1"]
    if request.format.extension in (".mp4", ".mov"):
        args += ["-movflags", "+faststart", "-write_tmcd", "0"]  # no extra timecode track
        codec = request.source.codec if request.fast else request.format.codec
        if codec == "hevc":
            args += ["-tag:v", "hvc1"]  # needed by Apple players and some editors
    return args


def _encode_args(request: ExportRequest, encoder: str, filters: list[str], audio_input: int) -> list[str]:
    """Everything after the inputs, for the video formats."""
    args = ["-map", "0:v:0"]
    if filters:
        args += ["-vf", ",".join(filters)]
    args += video_args(encoder, request.quality, request.source.ten_bit and not request.uses_helper)
    if request.format.extension == ".avi":
        args += ["-bf", "0"]  # AVI can't store reordered frames properly
    if request.format.audio and request.source.audio_index is not None:
        args += ["-map", f"{audio_input}:a:{request.source.audio_index}", "-c:a", request.format.audio,
                 "-b:a", f"{AUDIO_KBPS[request.quality]}k"]
        if request.source.audio_channels > 2 and request.format.audio != "aac":
            args += ["-ac", "2"]
    return [*args, *_container_args(request)]


def _gif_commands(request: ExportRequest, source_args: list[str], rate: int, first_filters: list[str],
                  output: str, palette: str) -> list[list[str]]:
    size = GIF_LEVELS[request.quality][1]
    scale = ",".join([*first_filters, f"fps={rate}",
                      f"scale=w='min({size},iw)':h='min({size},ih)'"
                      ":force_original_aspect_ratio=decrease:flags=lanczos", "setsar=1"])
    # Two passes: choosing colors in one would keep every frame in memory.
    return [
        [*source_args, "-map", "0:v:0", "-vf", f"{scale},palettegen=stats_mode=diff",
         "-frames:v", "1", "-update", "1", palette],
        [*source_args, "-i", palette, "-lavfi",
         f"[0:v:0]{scale}[v];[v][1:v]paletteuse=dither=sierra2_4a:diff_mode=rectangle", output],
    ]


def flow_rate(wanted: int, kind: Format) -> int:
    return min(wanted, GIF_MAX_FLOW_RATE) if kind.codec == "gif" else wanted


def _gif_rate(request: ExportRequest) -> int:
    if request.flow:
        return flow_rate(request.flow.rate, request.format)
    return GIF_LEVELS[request.quality][0]


def build_commands(request: ExportRequest, encoder: str, output: str, temp: str) -> list[list[str]]:
    """FFmpeg arguments for each pass, for exports that don't need the helper.
    Only GIF needs more than one."""
    if request.fast:
        return [[*_input(request), "-map", "0:v:0", "-map", "0:a?", "-c", "copy",
                 "-copypriorss", "0", *_container_args(request), output]]

    filters = []
    is_gif = request.format.codec == "gif"
    if request.flow:
        rate = _gif_rate(request) if is_gif else request.flow.rate
        # It swallows the last few frames, so repeat the last one first and cut the extra off again.
        start, end = _whole_frames(request)
        filters.append("setpts=PTS-STARTPTS,tpad=stop_mode=clone:stop_duration=1,"
                       f"minterpolate=fps={rate}:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1,"
                       f"trim=end_frame={frame_count(start, end, rate)}")
    if is_gif:
        return _gif_commands(request, _input(request), _gif_rate(request), filters, output,
                             os.path.join(temp, "palette.png"))
    if request.source.width % 2 or request.source.height % 2:
        filters.insert(0, "crop=trunc(iw/2)*2:trunc(ih/2)*2")  # these codecs need even sizes
    return [[*_input(request), *_encode_args(request, encoder, filters, 0), output]]


def output_rate(request: ExportRequest) -> int | Fraction:
    """Frames per second of an export that goes through the helper."""
    if request.format.codec == "gif":
        return _gif_rate(request)
    if request.flow:
        return request.flow.rate
    return min(Fraction(1 / request.frame).limit_denominator(1001), Fraction(MAX_PLAIN_RATE))


def build_helper(request: ExportRequest, encoder: str, output: str,
                 temp: str) -> tuple[list[dict], list[list[str]]]:
    """Jobs for the helper process (optical flow and speed changes), and
    FFmpeg passes to run after them."""
    source, remap = request.source, request.remap
    width, height = (even(size) for size in source.display_size)
    start, end = _whole_frames(request)
    table = remap.curve.table(start, end) if remap else None
    length = float(table[1][-1]) if remap else end - start
    is_gif = request.format.codec == "gif"
    rate = output_rate(request)
    count = frame_count(0, length, rate)
    frames = raw_input(width, height, rate)
    method = "rife" if request.uses_rife else "blend" if request.flow or remap.blend else "repeat"
    jobs, after = [], []
    if is_gif:
        # The two GIF passes read the same frames, so store those losslessly first.
        middle = os.path.join(temp, "frames.mkv")
        encode = [*frames, "-c:v", "ffv1", "-pix_fmt", "bgr0", middle]
        after = _gif_commands(request, ["-i", middle], rate, [], output, os.path.join(temp, "palette.png"))
    else:
        sound, sound_filter = [], []
        if request.format.audio and source.audio_index is not None:
            if remap and not remap.curve.is_constant:
                stretched = os.path.join(temp, "stretched.raw")
                jobs.append(make_sound_job(source, table, remap.mute_below, os.path.join(temp, "sound.raw"), stretched))
                sound = ["-f", "s16le", "-ar", str(SAMPLE_RATE), "-ac", str(source.audio_channels), "-i", stretched]
            else:
                sound = ["-ss", _seconds(start), "-t", _seconds(end - start), "-i", source.path]
                if remap:
                    speed = remap.curve.speed_at(start)
                    change = "volume=0," if speed < remap.mute_below else ""
                    sound_filter = ["-af", f"aresample=async=1:first_pts=0,{change}rubberband=tempo={speed:.6f}"
                                           f":pitchq=quality,apad,atrim=end={length:.6f}"]
        encode = [*frames, *sound, *_encode_args(request, encoder, [color_filter(source)], 1), *sound_filter, output]
    jobs.append(make_job(source, width, height, start, count, rate, encode, method, table))
    return jobs, after
