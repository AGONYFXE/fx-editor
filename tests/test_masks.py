"""Masks and Liquify: how they look, their keyframes, files, and the tools in the preview."""
import dataclasses
import os
import unittest

from tests.editor import FOLDER, clean_up, click, counter, drag, press, until, wait

import moderngl
import numpy as np
from PySide6.QtCore import QPointF, Qt
from PySide6.QtTest import QTest

from app.effects.library import KINDS, make
from app.effects.model import Effect, Key, value_at
from app.effects.shapes import Mesh, Outline, box, corner, is_corner, new_mesh, oval, standard
from app.engine.compositor import Compositor, Item
from app.engine.decoder import Picture
from app.project.clips import adjustment_layer
from app.project.files import ProjectError, load_project, save_project, to_text
from app.project.model import Layer, Project
from app.project.motion import pose_of
from app.settings.store import Settings
from app.ui.main_window import MainWindow
from app.ui.on_layer import Places
from app.ui.theme import theme

W, H = 320, 180
VIDEO = Layer(1, "video", "scene", path="x", last=100.0, media_length=100.0, width=W, height=H, rate=30.0)


def effect(kind: str, number: int = 1, **values) -> Effect:
    result = make(kind, number)
    for key, value in values.items():
        result = result.with_value(key, float(value) if type(value) is int else value)
    return result


def flat(color=(200, 200, 200)) -> Picture:
    data = np.empty((H, W, 4), np.uint8)
    data[:] = (*color, 255)
    return Picture(0.0, "rgba", ((data.tobytes(), W * 4, H),), W, H)


def ramp() -> Picture:
    """Its colors say where something came from."""
    y, x = np.mgrid[0:H, 0:W].astype(np.float32)
    data = np.stack([x / W * 255, y / H * 255, np.zeros_like(x), np.full_like(x, 255)], -1)
    return Picture(0.0, "rgba", ((data.astype(np.uint8).tobytes(), W * 4, H),), W, H)


def pushed(x: float = 0.1, y: float = 0.0) -> Mesh:
    """Everything comes from further right."""
    array = new_mesh(W, H)
    array[:] = (x, y)
    return Mesh.of(array)


