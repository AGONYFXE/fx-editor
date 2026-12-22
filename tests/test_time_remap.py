"""Time remap: keyframes say which moment of the footage is seen when."""
import os
import unittest

from tests.editor import clean_up, counter, frames_of, loudness, number_in, sound_of, until

import numpy as np

from app.cache.store import DiskCache
from app.effects.model import Key
from app.engine.player import Player
from app.engine.sound import Sounds
from app.interpolation.plan import FlowOptions
from app.project.channels import REMAP, channels, keys_of, with_keys
from app.project.files import load_project, save_project
from app.project.model import Project
from tests.editor import FOLDER
from tests.test_editor_engine import brightness
from tests.test_editor_export import H, W, Layered, build

FRAME = 1 / 30


def remapped(*points, **values) -> Project:
    """points: (second on the timeline, second of the footage)."""
    return build((counter("a.mp4"), 0.0, dict(remap=tuple(Key(float(a), float(b)) for a, b in points), **values)))


def only(project: Project):
    return project.layers[0]


class Numbers(unittest.TestCase):
    def test_turning_it_on_changes_nothing_yet(self):
        plain = only(build((counter("a.mp4"), 1.0, dict(first=1.0, last=4.0))))
        layer = plain.remapped(FRAME)
        times = np.arange(1.0, 4.0 - 1e-6, FRAME)
        np.testing.assert_allclose(layer.footage_at(times), plain.source_at(times), atol=1e-6)
        self.assertEqual([one.id for one in channels(layer)][:2], [("speed",), REMAP])
        self.assertEqual(keys_of(layer, REMAP), layer.remap)
        self.assertEqual(with_keys(layer, REMAP, ()), plain)

    def test_freeze_and_backward(self):
        layer = only(remapped((0, 0), (1, 3), (2, 3), (4, 1)))
        self.assertAlmostEqual(layer.footage_at(0.5), 1.5)
        self.assertAlmostEqual(layer.footage_at(1.7), 3.0)
        self.assertAlmostEqual(layer.footage_at(3.0), 2.0)
        low, high = layer.footage
        self.assertAlmostEqual(low, 0.0)
        self.assertAlmostEqual(high, 3.0 + FRAME, 4)
        self.assertAlmostEqual(layer.time_showing(1.5), 0.5, 1)

    def test_it_can_go_on_after_the_file(self):
        layer = only(remapped((0, 0), (5, 5)))
        longer = layer.trim_end(9.0, FRAME)
        self.assertAlmostEqual(longer.end, 9.0, 4)
        self.assertAlmostEqual(longer.footage_at(8.5), 5.0)
        self.assertAlmostEqual(longer.with_remap(()).end, 6.0, 4, "without it, the clip ends with its file")

    def test_the_other_keyframes_stay(self):
        project = remapped((0, 5), (5, 0), moves=(("x", (Key(1.0, 0.0), Key(2.0, 100.0))),))
        self.assertAlmostEqual(only(project).at(1.5).x, 50.0, 2)

    def test_split_and_slip(self):
        layer = only(remapped((0, 4), (4, 0)))
        slipped = layer.slip(-1.0)
        self.assertAlmostEqual(slipped.footage_at(2.0) - layer.footage_at(2.0), 1.0, 3)
        self.assertEqual((slipped.first, slipped.last), (layer.first, layer.last))

    def test_files(self):
        project = remapped((0, 4), (4, 0), (7, 1), last=8.0)
        path = str(FOLDER / "remap.vfxproj")
        save_project(project, path)
        self.assertEqual(only(load_project(path)).remap, only(project).remap)
        self.assertAlmostEqual(only(load_project(path)).last, 8.0)


class Plays(unittest.TestCase):
    def test_the_preview(self):
        sounds = Sounds(DiskCache())
        player = Player(sounds)
        try:
            player.set_muted(True)
            player.set_project(remapped((0, 5), (2, 3), (3, 3), (5, 4)))
            for seconds, wanted in ((0.0, 150), (1.0, 120), (1 + FRAME, 119), (1 + 2 * FRAME, 118), (2.5, 90), (4.0, 105)):
                player.show_frame(seconds)
                until(player.ready, "the pictures")
                self.assertEqual(number_in(brightness(player.items()[0].picture)), wanted, seconds)
            player.show_frame(0.0)
            until(player.ready, "the start")
            late = []
            player.position_changed.connect(lambda seconds: late.append(not player.ready()) if 0.3 < seconds < 2 else None)
            player.play()
            until(lambda: player.position > 2.2, "playing backward", 15)
            self.assertGreater(len(late), 15)
            self.assertLess(sum(late) / len(late), 0.25, "backward keeps up")
        finally:
            player.close()
            sounds.close()


class Exports(Layered):
    def numbers(self, project: Project, **options) -> list[int]:
        self.output = self.export(project, **options)
        return [number_in(frame) for frame in frames_of(self.output, W, H)]

    def test_backward_freeze_and_sound(self):
        numbers = self.numbers(remapped((0, 5), (2, 3), (3, 3), (5, 5)))
        self.assertEqual(len(numbers), 180)
        for number, wanted in ((0, 150), (1, 149), (30, 120), (59, 91), (60, 90), (75, 90), (90, 90), (91, 91), (120, 120)):
            self.assertEqual(numbers[number], wanted, number)
        sound = sound_of(self.output)
        self.assertGreater(loudness(sound, 440, 0.3, 1.7), 0.05, "backward has sound")
        self.assertLess(float(abs(sound[int(2.2 * 48000):int(2.8 * 48000)]).max()), 0.01, "standing still is silent")

    def test_optical_flow_keeps_the_places(self):
        project = remapped((0, 2), (2, 1), (4, 2), last=4.0, flow=True)
        numbers = self.numbers(project, flow=FlowOptions(rate=30, gpu=0))
        self.assertEqual(len(numbers), 120)
        self.assertFalse(self.fell_back)
        for number, wanted in ((0, 60), (60, 30), (118, 59)):
            self.assertLessEqual(abs(numbers[number] - wanted), 1, number)


for name in [name for name in dir(Layered) if name.startswith("test_")]:
    setattr(Exports, name, None)  # only the ones above
del Layered


def tearDownModule():
    if os.path.exists(FOLDER):
        clean_up()


if __name__ == "__main__":
    unittest.main()
