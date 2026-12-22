"""Motion blur: how it looks, when there is any, its settings, and that the export shows the same."""
import unittest

from tests.editor import FOLDER, clean_up, click, counter, frames_of, until, wait

import moderngl
import numpy as np
from PySide6.QtCore import QPointF

from app.effects.library import make
from app.effects.model import Key
from app.engine.compositor import Compositor, Item
from app.engine.decoder import Picture
from app.engine.frame_cache import Planner
from app.engine.motion_blur import Shutter, length, trail
from app.export.formats import format_by_key
from app.export.render import RenderRequest
from app.project.files import load_project, save_project
from app.project.model import Follow, Layer, Link, Project, Target, Track
from app.project.motion import pose_of
from app.settings.store import Settings
from app.ui.main_window import MainWindow
from app.ui.settings_dialog import PAGES, SettingsDialog
from app.ui.theme import theme

W, H = 640, 360


def moving(*keys, name: str = "x", number: int = 1, **values) -> Layer:
    return Layer(number, "video", "x", path="x", last=10.0, media_length=10.0, width=100, height=100, rate=30.0, motion_blur=True,
                 moves=((name, tuple(Key(*key) for key in keys)),) if keys else ()).change(**values)


def project(*layers) -> Project:
    return Project(W, H, 30.0, layers, next_id=20)


FAST = (0.0, -300.0), (1.0, 2700.0)  # 100 pixels per frame


