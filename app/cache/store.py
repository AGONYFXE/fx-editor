"""Files that are expensive to make, kept on disk between sessions.

Each video has its own folder, so its files can be found and purged together:

    <cache folder>/<16 letters for the video>/<40 letters for the contents>.mp4

Only files with such names are ever counted or deleted, so nothing else can be
lost, even if the cache is put in a folder that has other files.
"""
import hashlib
import json
import logging
import os
import re
import shutil
import threading
import time
from pathlib import Path

from app.common.paths import cache_dir

log = logging.getLogger("cache")

GB = 1024 ** 3
DEFAULT_GB = 20
PRUNE_TO = 0.9  # make some room, so that not every new file needs a clean-up
KEEP_FREE = GB  # never fill up the disk completely
UNFINISHED_AFTER_S = 3600  # leftovers of a crash
IN_USE_WAIT_S = 3.0  # the player needs a moment to let go of its files
OWN_FOLDER = "VideoPlayer Cache"

_FOLDER = re.compile(r"[0-9a-f]{16}|[0-9a-f]{2}")  # 2: from before each video had its own
_FILE = re.compile(r"[0-9a-f]{40}(\.partial)?\.(mp4|jpg|pcm|png)")


def source_key(path: str) -> list:
    """Changes whenever the source file is changed or replaced."""
    info = os.stat(path)
    return [os.path.normcase(os.path.abspath(path)), info.st_size, info.st_mtime_ns]


def format_size(size: float) -> str:
    if size >= 0.995 * GB:
        return f"{size / GB:.1f}".removesuffix(".0") + " GB"
    return f"{size / 1024 ** 2:.0f} MB" if size >= 1024 ** 2 or size == 0 else "less than 1 MB"


def folder_inside(chosen: str) -> str:
    """The folder the cache uses when the user picks a place for it."""
    path = os.path.abspath(chosen)
    return path if os.path.basename(path) == OWN_FOLDER else os.path.join(path, OWN_FOLDER)


def usable(folder: str | Path) -> bool:
    """Can files be made there? Creates the folder."""
    try:
        Path(folder).mkdir(parents=True, exist_ok=True)
        test = Path(folder) / f"test-{os.getpid()}.tmp"
        test.write_bytes(b"x")
        test.unlink()
        return True
    except OSError:
        return False


