"""Facts about a source video, read with ffprobe."""
import json
import os
import subprocess
from dataclasses import dataclass

from app.common.dependencies import find_ffmpeg_tool

PROBE_TIMEOUT_S = 30


@dataclass(frozen=True)
class SourceInfo:
    path: str
    codec: str
    width: int
    height: int
    ten_bit: bool
    start_time: float  # the first timestamp in the file; usually 0
    audio_index: int | None  # position among the audio tracks of the one that plays
    audio_channels: int
    rotation: int = 0  # degrees the player turns the picture
    sar: str = "1/1"  # shape of one pixel
    matrix: str = "bt709"  # how colors are stored
    transfer: str = ""
    primaries: str = ""

    @property
    def display_size(self) -> tuple[int, int]:
        """Width and height after turning."""
        return (self.height, self.width) if self.rotation % 180 else (self.width, self.height)

    @property
    def display_sar(self) -> str:
        return "/".join(reversed(self.sar.split("/"))) if self.rotation % 180 else self.sar

    @property
    def hdr(self) -> bool:
        return self.transfer in ("smpte2084", "arib-std-b67")

    @property
    def extension(self) -> str:
        return os.path.splitext(self.path)[1].lower()


def probe(*args: str) -> dict:
    tool = find_ffmpeg_tool("ffprobe")
    if tool is None:
        raise RuntimeError("ffprobe.exe is missing from the bin folder")
    result = subprocess.run(
        [str(tool), "-v", "error", "-of", "json", *args],
        stdin=subprocess.DEVNULL, capture_output=True, timeout=PROBE_TIMEOUT_S,
        creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        raise RuntimeError(result.stderr.decode("utf-8", "replace").strip() or "ffprobe failed")
    return json.loads(result.stdout)


def _known(value: str | None) -> str:
    return "" if value in (None, "unknown", "unspecified", "reserved") else value


def _matrix(video: dict) -> str:
    stored = _known(video.get("color_space"))
    if stored in ("bt709", "smpte170m", "bt470bg", "bt2020nc"):
        return stored
    # Unlabelled: the same guess players make from the picture size.
    return "bt709" if max(video.get("width", 0), video.get("height", 0)) >= 1280 else "smpte170m"


def read_source(path: str) -> SourceInfo:
    data = probe("-show_entries",
                    "stream=codec_type,codec_name,width,height,pix_fmt,channels,sample_aspect_ratio"
                    ",color_space,color_transfer,color_primaries:stream_side_data=rotation"
                    ":stream_disposition=default:format=start_time", path)
    streams = data.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    if video is None:
        raise RuntimeError("The file has no video track")
    audio = [s for s in streams if s.get("codec_type") == "audio"]
    default = next((i for i, s in enumerate(audio) if s.get("disposition", {}).get("default")), 0)
    pixels = video.get("pix_fmt", "")
    sar = video.get("sample_aspect_ratio", "1:1")
    return SourceInfo(
        path=path,
        codec=video.get("codec_name", ""),
        width=video.get("width", 0),
        height=video.get("height", 0),
        ten_bit=any(mark in pixels for mark in ("p10", "p12", "p16", "p010")),
        start_time=float(data.get("format", {}).get("start_time") or 0),
        audio_index=default if audio else None,
        audio_channels=audio[default].get("channels", 2) if audio else 0,
        rotation=next((int(d["rotation"]) for d in video.get("side_data_list", []) if "rotation" in d), 0),
        sar="1/1" if sar in ("0:1", "N/A") else sar.replace(":", "/"),
        matrix=_matrix(video),
        transfer=_known(video.get("color_transfer")),
        primaries=_known(video.get("color_primaries")),
    )


def keyframe_before(source: SourceInfo, seconds: float) -> float:
    """The last keyframe at or before a time: where a Fast trim really starts."""
    if seconds <= 0:
        return 0.0
    # ffprobe lands on the keyframe before the requested time and reads on.
    data = probe("-select_streams", "v:0", "-read_intervals",
                    f"{seconds + source.start_time + 0.0005:.6f}%+#1",
                    "-show_entries", "packet=pts_time", source.path)
    packets = data.get("packets", [])
    if not packets or "pts_time" not in packets[0]:
        return 0.0
    found = float(packets[0]["pts_time"]) - source.start_time
    return min(max(found, 0.0), seconds)
