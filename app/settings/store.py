"""Settings saved as JSON in %APPDATA%\\VideoPlayer\\settings.json."""
import copy
import json
import logging
import os

from app.common.paths import settings_file

log = logging.getLogger("settings")

DEFAULTS = {
    "volume": 80, "muted": False, "last_folder": "", "window_geometry": "",
    "export_format": "mp4_h264", "export_quality": 0, "export_fast": False, "export_folder": "",
    "flow_rate": 120, "flow_model": "rife-v4.25", "flow_gpu": "", "flow_helpers": 2, "flow_sharp": True,
    "slow_blend": False, "cache_folder": "", "cache_gb": 20, "preview_gb": 0,
    "export_rate": 60,  # the most for projects with more; 0: as many as the project
    "blur_on": True, "blur_angle": 360, "blur_phase": -180, "blur_samples": 256, "mute_below": 0.25, "snapping": True, "last_project": "", "recent": [], "autosave": True,
    "theme": "Red Velvet", "colors": {}, "keys": {}, "zoom_key": "alt", "zoom_speed": "normal",
    "zoom_reverse": False, "follow_playhead": True, "workspace": "", "my_workspace": "", "media": [],
}


class Settings:
    def __init__(self):
        self._path = settings_file()
        self._values = copy.deepcopy(DEFAULTS)
        try:
            loaded = json.loads(self._path.read_text(encoding="utf-8"))
            # Ignore values of the wrong type so a damaged file can't break startup.
            for key, default in DEFAULTS.items():
                if type(loaded.get(key)) is type(default):
                    self._values[key] = loaded[key]
        except FileNotFoundError:
            pass
        except (OSError, ValueError, AttributeError):
            log.exception("Could not read settings, using defaults")

    def get(self, key):
        return self._values[key]

    def set(self, key, value) -> None:
        self._values[key] = value

    def save(self) -> None:
        temp = self._path.with_suffix(".tmp")
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            temp.write_text(json.dumps(self._values, indent=2), encoding="utf-8")
            os.replace(temp, self._path)  # never leaves a half-written file
        except OSError:
            log.exception("Could not save settings")
