"""The user's own presets: effects of a clip with their settings and keyframes,
for every project. Saved as JSON in %APPDATA%\\VideoPlayer\\custom_presets.json."""
import dataclasses
import json
import logging
import os

from app.common.paths import presets_file
from app.effects.library import KINDS
from app.effects.model import Effect
from app.effects.presets import Preset
from app.project.files import ProjectError, read_effect
from app.project.links import to_project
from app.project.model import Layer

log = logging.getLogger("presets")
GROUP = "Custom Presets"
_NEAR = 0.005  # seconds; keyframes that mean a frame but lie a little before it


class CustomPresets:
    def __init__(self):
        self._path = presets_file()
        self._entries: list[dict] = []  # as in the file, also those that can't be read, so they don't get lost
        self._presets: dict[str, Preset] = {}
        try:
            saved = json.loads(self._path.read_text(encoding="utf-8"))["presets"]
            self._entries = [one for one in saved if isinstance(one, dict) and isinstance(one.get("name"), str)]
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError):
            log.exception("Could not read the custom presets")
            self._keep_damaged()
        for entry in self._entries:
            self._read(entry)

    def _keep_damaged(self):
        try:
            os.replace(self._path, self._path.with_suffix(".damaged.json"))
        except OSError:
            log.exception("Could not set the damaged file aside")

    def _read(self, entry: dict):
        try:
            effects = [read_effect({"id": i, **one}) for i, one in enumerate(entry["effects"], 1)]
            if not effects:
                raise ValueError("no effects")
            self._presets[entry["name"]] = Preset(GROUP, entry["name"], _tip(effects), tuple(
                (one.kind, dict(one.values)) for one in effects), float(entry.get("since", 0.0)))
        except (ProjectError, KeyError, TypeError, ValueError, AttributeError):
            log.exception("Could not read the custom preset %s", entry["name"])

    def all(self) -> list[Preset]:
        return sorted(self._presets.values(), key=lambda preset: preset.name.lower())

    def named(self, name: str) -> str:
        """The name of a preset that differs at most in capitals, or nothing."""
        return next((entry["name"] for entry in self._entries if entry["name"].lower() == name.strip().lower()), "")

    def save(self, name: str, layer: Layer, effects: list[Effect], frame: float) -> bool:
        """Replaces one with the same name. Keyframes count from the first one."""
        times = [to_project(layer, key.time) for effect in effects for _, value in effect.values
                 if isinstance(value, tuple) for key in value]
        begin = min(times, default=layer.start)
        whole = round(begin / frame) * frame
        begin = whole if abs(whole - begin) < _NEAR else begin

        def moved(value):
            return tuple(dataclasses.replace(key, time=to_project(layer, key.time) - begin) for key in value) \
                if isinstance(value, tuple) else value
        entry = {"name": name.strip(), "since": begin - layer.time_of(0.0), "effects": [
            {"kind": one.kind, "values": dataclasses.asdict(one.change(values=tuple(
                (key, moved(value)) for key, value in one.values)))["values"]} for one in effects]}
        old = self.named(name)
        entries = [one for one in self._entries if one["name"] != old] + [json.loads(json.dumps(entry))]
        return self._write(entries)

    def rename(self, old: str, new: str) -> bool:
        return self._write([{**one, "name": new.strip()} if one["name"] == old else one for one in self._entries])

    def delete(self, name: str) -> bool:
        return self._write([one for one in self._entries if one["name"] != name])

    def _write(self, entries: list[dict]) -> bool:
        temp = self._path.with_suffix(".tmp")
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            temp.write_text(json.dumps({"version": 1, "presets": entries}, indent=1), encoding="utf-8")
            os.replace(temp, self._path)  # never leaves a half-written file
        except OSError:
            log.exception("Could not save the custom presets")
            return False
        self._entries, self._presets = entries, {}
        for entry in entries:
            self._read(entry)
        return True


def _tip(effects: list[Effect]) -> str:
    return ", ".join(KINDS[one.kind].name for one in effects)
