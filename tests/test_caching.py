"""Caches: only what a change can be seen in is made again, and it looks the same as if everything was."""
import time
import unittest

from tests.editor import clean_up, counter, picture_file, until

import moderngl
import numpy as np

from app.effects.library import make
from app.engine.compositor import Compositor
from app.engine.frame_cache import FrameCache, lowest_change
from app.engine.frames import Frames
from app.engine.player import whole_file
from app.player.media import read_info
from app.project.clips import adapt_project, adjustment_layer, layer_from
from app.project.model import Project

SIZE = (640, 360)


def setting(project: Project, effect: int, **values) -> Project:
    """The adjustment layer on top with other numbers."""
    layer = project.layers[effect]
    changed = layer.effects[0]
    for key, value in values.items():
        changed = changed.with_value(key, value)
    return project.with_layer(layer.change(effects=(changed,)))


def make_project() -> Project:
    project = Project()
    for path in (counter("under.mp4", 60), picture_file("over.png")):
        info = read_info(path)
        project = adapt_project(project, info)
        project, _ = project.add_layer(layer_from(info, project, 0.0).change(last=2.0))
    for kind in ("shake", "hsb"):
        project, _ = project.add_layer(adjustment_layer(project).change(effects=(make(kind, 1),), last=2.0))
    return project


class Caching(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.context = moderngl.create_context(standalone=True, require=330)

    @classmethod
    def tearDownClass(cls):
        cls.context.release()

    def picture(self, compositor, items, **more) -> np.ndarray:
        result = compositor.compose(SIZE, SIZE, items, **more)
        data = np.empty((SIZE[1], SIZE[0], 4), np.uint8)
        compositor.read_into(data)
        return data if not more else (data, result)

    def test_a_change_gives_the_same_picture_as_drawing_everything(self):
        project, frames, steady = make_project(), Frames(), Compositor(self.context)
        first = self.picture(steady, frames.items(project, 0.5))
        for index, key, values in ((0, "hue", (30.0, 60.0, 90.0)), (1, "move_x", (5.0, 80.0, 81.0)), (0, "hue", (10.0, 20.0))):
            for value in values:
                project = setting(project, index, **{key: value})
                items, fresh = frames.items(project, 0.5), Compositor(self.context)
                np.testing.assert_array_equal(self.picture(steady, items), self.picture(fresh, items))
                fresh.release()
        self.assertGreater(steady._below_count, 0)  # or this test would show nothing
        self.assertGreater(abs(first.astype(int) - self.picture(steady, frames.items(project, 0.5))).max(), 10)
        # Another moment has other pictures.
        fresh, items = Compositor(self.context), frames.items(project, 1.0)
        np.testing.assert_array_equal(self.picture(steady, items), self.picture(fresh, items))
        for one in (fresh, steady, frames):
            one.release() if one is not frames else one.close()

    def test_the_picture_under_a_layer_can_be_used_again(self):
        project, frames, compositor = make_project(), Frames(), Compositor(self.context)
        lower = frozenset(layer.id for layer in project.layers[1:])
        _, below = self.picture(compositor, frames.items(project, 0.5), lower=lower)
        self.assertEqual(below.count, 3)
        project = setting(project, 0, hue=120.0)
        wanted = self.picture(compositor, frames.items(project, 0.5))
        frames.close()
        items = frames.items(project, 0.5, lower)
        self.assertFalse(frames._sources)  # no file is opened for it
        found, _ = self.picture(compositor, items, lower=lower, below=below)
        np.testing.assert_array_equal(found, wanted)
        # In another size it doesn't fit any more.
        self.assertIs(compositor.compose((320, 180), SIZE, frames.items(project, 0.5, lower), lower=lower, below=below), False)
        compositor.release()
        frames.close()

    def test_the_lowest_changed_layer_counts(self):
        project = make_project()
        self.assertEqual(lowest_change(Project(), project, 0), project.layers[-1].id)
        self.assertEqual(lowest_change(project, setting(project, 0, hue=5.0), 0), project.layers[0].id)
        self.assertEqual(lowest_change(project, setting(project, 1, move_x=5.0), 0), project.layers[1].id)
        self.assertEqual(lowest_change(project, project, project.layers[0].id), project.layers[0].id)

    def test_changing_a_layer_on_top_is_quicker_the_second_time(self):
        project = make_project()
        cache = FrameCache(None, lambda layer, _: whole_file(layer))
        times, opened = [], []
        original = Frames.items

        def counted(frames, project, seconds, empty=frozenset()):
            opened[-1] += not empty
            return original(frames, project, seconds, empty)
        Frames.items = counted
        try:
            cache.set_size(SIZE)
            for value in (10.0, 20.0, 30.0):
                project = setting(project, 0, hue=value)
                opened.append(0)
                began = time.perf_counter()
                cache.update(project)
                self.assertTrue(cache.working)
                until(lambda: cache.idle, "cached", 60)
                times.append(time.perf_counter() - began)
                self.assertFalse(cache.working)
                self.assertEqual(len(cache.ranges()), 1)
                self.assertTrue(cache.covers(0.0, 1.9))
        finally:
            Frames.items = original
            cache.close()
        self.assertEqual(opened[-1], 0, f"{opened} {times}")  # nothing under it was made again


def tearDownModule():
    clean_up()


if __name__ == "__main__":
    unittest.main()