class DiskCache:
    """Entries are found by everything that influenced them, so a change in
    any of it can never bring back an outdated file. Safe to use from several
    threads."""

    def __init__(self, folder: str | Path | None = None, max_bytes: int = DEFAULT_GB * GB):
        self.folder = Path(folder) if folder else cache_dir()
        self._max_bytes = max_bytes
        self._lock = threading.RLock()
        self._size: int | None = None  # counted when first needed

    # --- files ---

    def video_folder(self, video: str) -> Path:
        name = os.path.normcase(os.path.abspath(video))
        return self.folder / hashlib.sha256(name.encode("utf-8")).hexdigest()[:16]

    def path_for(self, video: str, parts: list, extension: str) -> Path:
        name = hashlib.sha256(json.dumps(parts).encode("utf-8")).hexdigest()[:40]
        return self.video_folder(video) / (name + extension)

    def find(self, path: Path) -> bool:
        try:
            os.utime(path)  # remember when it was last used
            return True
        except OSError:
            return False

    def partial(self, path: Path) -> Path:
        """Where to write a new file before keep()."""
        path.parent.mkdir(parents=True, exist_ok=True)
        return path.with_name(f"{path.stem}.partial{path.suffix}")

    def keep(self, partial: Path, path: Path, protect: set[str] = frozenset()) -> set[str]:
        """Adds a finished file. Returns what had to go to make room; never
        anything in `protect`."""
        with self._lock:
            os.replace(partial, path)
            if self._size is not None:  # otherwise it is counted now, with the new file
                self._size += path.stat().st_size
            return self.prune({*protect, str(path)}) if self.over_limit else set()

    # --- size ---

    def _entries(self, video: str | None = None) -> list[tuple[float, int, Path]]:
        """Last use, size and path of every file."""
        found = []
        try:
            folders = [self.video_folder(video)] if video else \
                [Path(e.path) for e in os.scandir(self.folder) if _FOLDER.fullmatch(e.name) and e.is_dir()]
        except OSError:
            return found
        for folder in folders:
            try:
                for entry in os.scandir(folder):
                    if _FILE.fullmatch(entry.name):
                        info = entry.stat()
                        found.append((info.st_mtime, info.st_size, Path(entry.path)))
            except OSError:
                pass
        return found

    def usage(self, video: str | None = None) -> int:
        """Bytes on disk now, of one video or everything."""
        return sum(size for _, size, _ in self._entries(video))

    @property
    def size(self) -> int:
        with self._lock:
            if self._size is None:
                self._size = self.usage()
            return self._size

    @property
    def max_bytes(self) -> int:
        return self._max_bytes

    @property
    def over_limit(self) -> bool:
        return self.size > self._max_bytes

    def disk_almost_full(self) -> bool:
        place = self.folder
        while not place.exists() and place != place.parent:
            place = place.parent
        try:
            return shutil.disk_usage(place).free < KEEP_FREE
        except OSError:
            return False

    def describe(self) -> str:
        return f"Cache: {format_size(self.size)} / {format_size(self._max_bytes)}"

    def start_check(self) -> None:
        """Counts in the background and clears away what a crash left behind."""
        threading.Thread(target=self._check, name="cache-check", daemon=True).start()

    def _check(self) -> None:
        for used, _size, path in self._entries():
            if ".partial." in path.name and time.time() - used > UNFINISHED_AFTER_S:
                self._delete(path)
        with self._lock:
            self._size = None
            if self.over_limit:
                self.prune()
        log.info("%s in %s", self.describe(), self.folder)

    # --- making room ---

    @staticmethod
    def _delete(path: Path) -> bool:
        try:
            path.unlink()
            return True
        except FileNotFoundError:
            return True
        except OSError:
            return False  # in use

    def prune(self, protect: set[str] = frozenset()) -> set[str]:
        """Deletes the least recently used files until there is some room."""
        removed = set()
        with self._lock:
            entries = sorted(self._entries(), key=lambda entry: entry[0])
            self._size = sum(size for _, size, _ in entries)
            for _, size, path in entries:
                if self._size <= self._max_bytes * PRUNE_TO:
                    break
                if ".partial." in path.name:
                    continue  # still being written
                if str(path) not in protect and self._delete(path):
                    self._size -= size
                    removed.add(str(path))
        log.info("Made room: %d files deleted. %s", len(removed), self.describe())
        return removed

    def set_limit(self, max_bytes: int, protect: set[str] = frozenset()) -> set[str]:
        with self._lock:
            self._max_bytes = max_bytes
            return self.prune(protect) if self.over_limit else set()

    def set_folder(self, folder: str | Path | None) -> None:
        with self._lock:
            self.folder = Path(folder) if folder else cache_dir()
            self._size = None

    def purge(self, video: str | None = None) -> tuple[int, int]:
        """Deletes the files of one video or everything. Returns the bytes
        freed and the bytes that stayed because they are in use. May wait a
        few seconds, so call it from a background thread."""
        freed = 0
        left = self._entries(video)
        end = time.monotonic() + IN_USE_WAIT_S
        while left:
            stuck = []
            for entry in left:
                if self._delete(entry[2]):
                    freed += entry[1]
                else:
                    stuck.append(entry)
            left = stuck
            if not left or time.monotonic() > end:
                break
            time.sleep(0.1)
        for folder in [self.video_folder(video)] if video else list(self.folder.glob("*")):
            if _FOLDER.fullmatch(folder.name):
                try:
                    folder.rmdir()  # only works when empty
                except OSError:
                    pass
        with self._lock:
            self._size = None
        remaining = sum(size for _, size, _ in left)
        log.info("Purged %s: %s freed, %s in use", video or "everything", format_size(freed), format_size(remaining))
        return freed, remaining
