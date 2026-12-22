"""Redesign checks: zoom, graph, panels, Project list, keys and colors.

Run:  .venv\\Scripts\\python.exe -m unittest tests.test_stage9
"""
import os
import tempfile
import unittest
from pathlib import Path

TEMP = tempfile.TemporaryDirectory(prefix="vp_test_", ignore_cleanup_errors=True)
DATA = Path(TEMP.name)
os.environ["VIDEOPLAYER_DATA"] = str(DATA / "data")

from PySide6.QtGui import QKeySequence

from app.timeline.view import TimeView
from app.ui.keys import COMMANDS, keys_from
from app.ui.playhead import ruler_label, ruler_step
from app.ui.theme import AREAS, PRESETS, STANDARD, Theme

FRAME = 1 / 30


class Rules(unittest.TestCase):
    def setUp(self):
        self.view = TimeView()
        self.view.set_video(10.0, FRAME)

    def test_zoom_keeps_the_place_under_the_mouse(self):
        view = self.view
        for factor in (1.25, 1.5, 3, 0.8):
            before = view.x_at(4, 800)
            view.zoom(factor, 4)
            self.assertAlmostEqual(view.x_at(4, 800), before)
        self.assertTrue(view.zoomed)

    def test_limits(self):
        view = self.view
        view.zoom(1e9, 5)
        self.assertAlmostEqual(view.span, 8 * FRAME)
        view.pan(100)
        self.assertAlmostEqual(view.end, 10)
        view.zoom(1e-9, 5)
        self.assertEqual((view.start, view.end, view.zoomed), (0, 10, False))
        view.zoom(2, 5)
        view.set_video(10.0, FRAME)
        self.assertTrue(view.zoomed, "the same video keeps its zoom")
        view.set_video(20.0, FRAME)
        self.assertFalse(view.zoomed)

    def test_places_go_both_ways(self):
        self.view.set_range(2, 5)
        self.assertAlmostEqual(self.view.time_at(self.view.x_at(3.3, 640), 640), 3.3)

    def test_follow_turns_the_page(self):
        view = self.view
        view.set_range(2, 4)
        view.follow(3.9, 4.05)
        self.assertTrue(view.start < 4.05 < view.end)
        view.set_range(2, 4)
        view.follow(7, 7.1)  # the user was looking elsewhere
        self.assertEqual(view.start, 2)

    def test_empty_view(self):
        view = TimeView()
        view.zoom(2, 0)
        view.pan(1)
        self.assertEqual((view.time_at(50, 100), view.x_at(5, 100)), (0, 10))

    def test_ruler(self):
        self.assertEqual([ruler_label(t, FRAME) for t in (0, 65, 65.4, 3725)], ["0:00", "1:05", "1:05:12f", "1:02:05"])
        self.assertEqual(ruler_step(self.view, 1000), 1)
        self.view.set_range(5, 5.3)
        self.assertAlmostEqual(ruler_step(self.view, 1000), FRAME)

    def test_keys(self):
        self.assertEqual(keys_from({})["play"], "Space")
        keys = keys_from({"mute": "Space", "loop": 5, "nonsense": "Q"})
        self.assertEqual((keys["mute"], keys["play"], keys["loop"]), ("Space", "", "L"))
        used = [c.key for c in COMMANDS if c.key]
        self.assertEqual(len(used), len(set(used)))
        for command in COMMANDS:
            self.assertEqual(QKeySequence(command.key).toString(), command.key)

    def test_theme_ignores_damaged_settings(self):
        look = Theme()
        look.set("no such theme", {"panel": "#123456", "text": "banana", "accent": 5, "other": "#ffffff"})
        self.assertEqual(look["panel"].name(), "#123456")
        self.assertEqual(look["text"].name(), PRESETS[STANDARD]["text"])
        self.assertTrue(all(len(colors) == len(AREAS) for colors in PRESETS.values()))


if __name__ == "__main__":
    unittest.main()
