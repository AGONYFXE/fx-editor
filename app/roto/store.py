"""Where the masks of the Roto Brush are kept: one small picture per frame,
beside the project file and not in the cache, because they are the user's work.
A project that has no file yet uses a folder of the app until it is saved.

Files never change; another mask is another file. That is what lets undo bring
an old one back. Files of the project folder are never deleted by the app."""
import hashlib
import logging
import os
import re
import shutil
import threading
import time
from collections import OrderedDict
from pathlib import Path

import cv2
import numpy as np

from app.common.paths import data_dir

log = logging.getLogger("roto")

_NAME = re.compile(r"[0-9a-f]{20}")
_KEEP = 12  # masks in memory, 2 MB each
_OLD_S = 30 * 24 * 3600


def is_id(text) -> bool:
    return isinstance(text, str) and bool(_NAME.fullmatch(text))


def folder_of(project_file: str) -> Path:
    path = Path(project_file)
    return path.with_name(f"{path.stem} masks")


class MaskStore:
    """Safe to use from several threads."""

    def __init__(self, working: str | Path | None = None):
        self._working = Path(working) if working else data_dir() / "Roto"
        self._folders = [self._working]  # new ones go to the first
        self._lock = threading.Lock()
        self._recent: OrderedDict[str, np.ndarray] = OrderedDict()

    def use_project(self, file: str, recorded: str = "") -> None:
        """`recorded`: the folder that the project file names, in case the file was renamed."""
        folders = [folder_of(file)] if file else []
        if file and recorded:
            folders.append(Path(file).with_name(os.path.basename(recorded)))
        with self._lock:
            # What was open before stays readable, e.g. for an export that still runs.
            self._folders = list(dict.fromkeys([*folders, self._working, *self._folders]))[:6]

    def _path(self, folder: Path, name: str) -> Path:
        return folder / name[:2] / f"{name}.png"

    def find(self, name: str) -> Path | None:
        with self._lock:
            folders = list(self._folders)
        return next((path for path in (self._path(folder, name) for folder in folders) if path.is_file()), None)

    def add(self, mask: np.ndarray) -> str:
        """On the disk when this returns. Raises OSError if that isn't possible."""
        good, data = cv2.imencode(".png", mask, [cv2.IMWRITE_PNG_COMPRESSION, 1])
        if not good:
            raise OSError("The mask could not be stored")
        name = hashlib.sha1(data.tobytes()).hexdigest()[:20]
        with self._lock:
            folder = self._folders[0]
        path = self._path(folder, name)
        if not path.is_file():
            path.parent.mkdir(parents=True, exist_ok=True)
            temp = path.with_name(f"{name}.{threading.get_ident()}.tmp")
            temp.write_bytes(data.tobytes())
            os.replace(temp, path)
        self._remember(name, mask)
        return name

    def load(self, name: str) -> np.ndarray | None:
        with self._lock:
            known = self._recent.get(name)
            if known is not None:
                self._recent.move_to_end(name)
                return known
        path = self.find(name)
        try:
            data = np.frombuffer(path.read_bytes(), np.uint8) if path else None
        except OSError as error:
            log.warning("A mask could not be read: %s", error)
            return None
        mask = cv2.imdecode(data, cv2.IMREAD_GRAYSCALE) if data is not None and len(data) else None
        if mask is not None:
            self._remember(name, mask)
        return mask

    def _remember(self, name: str, mask: np.ndarray) -> None:
        mask.setflags(write=False)
        with self._lock:
            self._recent[name] = mask
            while len(self._recent) > _KEEP:
                self._recent.popitem(last=False)

    def copy_to(self, file: str, names) -> None:
        """Before a project is saved: everything it needs goes beside it."""
        folder = folder_of(file)
        for name in names:
            goal = self._path(folder, name)
            if goal.is_file():
                continue
            source = self.find(name)
            if source is None:
                continue  # already missing; the rest can still be saved
            goal.parent.mkdir(parents=True, exist_ok=True)
            temp = goal.with_name(f"{name}.copy.tmp")
            shutil.copyfile(source, temp)
            os.replace(temp, goal)

    def missing(self, names) -> int:
        return sum(self.find(name) is None for name in names)

    def tidy(self) -> None:
        """Leftovers of projects that were never saved, after a month."""
        limit = time.time() - _OLD_S
        for path in self._working.glob("??/*"):
            try:
                if path.is_file() and (is_id(path.stem) or path.suffix == ".tmp") and path.stat().st_mtime < limit:
                    path.unlink()
            except OSError:
                pass


def names_in(project) -> list[str]:
    layers = [*project.layers, *(layer for comp in project.comps for layer in comp.layers)]
    return list(dict.fromkeys(name for layer in layers if layer.roto for name in layer.roto.masks.ids))
