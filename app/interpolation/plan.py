"""Describes optical flow work for the helper process."""
import math
from dataclasses import dataclass

from app.common.dependencies import find_ffmpeg_tool
from app.export.source import SourceInfo

PREVIEW_MODEL = "rife-v4.25-lite"
EXPORT_MODELS = (
    ("rife-v4.25", "Standard (RIFE 4.25)"),
    ("rife-v4.25-heavy", "Max quality (RIFE 4.25 heavy, slower)"),
)
SAMPLE_RATE = 48000
MARGIN_S = 0.3  # extra video read on both sides, for the neighbouring frames
SCALING = "flags=bicubic+accurate_rnd+full_chroma_int"


@dataclass(frozen=True)
class FlowOptions:
    rate: int  # target frames per second
    model: str = EXPORT_MODELS[0][0]
    gpu: int = 0
    helpers: int = 2
    use_rife: bool = True  # False: FFmpeg's minterpolate on the processor


def frame_count(start: float, end: float, rate: int) -> int:
    return max(1, math.ceil((end - start) * rate - 0.01))


def even(value: float) -> int:
    return max(2, int(value) // 2 * 2)


def raw_input(width: int, height: int, rate) -> list[str]:
    """FFmpeg input arguments for the frames the helper sends."""
    return ["-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{width}x{height}", "-r", str(rate), "-i", "pipe:0"]


def color_filter(source: SourceInfo) -> str:
    """Back from RGB to the source's own kind of color, labelled the same."""
    tags = [f"range=tv:colorspace={source.matrix}"]
    if source.transfer:
        tags.append(f"color_trc={source.transfer}")
    if source.primaries:
        tags.append(f"color_primaries={source.primaries}")
    return (f"scale=out_color_matrix={source.matrix}:out_range=tv:{SCALING},format=yuv420p,"
            f"setsar={source.display_sar},setparams={':'.join(tags)}")


def _ffmpeg() -> list[str]:
    tool = find_ffmpeg_tool("ffmpeg")
    if tool is None:
        raise FileNotFoundError("ffmpeg.exe is missing from the bin folder")
    return [str(tool), "-hide_banner", "-loglevel", "error"]


def make_job(source: SourceInfo, width: int, height: int, start: float, count: int, rate,
             encode: list[str], method: str = "rife", table=None) -> dict:
    """`encode` is everything after the ffmpeg program name. `table` has the
    matching moments of a speed curve (see SpeedCurve.table)."""
    base = _ffmpeg()
    end = start + count / rate if table is None else float(table[0][-1])
    seek = max(0.0, start - MARGIN_S)
    decode = [*base, "-nostdin"]
    if seek > 0:
        decode += ["-ss", f"{seek:.6f}"]
    decode += [
        "-t", f"{end + MARGIN_S - seek:.6f}", "-i", source.path, "-map", "0:v:0",
        # Every frame's time in microseconds and scene score go to stderr.
        "-vf", "settb=AVTB,scdet=t=10,metadata=mode=print:file='pipe\\:2':direct=1,"
               f"scale={width}:{height}:in_color_matrix={source.matrix}:{SCALING},format=bgr24",
        "-fps_mode", "passthrough", "-f", "rawvideo", "pipe:1"]
    job = {"type": "video", "method": method, "decode": decode, "decode_offset": seek,
           "encode": [*base, "-y", *encode], "width": width, "height": height, "start": start, "count": count,
           "rate": float(rate)}
    return job if table is None else {**job, **_times(table)}


def _times(table) -> dict:
    return {"source_times": table[0].tolist(), "output_times": table[1].tolist()}


def make_sound_job(source: SourceInfo, table, mute_below: float, raw: str, output: str) -> dict:
    """Stretches the sound between the table's first and last moment."""
    start, end = float(table[0][0]), float(table[0][-1])
    decode = [*_ffmpeg(), "-nostdin", "-y", "-ss", f"{start:.6f}", "-t", f"{end - start + 0.1:.6f}",
              "-i", source.path, "-map", f"0:a:{source.audio_index}", "-af", "aresample=async=1:first_pts=0",
              "-ar", str(SAMPLE_RATE), "-f", "s16le", raw]
    return {"type": "sound", "decode": decode, "raw": raw, "output": output, "channels": source.audio_channels,
            "sample_rate": SAMPLE_RATE, "mute_below": mute_below, **_times(table)}
