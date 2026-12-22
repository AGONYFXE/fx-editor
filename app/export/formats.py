"""Output formats and what the quality levels mean for each encoder."""
from dataclasses import dataclass

from app.export.source import SourceInfo

QUALITIES = ("High", "Medium", "Small file")


@dataclass(frozen=True)
class Format:
    key: str
    label: str
    extension: str
    codec: str  # h264, hevc, av1, vp9 or gif
    audio: str | None
    copy_from: tuple[str, ...] = ()  # source file types that can be copied as they are
    copy_any_codec: bool = False

    def can_copy(self, source: SourceInfo) -> bool:
        """Can a Fast trim keep this source's video without re-encoding?"""
        return source.extension in self.copy_from and (self.copy_any_codec or source.codec == self.codec)


FORMATS = (
    Format("mp4_h264", "MP4 (H.264)", ".mp4", "h264", "aac", (".mp4", ".m4v")),
    Format("mp4_hevc", "MP4 (HEVC)", ".mp4", "hevc", "aac", (".mp4", ".m4v")),
    Format("mp4_av1", "MP4 (AV1)", ".mp4", "av1", "aac", (".mp4", ".m4v")),
    Format("mkv", "MKV", ".mkv", "h264", "aac", (".mkv",), True),
    Format("mov", "MOV", ".mov", "h264", "aac", (".mov",), True),
    Format("avi", "AVI", ".avi", "h264", "libmp3lame", (".avi",), True),
    Format("webm", "WEBM (VP9)", ".webm", "vp9", "libopus", (".webm",)),
    Format("gif", "GIF", ".gif", "gif", None),
)


def format_by_key(key: str) -> Format:
    return next((f for f in FORMATS if f.key == key), FORMATS[0])


# Values picked by comparing file size and similarity to the original (SSIM)
# on a 1440p game recording. Lower means better quality.
# Order: High, Medium, Small file. NVIDIA's have the same scale as AMD's: the
# quantizer of the codec itself.
_LEVELS = {
    "h264_nvenc": (18, 23, 28),
    "hevc_nvenc": (20, 25, 30),
    "av1_nvenc": (45, 85, 130),
    "h264_amf": (18, 23, 28),
    "hevc_amf": (20, 25, 30),
    "av1_amf": (45, 85, 130),
    "libx264": (18, 22, 27),
    "libx265": (19, 24, 29),
    "libsvtav1": (26, 34, 44),
    "libvpx-vp9": (24, 32, 40),
}

# NVIDIA first: a PC with both usually has a fast NVIDIA card and an AMD one inside the processor.
HARDWARE = {codec: (f"{codec}_nvenc", f"{codec}_amf") for codec in ("h264", "hevc", "av1")}
SOFTWARE = {"h264": "libx264", "hevc": "libx265", "av1": "libsvtav1", "vp9": "libvpx-vp9", "gif": "gif"}

AUDIO_KBPS = (256, 192, 128)
GIF_LEVELS = ((15, 640), (15, 480), (10, 320))  # frames per second, longest side


def nvidia_level(level: str) -> list[str]:
    """The same for all kinds of frames, like for AMD."""
    return ["-rc", "constqp", "-qp", level, "-i_qfactor", "1", "-i_qoffset", "0", "-b_qfactor", "1", "-b_qoffset", "0"]


def video_args(encoder: str, quality: int, ten_bit: bool) -> list[str]:
    level = str(_LEVELS[encoder][quality])
    ten_bit = ten_bit and encoder not in ("h264_nvenc", "h264_amf", "libx264", "libvpx-vp9")
    if encoder.endswith("_amf"):
        args = ["-usage", "transcoding", "-quality", "quality", "-rc", "cqp", "-qp_i", level, "-qp_p", level]
        if encoder == "h264_amf":
            args += ["-qp_b", level]
        pixels = "p010le" if ten_bit else "yuv420p"
    elif encoder.endswith("_nvenc"):
        args = ["-preset", "p5", "-tune", "hq", *nvidia_level(level)]
        pixels = "p010le" if ten_bit else "yuv420p"
    else:
        args = {
            "libx264": ["-preset", "medium", "-crf", level],
            "libx265": ["-preset", "medium", "-crf", level, "-x265-params", "log-level=error"],
            "libsvtav1": ["-preset", "7", "-crf", level],
            "libvpx-vp9": ["-crf", level, "-b:v", "0", "-row-mt", "1", "-tile-columns", "2",
                           "-deadline", "good", "-cpu-used", "4"],
        }[encoder]
        pixels = "yuv420p10le" if ten_bit else "yuv420p"
    return ["-c:v", encoder, *args, "-pix_fmt", pixels]