class Places(unittest.TestCase):
    def way(self, layer, now=0.5, shutter=Shutter(), others=()) -> float:
        poses = trail(project(layer, *others), layer, now, shutter)
        return length(poses, (layer.width, layer.height), 1.0) if poses else 0.0

    def test_only_while_something_moves(self):
        self.assertAlmostEqual(self.way(moving(*FAST)), 100, 3)
        self.assertEqual(self.way(moving(*FAST, motion_blur=False)), 0)
        self.assertEqual(self.way(moving(*FAST), 3.0), 0, "after the last keyframe")
        self.assertEqual(self.way(moving()), 0)
        self.assertEqual(self.way(moving(x=50.0, rotation=20.0)), 0)
        self.assertEqual(self.way(moving((0.0, 0.0), (1.0, 100.0), name="opacity")), 0)
        self.assertGreater(self.way(moving((0.0, 100.0), (1.0, 900.0), name="scale_x")), 5)
        self.assertGreater(self.way(moving((0.0, 0.0), (1.0, 360.0), name="rotation")), 5)

    def test_settings(self):
        for angle, wanted in ((0, 0), (180, 50), (360, 100), (720, 200)):
            self.assertAlmostEqual(self.way(moving(*FAST), shutter=Shutter(angle=angle, phase=-angle // 2)), wanted, 3)
        self.assertEqual(self.way(moving(*FAST), shutter=Shutter(on=False)), 0)
        layer = moving(*FAST)
        at = [pose[0, 2] - W / 2 for pose in trail(project(layer), layer, 0.5, Shutter())]
        self.assertAlmostEqual((at[0] + at[-1]) / 2, layer.at(0.5).x, 3, "around the frame")
        settings = Settings()
        self.assertEqual(Shutter.of(settings), Shutter(True, 360, -180, 256))
        for key, value in (("blur_angle", 9999), ("blur_samples", -4)):
            settings.set(key, value)
        self.assertEqual(Shutter.of(settings)[1:], (720, -180, 2))

    def test_jumps_are_no_movement(self):
        layer = moving((0.0, 0.0, "hold"), (0.5, 400.0, "hold"), (1.0, 0.0))
        for frame in range(12, 33):
            self.assertEqual(self.way(layer, frame / 30), 0, frame)
        layer = moving((0.0, 0.0, "hold"), (0.5, 400.0), (1.0, 3400.0))
        self.assertAlmostEqual(self.way(layer, 0.5), 100, delta=3)
        self.assertGreater(self.way(layer, 0.6), 190)

    def test_links_and_tracking(self):
        leader = moving(*FAST, number=2, motion_blur=False)
        self.assertAlmostEqual(self.way(moving(link=Link(2)), others=(leader,)), 100, delta=1)
        self.assertEqual(self.way(moving((0.0, 3.0), (1.0, 3.0), link=Link(2)), others=(leader.change(moves=()),)), 0)
        times = tuple(i / 30 for i in range(60))
        target = Target(1, track=Track(times, tuple(i * 10.0 for i in range(60)), (0.0,) * 60))
        video = moving(number=2, motion_blur=False, targets=(target,))
        follower = moving(follow=Follow(2, 1))
        poses = trail(project(follower, video), follower, 0.5, Shutter())
        steps = np.diff([pose[0, 2] for pose in poses])
        self.assertAlmostEqual(steps.sum(), 10, delta=0.5)
        self.assertLess(steps.max(), 1, "not in one jump")

    def test_file_and_cache(self):
        one = project(moving(*FAST), moving(number=2))
        file = str(FOLDER / "blur.vfxproj")
        save_project(one, file)
        self.assertEqual([layer.motion_blur for layer in load_project(file).layers], [True, True])
        planner = Planner(None)
        off = one.with_layer(one.layer(1).change(motion_blur=False))
        self.assertNotEqual(planner.plan(one).key(5), planner.plan(off).key(5))


class Drawn(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.context = moderngl.create_context(standalone=True, require=330)
        cls.compositor = Compositor(cls.context)

    @classmethod
    def tearDownClass(cls):
        cls.compositor.release()
        cls.context.release()

    def draw(self, layer, now=0.5, shutter=Shutter(), inside=False, below=None) -> np.ndarray:
        white = Picture(0.0, "rgba", ((b"\xff" * (100 * 100 * 4), 400, 100),), 100, 100)
        view = project(layer)
        items = [Item(layer, white, pose_of(view, layer, now), now, trail=trail(view, layer, now, shutter), samples=shutter.samples)]
        if inside:
            comp = moving(number=9, kind="comp", path="", width=W, height=H, motion_blur=False)
            items = [Item(comp, None, pose_of(view, comp, now), now, inside=items, area=(W, H))]
        self.compositor.compose((W, H), (W, H), items)
        data = np.empty((H, W, 4), np.uint8)
        self.compositor.read_into(data)
        return data[..., 0].astype(int)

    def test_smooth_and_as_bright(self):
        layer = moving((0.0, -1500.0), (1.0, 1500.0))  # in the middle at 0.5, 100 px per frame
        row = self.draw(layer)[H // 2]
        sharp = self.draw(layer.change(motion_blur=False))[H // 2]
        self.assertEqual((sharp > 0).sum(), 100)
        self.assertAlmostEqual((row > 0).sum(), 200, delta=3)
        self.assertAlmostEqual(row.sum() / sharp.sum(), 1, delta=0.01)
        self.assertAlmostEqual(row[W // 2], 255, delta=4)
        steps = np.diff(row[220:320])
        self.assertTrue(((steps >= 1) & (steps <= 4)).all(), "an even ramp without steps")
        self.assertLessEqual(abs(row - row[::-1]).max(), 3)

    def test_long_ways_show_no_single_pictures(self):
        layer = moving((0.0, -9000.0), (1.0, 9000.0))  # 600 px per frame
        row = self.draw(layer)[H // 2][60:580]
        self.assertLessEqual(abs(np.diff(row)).max(), 2)
        rough = self.draw(layer, shutter=Shutter(samples=4))[H // 2][60:580]
        self.assertGreater(abs(np.diff(rough)).max(), 20)

    def test_zoom_turn_and_effects(self):
        for name, keys in (("scale_x", ((0.0, 50.0), (1.0, 1550.0))), ("rotation", ((0.0, 0.0), (1.0, 900.0)))):
            layer = moving(*keys, name=name)
            if name == "scale_x":
                layer = layer.with_scale(layer.move_keys("scale_x"))
            for one in (layer, layer.change(effects=(make("glow", 1),)), layer.change(crop_left=20.0)):
                still = one.change(motion_blur=False)
                # A zoomed layer fills the middle, so a smaller picture shows its edges.
                now = 0.1
                self.assertGreater(abs(self.draw(one, now) - self.draw(still, now)).mean(), 0.5, name)
        self.assertLessEqual(abs(self.draw(moving(*FAST), 0.1) - self.draw(moving(*FAST), 0.1, inside=True)).max(), 2, "in a comp")

    def test_opacity_and_still_moments(self):
        layer = moving((0.0, -1500.0), (1.0, 1500.0))
        half, full = self.draw(layer.change(opacity=50.0)), self.draw(layer)
        self.assertLessEqual(abs(half * 2 - full).max(), 3)
        self.assertTrue((self.draw(layer, 5.0) == self.draw(layer.change(motion_blur=False), 5.0)).all())


class Window(unittest.TestCase):
    def setUp(self):
        theme.apply()
        self.window = w = MainWindow(Settings())
        w.controls.mute_button.setChecked(True)
        w.show()
        self.doc = w.document
        until(lambda: w.video.canvas.drawn > 0, "the window")
        w.add_files([counter("blur.mp4", 60)], 0.0)
        until(lambda: self.doc.project.layers, "adding")
        wait(80)

    def tearDown(self):
        self.window.files.forget_copy()
        self.doc.mark_saved()
        self.window.close()
        self.window.deleteLater()
        wait(20)

    def test_check_box(self):
        w, box = self.window, self.window.inspector.blur_check
        self.assertFalse(self.doc.layer.motion_blur)
        click(box, QPointF(8, box.height() / 2))
        self.assertTrue(self.doc.layer.motion_blur and box.isChecked())
        self.doc.undo()
        self.assertFalse(self.doc.layer.motion_blur or box.isChecked())
        w._blur_action.trigger()
        self.assertTrue(self.doc.layer.motion_blur)
        sections = [w.inspector.linking, w.inspector.blurring]
        self.assertLess(sections[0].y(), sections[1].y())
        self.assertLessEqual(sections[1].y() - sections[0].geometry().bottom(), 40, "right below the links")
        w.add_adjustment()
        self.assertFalse(w.inspector.blurring.isVisible())
        self.doc.select(())
        self.assertFalse(w.inspector.blurring.isVisible())

    def test_settings(self):
        w = self.window
        until(lambda: w.frames.idle and w.cache_bar.finished, "the cache", 40)
        dialog = SettingsDialog(w.settings, w.flow.gpus, w.cache, w)
        self.assertIn("Motion Blur", PAGES)
        self.assertEqual((dialog.angle_box.value(), dialog.samples_box.currentData()), (360, 256))
        dialog.angle_box.setValue(90)
        dialog.samples_box.setCurrentIndex(2)
        dialog.accept()
        w.frames.hold("test", True)
        w._apply_shutter()
        self.assertEqual(w.player.shutter, Shutter(True, 90, -180, 32))
        self.assertEqual(w.frames.ranges(), [])
        dialog = SettingsDialog(w.settings, w.flow.gpus, w.cache, w)
        dialog.blur_reset.click()
        dialog.accept()
        self.assertEqual(Shutter.of(w.settings), Shutter())

    def test_preview_cache_and_export_are_the_same(self):
        w = self.window
        self.doc.change_layers("x", lambda layer: layer.change(motion_blur=True, moves=(
            ("x", (Key(0.0, -600.0), Key(2.0, 600.0))),)))
        w.player.show_frame(1.0)
        until(lambda: w.frames.idle, "the cache", 40)
        size = w.frames._size
        cached = w.frames.find(w.document.project, 1.0, size).reshape(size[1], size[0], 4)[..., :3].astype(int)
        w.video.canvas.makeCurrent()
        compositor, live = w.video.canvas._compositor, np.empty((size[1], size[0], 4), np.uint8)
        compositor.compose(size, (W, H), w.player.items())
        compositor.read_into(live)
        w.video.canvas.doneCurrent()
        self.assertTrue(w.player.items()[0].trail)
        self.assertLessEqual(abs(cached - live[..., :3]).max(), 1)
        output = str(FOLDER / "blurred.mp4")
        w.start_export(RenderRequest(project=self.doc.project, sounds=w.sounds, output=output, format=format_by_key("mp4_h264"),
                                     quality=0, flow=None, mute_below=0.25, masks=w.masks, shutter=Shutter()))
        until(lambda: w.exports.job is None, "the export", 60)
        row = frames_of(output, W, H)[30][20].astype(int).mean(-1)
        self.assertGreater(len(np.unique(row // 8)), 15, "soft edges between the black and white boxes")


def tearDownModule():
    clean_up()


if __name__ == "__main__":
    unittest.main()
