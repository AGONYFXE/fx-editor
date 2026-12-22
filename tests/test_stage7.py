"""Stage 7 checks: the disk cache, then the window. Needs a Vulkan graphics card.

Run:  .venv\\Scripts\\python.exe -m unittest tests.test_stage7
"""
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

TEMP = tempfile.TemporaryDirectory(prefix="vp_test_", ignore_cleanup_errors=True)
DATA = Path(TEMP.name)
os.environ["VIDEOPLAYER_DATA"] = str(DATA / "data")

from PySide6.QtTest import QTest

from app.cache import store
from app.cache.store import GB, DiskCache, folder_inside, format_size, usable
from app.common.dependencies import find_ffmpeg_tool

FFMPEG = str(find_ffmpeg_tool("ffmpeg"))


def wait(condition, what, seconds=40):
    end = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > end:
            raise AssertionError(f"Timed out: {what}")
        QTest.qWait(10)


class Rules(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(dir=DATA))
        self.cache = DiskCache(self.folder, 1000)

    def add(self, video, number, size=100, age=0, protect=frozenset()):
        path = self.cache.path_for(video, [number], ".mp4")
        partial = self.cache.partial(path)
        partial.write_bytes(b"x" * size)
        removed = self.cache.keep(partial, path, protect)
        if path.exists() and age:
            used = time.time() - age
            os.utime(path, (used, used))
        return path, removed

    def test_least_recently_used_goes_first(self):
        files = [self.add("a.mp4", n, age=1000 - n)[0] for n in range(10)]
        self.assertTrue(self.cache.find(files[0]))  # used again just now
        new, removed = self.add("a.mp4", 99)
        self.assertEqual(removed, {str(files[1]), str(files[2])})
        self.assertTrue(files[0].exists() and new.exists())
        self.assertEqual(self.cache.size, self.cache.usage())
        self.assertLessEqual(self.cache.size, 900)

    def test_protected_files_stay(self):
        files = [self.add("a.mp4", n, age=1000 - n)[0] for n in range(10)]
        _, removed = self.add("a.mp4", 99, protect={str(files[0])})
        self.assertNotIn(str(files[0]), removed)
        self.assertTrue(files[0].exists())

    def test_lower_limit(self):
        for n in range(10):
            self.add("a.mp4", n, age=100 - n)
        removed = self.cache.set_limit(500)
        self.assertEqual(len(removed), 6)
        self.assertFalse(self.cache.over_limit)

    def test_purge_one_video(self):
        a, b = self.add("a.mp4", 1)[0], self.add("b.mp4", 1)[0]
        self.assertEqual(self.cache.usage("a.mp4"), 100)
        self.assertEqual(self.cache.purge("a.mp4"), (100, 0))
        self.assertFalse(a.parent.exists())
        self.assertTrue(b.exists())
        self.assertEqual(self.cache.size, 100)

    def test_other_files_are_never_touched(self):
        mine = self.add("a.mp4", 1)[0]
        others = [self.folder / "holiday.mp4", mine.parent / "notes.txt", self.folder / "Photos" / ("a" * 40 + ".jpg")]
        for path in others:
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(b"y" * 5000)
        self.cache.set_limit(1)
        self.assertEqual(self.cache.usage(), 0)
        self.add("a.mp4", 2)
        self.cache.purge()
        self.assertFalse(mine.exists())
        self.assertTrue(all(path.exists() for path in others))

    def test_old_layout_is_counted_and_purged(self):
        old = self.folder / "ab" / ("c" * 40 + ".mp4")
        old.parent.mkdir()
        old.write_bytes(b"x" * 70)
        self.assertEqual(self.cache.size, 70)
        self.assertEqual(self.cache.purge(), (70, 0))
        self.assertFalse(old.parent.exists())

    def test_file_in_use_is_reported(self):
        path = self.add("a.mp4", 1)[0]
        with mock.patch.object(store, "IN_USE_WAIT_S", 0.2), open(path, "rb"):
            self.assertEqual(self.cache.purge(), (0, 100))
        self.assertEqual(self.cache.purge(), (100, 0))

    def test_crash_leftovers_are_cleared(self):
        path = self.cache.path_for("a.mp4", [1], ".mp4")
        old, new = self.cache.partial(path), self.cache.partial(self.cache.path_for("a.mp4", [2], ".mp4"))
        for file in (old, new):
            file.write_bytes(b"x")
        os.utime(old, (time.time() - 9000,) * 2)
        self.cache._check()
        self.assertFalse(old.exists())
        self.assertTrue(new.exists(), "may still be being written")

    def test_names(self):
        self.assertEqual(self.cache.video_folder("C:/A/b.mp4"), self.cache.video_folder("c:\\a\\B.mp4"))
        self.assertEqual([format_size(s) for s in (0, 5, 3 * 1024 ** 2, 20 * GB, 1.5 * GB)],
                         ["0 MB", "less than 1 MB", "3 MB", "20 GB", "1.5 GB"])
        inside = folder_inside("D:\\Stuff")
        self.assertEqual(inside, "D:\\Stuff\\VideoPlayer Cache")
        self.assertEqual(folder_inside(inside), inside)
        blocked = self.folder / "file"
        blocked.write_bytes(b"")
        self.assertFalse(usable(blocked / "x"))


if __name__ == "__main__":
    unittest.main()
