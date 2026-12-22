"""Luma Key, and its eyedropper."""
import unittest

from tests.editor import FOLDER, clean_up, click, counter, frames_of, until, wait

import moderngl
import numpy as np
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest

from app.effects.library import make
from app.effects.presets import PRESETS
from app.engine.compositor import Compositor, Item
from app.engine.decoder import Picture
from app.export.formats import format_by_key
from app.export.render import RenderRequest
from app.project.model import Layer, Project
from app.project.motion import pose_of
from app.settings.store import Settings
from app.ui.main_window import MainWindow
from app.ui.theme import theme

W, H = 320, 180
BACK = (30, 60, 200)  # the layer below


def key(**values):
    effect = make("key", 1)
    for name, value in values.items():
        effect = effect.with_value(name, float(value) if isinstance(value, int) and not isinstance(value, bool) else value)
    return effect


def preset(name: str):
    return next(one for one in PRESETS if one.name == name).made(1)[0]


class Looks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.context = moderngl.create_context(standalone=True, require=330)
        cls.compositor = Compositor(cls.context)

    @classmethod
    def tearDownClass(cls):
        cls.compositor.release()
        cls.context.release()

    def draw(self, effect, screen, subject=(200, 120, 90), inside: bool = False) -> np.ndarray:
        """A box in the middle of a screen, over the blue layer. Its edge is soft, as a camera would show it."""
        x, y = np.meshgrid(np.arange(W), np.arange(H))
        part = np.clip(np.minimum(60 - abs(x - W / 2), 45 - abs(y - H / 2)) / 4 + 0.5, 0, 1)[..., None]
        data = np.full((H, W, 4), 255, np.uint8)
        data[..., :3] = np.rint(np.array(screen) * (1 - part) + np.array(subject) * part)
        plain = np.full((H, W, 4), 255, np.uint8)
        plain[..., :3] = BACK
        project = Project(W, H)
        layer = Layer(1, "video", "x", path="x", last=10.0, media_length=10.0, width=W, height=H, rate=30.0)
        pose = pose_of(project, layer, 0.5)
        top, below = (Item(layer.change(id=i, effects=effects), Picture(0.0, "rgba", ((one.tobytes(), W * 4, H),), W, H), pose, 0.5)
                      for i, one, effects in ((1, data, (effect,)), (2, plain, ())))
        if inside:
            comp = layer.change(id=3, kind="comp", path="")
            top = Item(comp, None, pose, 0.5, inside=[top], area=(W, H))
        self.compositor.compose((W, H), (W, H), [below, top])
        result = np.empty((H, W, 4), np.uint8)
        self.compositor.read_into(result)
        return result[..., :3].astype(int)

    def assert_color(self, seen, wanted, slack: int = 3, what=None):
        self.assertLessEqual(abs(np.array(seen) - np.array(wanted)).max(), slack, f"{what}: {seen} is not {wanted}")

    def test_removes_colors(self):
        for name, effect, screen, subject in (
                ("black", preset("Remove Black"), (0, 0, 0), (200, 120, 90)),
                ("white", preset("Remove White"), (255, 255, 255), (150, 40, 40)),
                ("green", preset("Green Screen"), (40, 170, 70), (200, 140, 110)),
                ("pure green", preset("Green Screen"), (0, 255, 0), (200, 140, 110)),
                ("shadow on green", key(color="#28aa46"), (30, 130, 54), (200, 140, 110)),
                ("blue", preset("Blue Screen"), (30, 70, 190), (200, 140, 110)),
                ("picked red", key(color="#c82820"), (200, 40, 32), (60, 90, 160)),
                ("picked black", key(color="#000000"), (6, 6, 6), (200, 120, 90)),
                ("picked white", key(color="#ffffff"), (250, 250, 250), (90, 120, 200)),
                ("picked gray", key(color="#808080"), (128, 128, 128), (220, 60, 60))):
            for inside in (False, True):
                seen = self.draw(effect, screen, subject, inside)
                self.assert_color(seen[10, 10], BACK, 2, name)
                self.assert_color(seen[H // 2, W // 2], subject, 4, name)

    def test_black_keeps_dark_colors_only_when_picked(self):
        navy = (30, 30, 150)
        self.assert_color(self.draw(key(color="#000000", tolerance=15), (0, 0, 0), navy)[90, 160], navy)

    def test_clean_edges_have_no_old_color(self):
        row = np.s_[90, 92:108]
        for screen, color in (((0, 255, 0), "#00ff00"), ((0, 0, 0), "#000000"), ((255, 255, 255), "#ffffff")):
            def halo(clean):
                seen = self.draw(key(color=color, tolerance=5, soft=40, clean=clean, spill=0), screen)[row]
                between = np.array(BACK) + (np.array((200, 120, 90)) - BACK) * np.linspace(0, 1, 200)[:, None]
                return max(abs(between - pixel).sum(1).min() for pixel in seen)
            self.assertLess(halo(100), halo(0), color)

    def test_color_cast(self):
        cast = (170, 190, 140)
        seen = self.draw(key(color="#00c000", spill=100), (0, 192, 0), cast)[90, 160]
        self.assertLessEqual(seen[1], seen[0] + 8)
        yellow = (220, 200, 40)
        self.assert_color(self.draw(key(color="#00c000", spill=100), (0, 192, 0), yellow)[90, 160], yellow, 6)

    def test_edge_and_mask(self):
        def wide(**values) -> int:
            mask = self.draw(key(color="#00c000", view="matte", **values), (0, 192, 0))
            self.assertEqual(mask[10, 10].max(), 0)
            self.assertEqual(mask[90, 160].min(), 255)
            return int((mask[90, :, 0] > 127).sum())
        usual = wide()
        self.assertAlmostEqual(usual - wide(thin=6), 12, delta=2)
        self.assertAlmostEqual(wide(thin=-6) - usual, 12, delta=2)
        self.assertLess(wide(feather=12), usual)
        mask = self.draw(key(color="#00c000", view="matte", invert=True), (0, 192, 0))
        self.assertEqual((mask[10, 10, 0], mask[90, 160, 0]), (255, 0))


class Window(unittest.TestCase):
    def setUp(self):
        theme.apply()
        self.window = w = MainWindow(Settings())
        w.controls.mute_button.setChecked(True)
        w.show()
        self.doc, self.effects, self.video = w.document, w.effect_controls, w.video
        until(lambda: w.video.canvas.drawn > 0, "the window")
        for path in (counter("below.mp4", 60, color=(30, 60, 200)), counter("green.mp4", 60, color=(30, 190, 60))):
            count = len(self.doc.project.layers)
            w.add_files([path], 0.0)
            until(lambda: len(self.doc.project.layers) > count, "adding")
        self.top = self.doc.project.layers[0]
        self.doc.select([self.top.id])
        w.player.show_frame(0.5)
        wait(80)

    def tearDown(self):
        self.window.files.forget_copy()
        self.doc.mark_saved()
        self.window.close()
        self.window.deleteLater()
        wait(20)

    def seen(self, across: float = 0.5, down: float = 0.7) -> np.ndarray:
        until(self.window.player.ready, "the pictures")
        wait(60)
        canvas = self.video.canvas
        image = canvas.grabFramebuffer().convertToFormat(QImage.Format_RGB888)
        rect, ratio = canvas.picture_rect(), canvas.devicePixelRatioF()
        color = image.pixelColor(round((rect.left() + across * rect.width()) * ratio), round((rect.top() + down * rect.height()) * ratio))
        return np.array(color.getRgb()[:3])

    def place(self, across: float, down: float) -> QPointF:
        rect = self.video.canvas.picture_rect()
        return QPointF(rect.left() + across * rect.width(), rect.top() + down * rect.height())

    def near(self, color, wanted, slack=8):
        self.assertLessEqual(abs(np.array(color) - np.array(wanted)).max(), slack, color)

    def test_eyedropper(self):
        self.effects.add("key")
        row, overlay = self.effects.cards[0].rows["color"], self.video._overlay
        self.assertFalse(hasattr(self.effects.cards[0].rows["what"], "dropper"))
        # Already gone, and still it can be picked, as the clip is shown without its key.
        self.effects.take_color("#1ebe3c")
        self.doc.select([self.top.id])
        self.effects.set_value(1, self.param("color"), "#1ebe3c")
        self.near(self.seen(), (30, 60, 200))
        self.effects.set_value(1, self.param("what"), "dark")
        steps = len(self.doc._undo)
        click(row.dropper, QPointF(8, 8))
        self.assertTrue(row.dropper.isChecked())
        self.near(self.seen(), (30, 190, 60))
        QTest.mouseMove(overlay, self.place(0.5, 0.7).toPoint())
        wait(60)
        self.window.grab()
        self.assertIsNotNone(self.video._lens, "the magnifying glass")
        QTest.keyClick(overlay, Qt.Key_Escape)
        self.assertFalse(row.dropper.isChecked())
        self.assertIsNone(self.video.canvas.only)
        self.assertEqual(len(self.doc._undo), steps)

        click(row.dropper, QPointF(8, 8))
        click(overlay, self.place(0.5, 0.7))
        effect = self.doc.layer.effects[0]
        self.near([int(effect.raw("color")[i:i + 2], 16) for i in (1, 3, 5)], (30, 190, 60), 5)
        self.assertEqual((effect.raw("what"), len(self.doc._undo)), ("color", steps + 1))
        self.assertFalse(row.dropper.isChecked())
        self.assertEqual(self.doc.selection, (self.top.id,))
        self.near(self.seen(), (30, 60, 200))
        # It ends when something else is selected, and needs the clip under the playhead.
        click(row.dropper, QPointF(8, 8))
        self.doc.select([self.doc.project.layers[1].id])
        self.assertIsNone(self.video.canvas.only)

    def param(self, name):
        from app.effects.library import KINDS
        return KINDS["key"].param(name)

    def test_eyedropper_on_a_moved_clip_in_a_comp(self):
        self.doc.set_values("x", scale_x=50.0, scale_y=50.0, x=100.0, rotation=20.0, opacity=40.0)
        self.window.comps.precompose()
        self.effects.add("key")
        click(self.effects.cards[0].rows["color"].dropper, QPointF(8, 8))
        click(self.video._overlay, self.place(0.5 + 100 / 640, 0.6))
        self.assertIsNone(self.effects.dropper)
        # 40 % of the green inside the comp: the color that the key has to find, not the mix with the layer below.
        self.near([int(self.doc.layer.effects[0].raw("color")[i:i + 2], 16) for i in (1, 3, 5)], (12, 76, 24), 8)

    def test_export_shows_the_same(self):
        self.effects.add("key")
        self.effects.dropper = self.top.id, 1
        self.effects.take_color("#1ebe3c")
        output = str(FOLDER / "keyed.mp4")
        self.window.start_export(RenderRequest(
            project=self.doc.project, sounds=self.window.sounds, output=output, format=format_by_key("mp4_h264"),
            quality=0, flow=None, mute_below=0.25, fast=False, masks=self.window.masks))
        until(lambda: self.window.exports.job is None, "the export", 60)
        self.near(frames_of(output, 640, 360)[15][252, 320], (30, 60, 200), 8)
        self.near(self.seen(), (30, 60, 200))


def tearDownModule():
    clean_up()


if __name__ == "__main__":
    unittest.main()
