"""Where the app's own files, bundled tools and user data live."""
import os
import sys
from pathlib import Path


def app_root() -> Path:
    """Project folder when run from source, bundle folder when packaged."""
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parents[2]


def _data_dir(env_name: str) -> Path:
    # VIDEOPLAYER_DATA lets the tests run without touching the real settings.
    override = os.environ.get("VIDEOPLAYER_DATA")
    if override:
        return Path(override) / env_name
    return Path(os.environ.get(env_name) or Path.home()) / "VideoPlayer"


def settings_file() -> Path:
    return _data_dir("APPDATA") / "settings.json"


def presets_file() -> Path:
    return _data_dir("APPDATA") / "custom_presets.json"


def data_dir() -> Path:
    return _data_dir("LOCALAPPDATA")


def log_file() -> Path:
    return _data_dir("LOCALAPPDATA") / "logs" / "app.log"


def cache_dir() -> Path:
    return _data_dir("LOCALAPPDATA") / "Cache"


def bin_dir() -> Path:
    return app_root() / "bin"
