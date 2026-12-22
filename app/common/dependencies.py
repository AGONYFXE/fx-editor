"""Find the bundled tools and report anything missing."""
import shutil
from pathlib import Path

from app.common.paths import bin_dir

ROTO_PARTS = ("vision_encoder", "mask_decoder", "memory_attention", "memory_encoder")
RIFE_MODELS = ("rife-v4.25-lite", "rife-v4.25", "rife-v4.25-heavy")


def find_ffmpeg_tool(name: str) -> Path | None:
    """name is 'ffmpeg' or 'ffprobe'. The bundled copy wins, then PATH."""
    bundled = bin_dir() / "ffmpeg" / f"{name}.exe"
    if bundled.is_file():
        return bundled
    found = shutil.which(name)
    return Path(found) if found else None


def missing_dependencies() -> list[str]:
    """Plain-language problems; an empty list means everything was found."""
    problems = []
    for tool in ("ffmpeg", "ffprobe"):
        if find_ffmpeg_tool(tool) is None:
            problems.append(f"{tool} is missing: {bin_dir() / 'ffmpeg' / (tool + '.exe')}")
    models = bin_dir() / "rife" / "models"
    for model in RIFE_MODELS:
        if not (models / model / "flownet.bin").is_file():
            problems.append(f"Optical flow model is missing: {models / model}")
    if not all((bin_dir() / "sam2" / f"{part}.onnx").is_file() for part in ROTO_PARTS):
        problems.append(f"The Roto Brush model is missing: {bin_dir() / 'sam2'}")
    return problems