class Looks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.context = moderngl.create_context(standalone=True, require=330)
        cls.compositor = Compositor(cls.context)
        cls.white, cls.ramp = flat(), ramp()

    @classmethod
    def tearDownClass(cls):
        cls.compositor.release()
        cls.context.release()

    def draw(self, *effects, picture=None, layer=VIDEO, seconds=0.5, size=(W, H), below=None) -> np.ndarray:
        project = Project(W, H)
        layer = layer.change(effects=effects)
        items = [Item(VIDEO.change(id=9), below, pose_of(project, VIDEO, seconds), seconds)] if below else []
        items.append(Item(layer, None if layer.kind == "adjust" else picture or self.white, pose_of(project, layer, seconds), seconds))
        self.compositor.compose(size, (W, H), items)
        data = bytearray(size[0] * size[1] * 4)
        self.compositor.read_into(data)
        return np.frombuffer(data, np.uint8).reshape(size[1], size[0], 4)[..., :3].astype(float)

    def test_what_is_inside_stays(self):
        seen = self.draw(effect("mask", path=box(0.5, 0.5)))[..., 0]
        want = np.zeros((H, W))
        want[45:135, 80:240] = 200
        np.testing.assert_allclose(seen, want, atol=1.5)
        turned = self.draw(effect("mask", path=box(0.5, 0.5), invert=True))[..., 0]
        np.testing.assert_allclose(turned, 200 - want, atol=1.5)
        self.assertAlmostEqual(self.draw(effect("mask", path=box(0.5, 0.5), opacity=50))[90, 160, 0], 100, delta=1.5)
        self.assertEqual(self.draw(effect("mask", path=box(0.5, 0.5), mode="none"))[2, 2, 0], 200)

    def test_circle_and_expansion(self):
        shape = standard("circle", W, H)
        for grow in (0, 20, -20):
            seen = self.draw(effect("mask", path=shape, grow=grow))[..., 0].sum() / 200
            self.assertAlmostEqual(seen / (np.pi * (0.35 * H + grow) ** 2), 1, delta=0.01)

    def test_feather_is_soft_on_both_sides(self):
        row = self.draw(effect("mask", path=box(0.5, 0.5), feather=40))[90, :, 0]
        self.assertAlmostEqual(row[80], 100, delta=6)
        self.assertGreater(row[70], 15)
        self.assertLess(row[90], 185)
        self.assertLess(row[56], 6)
        self.assertGreater(row[104], 194)
        self.assertTrue((np.diff(row[40:120]) >= -1).all())
        whole = self.draw(effect("mask", path=box(1, 1), feather=40))[90, :, 0]
        self.assertAlmostEqual(whole[0], 100, delta=6, msg="also at the border of the layer")
        small = self.draw(effect("mask", path=box(0.5, 0.5), feather=40), size=(W // 2, H // 2))[45, :, 0]
        self.assertLess(abs(small - row.reshape(-1, 2).mean(1)).max(), 4)

    def test_several_masks(self):
        left, right = box(0.5, 1).moved(-0.2, 0), box(0.5, 1).moved(0.2, 0)
        spots = {"left": 40, "both": 160, "right": 280}

        def seen(mode, first="add"):
            row = self.draw(effect("mask", 1, path=left, mode=first), effect("mask", 2, path=right, mode=mode))[90, :, 0]
            return {name for name, x in spots.items() if row[x] > 100}
        self.assertEqual(seen("add"), {"left", "both", "right"})
        self.assertEqual(seen("subtract"), {"left"})
        self.assertEqual(seen("intersect"), {"both"})
        self.assertEqual(seen("difference"), {"left", "right"})
        self.assertEqual(seen("none"), {"left", "both"})
        self.assertEqual(seen("none", "subtract"), {"right"}, "the first one takes away from the whole layer")

    def test_effects_after_a_mask_reach_out(self):
        small = VIDEO.change(scale_x=50.0, scale_y=50.0)
        seen = self.draw(effect("mask", 1, path=box(1, 1)), effect("blur", 2, amount=40), layer=small)[..., 0]
        self.assertGreater(seen[90, 76], 5)

    def test_adjustment_layer(self):
        layer = adjustment_layer(Project(W, H)).change(id=2)
        looks = effect("invert", 1), effect("mask", 2, path=box(0.5, 0.5))
        seen = self.draw(*looks, layer=layer, below=self.white)[..., 0]
        self.assertAlmostEqual(seen[90, 160], 55, delta=2)
        self.assertAlmostEqual(seen[10, 10], 200, delta=2)
        moved = self.draw(*looks, layer=layer.change(x=80.0, scale_x=50.0, scale_y=50.0), below=self.white)[..., 0]
        self.assertAlmostEqual(moved[90, 240], 55, delta=2)
        self.assertAlmostEqual(moved[90, 160], 200, delta=2)
        self.assertAlmostEqual(moved[90, 290], 200, delta=2)
        many = self.draw(*looks, layer=layer.change(blend="multiply"), below=self.white)[..., 0]
        self.assertAlmostEqual(many[10, 10], 200, delta=2, msg="nothing changes outside")

    def test_liquify(self):
        plain = self.draw(picture=self.ramp)
        seen = self.draw(effect("liquify", mesh=pushed()), picture=self.ramp)
        np.testing.assert_allclose(seen[90, 40:250], plain[90, 72:282], atol=2)
        half = self.draw(effect("liquify", mesh=pushed(), percent=50), picture=self.ramp)
        np.testing.assert_allclose(half[90, 40:250], plain[90, 56:266], atol=2)
        np.testing.assert_allclose(self.draw(effect("liquify"), picture=self.ramp), plain, atol=0)
        held = self.draw(effect("liquify", 1, mesh=pushed(), freeze="1"), effect("mask", 2, mode="none", path=box(0.5, 0.5)), picture=self.ramp)
        np.testing.assert_allclose(held[60:120, 90:230], plain[60:120, 90:230], atol=1.5)
        np.testing.assert_allclose(held[90, 10:60], plain[90, 42:92], atol=2)

    def test_liquify_on_adjustment_layer(self):
        layer = adjustment_layer(Project(W, H)).change(id=2)
        plain = self.draw(picture=self.ramp)
        seen = self.draw(effect("liquify", mesh=pushed()), layer=layer, below=self.ramp)
        np.testing.assert_allclose(seen[90, 40:250], plain[90, 72:282], atol=2)

    def test_a_cut_out_is_pushed_over_its_border(self):
        small = VIDEO.change(scale_x=50.0, scale_y=50.0)
        seen = self.draw(effect("mask", 1, path=box(1, 1)), effect("liquify", 2, mesh=pushed(-0.1)), layer=small)[90, :, 0]
        self.assertGreater(seen[250], 190)
        self.assertLess(seen[262], 10)

    def test_nothing_piles_up(self):
        drawer = self.compositor._effects
        for i in range(5):
            self.draw(effect("mask", path=box(0.3 + i / 10, 0.5), feather=9), effect("liquify", 2, mesh=pushed()))
            self.assertLessEqual(len(drawer._sheets), 2)
        self.draw()
        self.assertEqual((drawer._sheets, drawer._free, drawer._taken), ({}, [], []))


class Data(unittest.TestCase):
    def test_points(self):
        shape = oval()
        more, number = shape.split(1.5)
        self.assertEqual((len(more.points), number), (5, 2))
        np.testing.assert_allclose(more.bounds, shape.bounds, atol=1e-3)
        self.assertTrue(all(map(is_corner, box().split(0.3)[0].points)))
        self.assertFalse(is_corner(box().smoothed(1, W, H).points[1]))
        self.assertTrue(is_corner(shape.smoothed(1, W, H).points[1]))

    def test_keyframes(self):
        one, two = box(0.4, 0.4), box(0.8, 0.8)
        self.assertEqual(value_at((Key(0, one), Key(2, two)), 1), box(0.6, 0.6))
        middle = value_at((Key(0, one), Key(2, two.split(0.5)[0])), 1)
        self.assertEqual(len(middle.points), 5)
        np.testing.assert_allclose(middle.bounds, box(0.6, 0.6).bounds, atol=1e-5)
        mixed = effect("liquify", mesh=(Key(0, Mesh()), Key(2, pushed(0.2))))
        self.assertAlmostEqual(mixed.at("mesh", 1).most[0], 0.1, places=3)
        self.assertTrue(mixed.with_value("mesh", mixed.at("mesh", 1)).raw("mesh").fine, "what is kept can be saved")
        added = effect("mask", path=(Key(0, one), Key(2, two, "ease"))).put("path", 1, two, 0.01)
        self.assertEqual(added.at("path", 1.5), two)

    def test_files(self):
        effects = (effect("mask", 1, path=(Key(0.0, box()), Key(1.0, oval()))), effect("mask", 2, path=oval()),
                   effect("liquify", 3, mesh=pushed()), effect("liquify", 4, mesh=(Key(0.0, Mesh()), Key(1.0, pushed()))))
        project = Project(layers=(VIDEO.change(path="", effects=effects),), next_id=2)
        path = str(FOLDER / "masks.vfxproj")
        save_project(project, path)
        self.assertEqual(load_project(path), project)
        text = to_text(project, path)
        mesh = effects[2].raw("mesh").data
        for old, new in ((mesh, "AAAA"), (mesh, "~1"), ('"wide": 320', '"wide": 321'), ('"points": [', '"points": [[1, 2],'), ("0.1,", "NaN,")):
            self.assertIn(old, text)
            (FOLDER / "bad.vfxproj").write_text(text.replace(old, new), "utf-8")
            with self.subTest(new=new), self.assertRaises(ProjectError):
                load_project(str(FOLDER / "bad.vfxproj"))


class Window(unittest.TestCase):
    def setUp(self):
        self.window = w = MainWindow(Settings())
        w.controls.mute_button.setChecked(True)
        w.resize(1500, 900)
        w.show()
        self.doc, self.effects, self.video = w.document, w.effect_controls, w.video
        self.masks, self.liquify, self.overlay = self.effects.masks, self.effects.liquify, w.video._overlay
        until(lambda: w.video.canvas.drawn > 0, "the window")
        w.add_files([counter("masks.mp4", frames=60)], 0.0)
        until(lambda: self.doc.project.layers, "adding")
        wait(80)

    def tearDown(self):
        self.window.files.forget_copy()
        self.doc.mark_saved()
        self.window.close()
        self.window.deleteLater()
        wait(20)

    def spot(self, x: float, y: float) -> QPointF:
        """On the screen, from a place on the clip."""
        return Places(self.video, self.effects.layer).screen(x, y)

    def path(self, number: int = 0) -> Outline:
        return self.effects.now(self.effects.layer.effects[number], "path")

    def double_click(self, place: QPointF):
        """Like Windows does it: the first click comes as a normal one."""
        click(self.overlay, place)
        QTest.mouseDClick(self.overlay, Qt.LeftButton, Qt.NoModifier, place.toPoint())

    def shot(self, name: str):
        """For a look at it: set FX_SHOTS to a folder."""
        if os.environ.get("FX_SHOTS"):
            theme.apply()  # like the real app looks
            wait(150)
            self.window.grab().save(os.path.join(os.environ["FX_SHOTS"], f"{name}.png"))

    def test_square(self):
        press(self.window, "Q")
        wait(60)
        self.assertTrue(self.effects.in_sight, "the Effects tab comes to the front")
        self.assertEqual([effect.kind for effect in self.effects.layer.effects], ["mask"])
        self.assertEqual(self.masks.chosen, self.effects.cards[0].id)
        left, top, right, bottom = self.path().bounds
        self.assertAlmostEqual((right - left) * 640, (bottom - top) * 360, delta=0.1)
        self.shot("square")
        # A corner: only this point moves.
        drag(self.overlay, self.spot(left, top), self.spot(0.12, 0.15), Qt.ControlModifier)
        np.testing.assert_allclose(self.path().points[0][:2], (0.12, 0.15), atol=0.004)
        self.assertEqual(self.path().points[2][:2], (right, bottom))
        self.window.undo()
        self.assertEqual(self.path().bounds, (left, top, right, bottom))
        # The frame resizes it, the other side stays.
        grip = self.masks._frame(self.path(), Places(self.video, self.effects.layer))["r"]
        drag(self.overlay, grip, grip + self.spot(0.1, 0) - self.spot(0, 0), Qt.ControlModifier)
        self.assertAlmostEqual(self.path().bounds[2], right + 0.1, delta=0.004)
        self.assertAlmostEqual(self.path().bounds[0], left, places=6)
        # Inside: all of it moves, and the clip stays where it is.
        x = self.effects.layer.x
        before = np.array(self.path().bounds)
        drag(self.overlay, self.spot(0.5, 0.5), self.spot(0.55, 0.45), Qt.ControlModifier)
        np.testing.assert_allclose(np.array(self.path().bounds) - before, (0.05, -0.05, 0.05, -0.05), atol=0.004)
        self.assertEqual(self.effects.layer.x, x)

    def test_settings_and_keyframes(self):
        self.effects.mask_buttons["circle"].click()
        wait(40)
        card = self.effects.cards[0]
        self.assertEqual(len(self.path().points), 4)
        card.rows["path"].watch.click()
        self.window.player.seek(1.0)
        wait(60)
        drag(self.overlay, self.spot(0.5, 0.5), self.spot(0.7, 0.5), Qt.ControlModifier)
        self.assertEqual(len(self.effects.layer.effects[0].keys("path")), 2)
        self.window.player.seek(0.5)
        wait(60)
        left, _, right, _ = self.path().bounds
        self.assertAlmostEqual((left + right) / 2, 0.6, delta=0.01)
        self.effects.set_by_name(card.id, "feather", 30.0)
        self.effects.set_by_name(card.id, "invert", True)
        wait(60)
        self.shot("circle")
        self.effects.reset(card.id)
        self.assertEqual(len(self.effects.layer.effects[0].keys("path")), 2, "the shape stays")
        self.assertFalse(self.effects.layer.effects[0].raw("invert"))

    def test_pen(self):
        press(self.window, "G")
        self.assertTrue(self.masks.pen)
        for place in ((0.2, 0.2), (0.6, 0.25), (0.9, 0.9)):
            click(self.overlay, self.spot(*place))
        self.window.undo()
        self.assertEqual(len(self.masks.drawing), 2)
        drag(self.overlay, self.spot(0.7, 0.7), self.spot(0.6, 0.85))
        click(self.overlay, self.spot(0.25, 0.75))
        self.assertEqual(self.effects.layer.effects, ())
        self.shot("pen")
        click(self.overlay, self.spot(0.2, 0.2))
        wait(60)
        self.assertFalse(self.masks.pen)
        self.assertEqual(len(self.path().points), 4)
        self.assertFalse(is_corner(self.path().points[2]))
        self.assertTrue(self.effects.in_sight)
        self.shot("cut_out")
        # A point more, a round one, and less again.
        self.double_click(self.spot(0.4, 0.225))
        self.assertEqual(len(self.path().points), 5)
        self.double_click(self.spot(0.2, 0.2))
        self.assertFalse(is_corner(self.path().points[0]))
        self.video.take_focus()
        self.masks.delete()
        self.assertEqual(len(self.path().points), 4)
        self.masks.delete()
        self.assertEqual(self.effects.layer.effects, ())

    def test_escape_and_no_clip(self):
        self.effects.use_pen()
        click(self.overlay, self.spot(0.2, 0.2))
        self.assertTrue(self.video.cancel_placing())
        self.assertFalse(self.masks.pen or self.masks.drawing)
        self.effects.use_pen()
        click(self.overlay, self.spot(0.2, 0.2))
        self.window.player.seek(1000.0)
        layer = self.effects.layer
        self.doc.change_layers("Hide", lambda one: one.change(visible=False), layers=[layer])
        click(self.overlay, QPointF(100, 100))
        self.assertEqual(len(self.masks.drawing), 1)
        self.doc.select(())
        self.assertEqual(self.masks.drawing, [])
        self.effects.add_mask("square")  # says that nothing is selected

    def test_masks_come_first(self):
        self.effects.add("glow")
        self.effects.add_mask("square")
        self.effects.add_mask("circle")
        wait(40)
        self.assertEqual([effect.kind for effect in self.effects.layer.effects], ["mask", "mask", "glow"])
        self.assertEqual(self.masks.chosen, self.effects.layer.effects[1].id)
        self.assertEqual([card.title.property("chosen") for card in self.effects.cards], [False, True, False])
        self.effects.cards[0].title.clicked.emit()
        self.assertEqual(self.masks.chosen, self.effects.layer.effects[0].id)

    def test_keyframe_rows(self):
        """The shape has a row below the clip, but no curve in the graph."""
        self.effects.add_mask("square")
        self.window.player.seek(0.0)
        wait(30)
        self.effects.cards[0].rows["path"].watch.click()
        self.window.player.seek(1.0)
        wait(60)
        self.effects.use_shape(self.effects.cards[0].id, "circle")
        press(self.window, "U")
        rows, layer = self.window.timeline.keys, self.effects.layer
        self.assertEqual(len(rows.rows(layer)), 1)
        self.window.timeline.grab()
        self.window.workspace.reveal("graph")
        wait(60)
        self.window.grab()
        channel = rows.rows(layer)[0].id
        click(self.window.timeline, rows.place(layer, channel, 1))
        self.window.graph_state.delete()
        self.assertEqual([round(key.time, 2) for key in self.window.graph_state.keys(channel)], [0.0])
        self.assertEqual(self.path(), standard("square", 640, 360))

    def test_menu(self):
        self.effects.add_mask("square")
        wait(30)
        x, y = self.path().points[0][:2]

        def pick(place: QPointF, name: str):
            menu = self.masks.menu(place, self.video)
            next(action for action in menu.actions() if action.text() == name).trigger()
            menu.deleteLater()
        pick(self.spot(x, y), "Round Point")
        self.assertFalse(is_corner(self.path().points[0]))
        pick(self.spot(0.5, self.path().points[2][1]), "Add Point Here")
        self.assertEqual(len(self.path().points), 5)
        pick(self.spot(0.5, 0.5), "Inverted")
        self.assertTrue(self.effects.layer.effects[0].raw("invert"))
        pick(self.spot(*self.path().points[1][:2]), "Delete Point")
        self.assertEqual(len(self.path().points), 4)
        pick(self.spot(0.5, 0.6), "Delete Mask")
        self.assertEqual(self.effects.layer.effects, ())

    def test_on_turned_and_3d_layers(self):
        self.effects.add_mask("square")
        for change in ({"rotation": 40.0, "scale_x": 60.0, "scale_y": 80.0}, {"deep": True, "turn_y": 35.0, "z": 100.0}):
            with self.subTest(change=change):
                self.doc.change_layers("Turn", lambda layer: layer.change(**change), layers=[self.effects.layer])
                self.effects.use_shape(self.effects.cards[0].id, "square")
                wait(40)
                drag(self.overlay, self.spot(*self.path().points[2][:2]), self.spot(0.85, 0.8), Qt.ControlModifier)
                np.testing.assert_allclose(self.path().points[2][:2], (0.85, 0.8), atol=0.006)

    def test_liquify(self):
        self.effects.add("liquify")
        wait(60)
        self.assertTrue(self.liquify.active)
        steps = len(self.doc._undo)
        drag(self.overlay, self.spot(0.4, 0.5), self.spot(0.6, 0.5), steps=12)
        wait(60)
        self.assertFalse(self.effects.layer.effects[0].raw("mesh").empty)
        self.assertEqual(len(self.doc._undo), steps + 1, "one stroke is one step")
        self.liquify.set(show_mesh=True)
        self.shot("liquify")
        drag(self.overlay, self.spot(0.4, 0.5), self.spot(0.5, 0.5), Qt.ControlModifier)
        self.assertGreater(self.liquify.size, 150)
        for tool in self.effects.cards[0].brush.tools:
            with self.subTest(tool=tool):
                self.liquify.start(self.effects.cards[0].id, tool)
                before = self.effects.layer.effects[0].raw("mesh")
                if tool == "clone":
                    click(self.overlay, self.spot(0.55, 0.5), Qt.AltModifier)
                drag(self.overlay, self.spot(0.45, 0.6), self.spot(0.55, 0.45), steps=8)
                self.assertNotEqual(self.effects.layer.effects[0].raw("mesh"), before)
        self.effects.cards[0].rows["mesh"].button.click()
        self.assertTrue(self.effects.layer.effects[0].raw("mesh").empty)
        self.effects.use_pen()
        self.assertFalse(self.liquify.active, "one tool at a time")
        self.liquify.start(self.effects.cards[0].id)
        self.assertFalse(self.masks.pen)
        self.assertTrue(self.video.cancel_placing())
        self.assertFalse(self.liquify.active)


def tearDownModule():
    clean_up()


if __name__ == "__main__":
    unittest.main()
