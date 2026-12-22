"""Checks for the refinements: draggable number boxes, keyframes of the layers
themselves, the graph with its handles and presets, and adjustment layers.

Run:  .venv\\Scripts\\python.exe -m unittest tests.test_refine
"""
import json
import unittest

import numpy as np
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from tests import test_editor_window as helper
from tests.editor import FOLDER, clean_up, click, drag, press, wait

import moderngl
from app.effects.library import make
from app.effects.model import Key, shape_of, shaped, values_over
from app.engine.compositor import Compositor, Item
from app.engine.decoder import Picture
from app.project import clips
from app.project.channels import SPEED, channels, keys_of, with_keys
from app.project.files import ProjectError, load_project, save_project
from app.project.model import Layer, Project
from app.settings.store import Settings
from app.timeline.curves import EASE, PRESETS
from app.ui.theme import theme

FRAME = 1 / 30


def layer(**values) -> Layer:
    return Layer(**{"id": 1, "kind": "image", "name": "x", "last": 5.0, "width": 60, "height": 40, **values})


class Rules(unittest.TestCase):
    def test_presets_go_from_key_to_key(self):
        for key, _, _, bend in PRESETS:
            keys = (Key(0, 10.0, "linear", bend), Key(2, 20.0, "linear"))
            values = values_over(keys, np.linspace(0, 2, 101))
            self.assertAlmostEqual(values[0], 10, msg=key)
            self.assertAlmostEqual(values[-1], 20, msg=key)
            self.assertEqual(values.max() > 20.3, key == "over", key)

    def test_easy_ease_is_the_old_ease(self):
        times = np.linspace(0, 1, 50)
        old = values_over((Key(0, 0.0, "ease"), Key(1, 1.0)), times)
        new = values_over((Key(0, 0.0, "linear", EASE), Key(1, 1.0)), times)
        np.testing.assert_allclose(old, times * times * (3 - 2 * times), atol=1e-6)
        np.testing.assert_allclose(new, old, atol=1e-5)

    def test_shapes_have_names(self):
        for name in ("linear", "ease", "hold", "in", "out", "sharp", "over"):
            self.assertEqual(shape_of(shaped(Key(0, 1.0), name)), name)
        self.assertEqual(shape_of(Key(0, 1.0, "linear", (0.1, 0.2, 0.3, 0.4))), "")

    def test_put_sets_a_key_only_where_animated(self):
        one = layer().with_move("x", (Key(0, 0.0), Key(2, 100.0)))
        new = one.put(1.0, FRAME, x=70.0, y=5.0)
        self.assertEqual([(key.time, key.value) for key in new.move_keys("x")], [(0, 0), (1, 70), (2, 100)])
        self.assertEqual((new.y, new.move_keys("y")), (5.0, ()))
        self.assertAlmostEqual(new.at(1.5).x, 85)

    def test_channels_read_and_write(self):
        one = layer(kind="video", media_length=5.0, ramp=True).with_move("opacity", (Key(0, 0.0), Key(1, 100.0)))
        effect = make("blur", 4).with_value("amount", (Key(0.5, 3.0),))
        one = one.change(effects=(effect,))
        self.assertEqual([channel.id for channel in channels(one)], [SPEED, ("move", "opacity"), ("effect", 4, "amount")])
        for channel in channels(one):
            keys = (Key(0, channel.high), Key(1, channel.low, "linear", (0.2, 0.1, 0.6, 0.9)), Key(2, channel.high, "hold"))
            self.assertEqual(keys_of(with_keys(one, channel.id, keys), channel.id), keys)
            self.assertEqual(keys_of(with_keys(one, channel.id, ()), channel.id), ())

    def test_saving(self):
        one = layer().with_move("x", (Key(0, 1.0, "linear", (0.1, -2.0, 0.6, 3.0)), Key(1, 2.0, "hold")))
        project, _ = Project().add_layer(one)
        project, _ = project.add_layer(clips.adjustment_layer(project))
        path = str(FOLDER / "refine.vfxproj")
        save_project(project, path)
        self.assertEqual(load_project(path), project)
        data = json.loads(open(path, encoding="utf-8").read())
        text = json.dumps(data).replace("-2.0", "1e999")
        with open(path, "w", encoding="utf-8") as stream:
            stream.write(text)
        with self.assertRaises(ProjectError):
            load_project(path)

    def test_adjustment_layers_follow_the_size(self):
        project, _ = Project().add_layer(clips.adjustment_layer(Project()))
        self.assertEqual((project.with_size(640, 360).layers[0].width, project.layers[0].width), (640, 1920))


class Adjust(unittest.TestCase):
    """What is drawn."""

    def setUp(self):
        self.context = moderngl.create_context(standalone=True, require=330)
        self.compositor = Compositor(self.context)

    def tearDown(self):
        self.compositor.release()
        self.context.release()

    def draw(self, *items, size=(60, 40)) -> np.ndarray:
        self.compositor.compose(size, (60, 40), list(items))
        data = bytearray(size[0] * size[1] * 4)
        self.compositor.read_into(data)
        return np.frombuffer(data, np.uint8).reshape(size[1], size[0], 4)[..., :3].astype(int)

    def below(self, level=100, **values):
        data = np.full((40, 60, 4), (level, level, level, 255), np.uint8)
        return Item(layer(**values), Picture(0.0, "rgba", ((data.tobytes(), 240, 40),), 60, 40))

    def adjust(self, *effects, **values) -> Item:
        return Item(layer(id=2, kind="adjust", effects=effects, **values), None)

    def test_nothing_changes_without_effects(self):
        np.testing.assert_array_equal(self.draw(self.below(), self.adjust()), self.draw(self.below()))

    def test_effects_change_what_is_below_only(self):
        dark = make("correct", 1).with_value("exposure", -1.0)
        plain = self.draw(self.below())
        result = self.draw(self.below(), self.adjust(dark))
        self.assertLess(result.mean(), plain.mean() - 15)
        np.testing.assert_array_equal(self.draw(self.adjust(dark), self.below()), plain)

    def test_area_opacity_and_crop(self):
        dark = make("correct", 1).with_value("exposure", -1.0)
        plain, full = self.draw(self.below())[20, 30, 0], self.draw(self.below(), self.adjust(dark))[20, 30, 0]
        left = self.draw(self.below(), self.adjust(dark, crop_right=50.0))[20, :, 0]
        self.assertEqual((left[10], left[50]), (full, plain))
        half = self.draw(self.below(), self.adjust(dark, opacity=50.0))[20, 30, 0]
        self.assertAlmostEqual(half, (plain + full) / 2, delta=1.5)
        small = self.draw(self.below(), self.adjust(dark, scale_x=50.0, scale_y=50.0, x=15.0))[20, :, 0]
        self.assertEqual((small[10], small[45]), (plain, full))

    def test_blend_mode_with_itself(self):
        result = self.draw(self.below(128), self.adjust(blend="multiply"))[20, 30, 0]
        self.assertAlmostEqual(result, 64, delta=1)
        result = self.draw(self.below(64), self.adjust(blend="add"))[20, 30, 0]
        self.assertAlmostEqual(result, 128, delta=1)

    def test_keyframes(self):
        blend = self.adjust(blend="multiply").layer.with_move("opacity", (Key(0, 0.0), Key(1, 100.0)))
        levels = [self.draw(self.below(128), Item(blend, None, seconds=time))[20, 30, 0] for time in (0, 0.5, 1)]
        self.assertEqual(levels[0], 128)
        self.assertTrue(levels[0] > levels[1] > levels[2])


class Window(unittest.TestCase):
    open_window, close, add, layer, grab = (getattr(helper.Window, name) for name in (
        "open_window", "close", "add", "layer", "grab"))
    tearDown = helper.Window.tearDown

    @classmethod
    def setUpClass(cls):
        theme.apply()
        cls.a = helper.counter("a.mp4")

    def setUp(self):
        self.settings = Settings()
        self.open_window()
        self.w = self.window
        self.clip, = self.add(self.a)
        self.graph, self.state = self.w.speed_lane, self.w.graph_state
        self.w.workspace.reveal("graph")
        wait(50)

    @property
    def one(self) -> Layer:
        return self.layer(self.clip)

    def animate(self, name: str, *points):
        inspector = self.w.inspector
        row = next(row for row in inspector.animated.values() if name in row.names)
        for number, (seconds, value) in enumerate(points):
            self.w.player.show_frame(seconds)
            if not number:
                row.watch.click()
            inspector._boxes[name].setValue(value)

    def test_number_boxes_drag(self):
        box = self.w.inspector._boxes["x"]
        edit, undo = box.lineEdit(), len(self.doc._undo)
        middle = QPointF(edit.width() / 2, edit.height() / 2)
        drag(edit, middle, middle + QPointF(40, 0), steps=8)
        self.assertAlmostEqual(self.one.x, 40, delta=6)
        self.assertFalse(edit.hasFocus())
        self.assertEqual(len(self.doc._undo), undo + 1)
        press(self.w, "Ctrl+Z")
        self.assertEqual(self.one.x, 0)
        drag(edit, middle, middle + QPointF(-30, 0), steps=6)
        self.assertLess(self.one.x, -20)

    def test_escape_gives_the_old_number_back(self):
        box = self.w.inspector._boxes["x"]
        edit = box.lineEdit()
        middle = QPoint(edit.width() // 2, edit.height() // 2)
        QTest.mousePress(edit, Qt.LeftButton, pos=middle)
        QTest.mouseMove(edit, middle + QPoint(10, 0))
        QTest.mouseMove(edit, middle + QPoint(30, 0))
        self.assertGreater(self.one.x, 0)
        QTest.keyClick(edit, Qt.Key_Escape)
        self.assertEqual(self.one.x, 0)
        QTest.mouseRelease(edit, Qt.LeftButton, pos=middle + QPoint(30, 0))
        self.assertEqual(self.one.x, 0)

    def test_number_boxes_still_take_typing(self):
        box = self.w.inspector._boxes["x"]
        edit = box.lineEdit()
        QTest.mouseClick(edit, Qt.LeftButton, pos=edit.rect().center())
        self.assertTrue(box.hasFocus() or edit.hasFocus())
        QTest.keyClicks(QApplication.focusWidget(), "123")
        QTest.keyClick(QApplication.focusWidget(), Qt.Key_Return)
        self.assertEqual(self.one.x, 123)

    def test_position_shows_in_the_graph(self):
        self.animate("x", (1.0, 0), (3.0, 300))
        self.assertEqual([(round(key.time, 2), key.value) for key in self.one.move_keys("x")], [(1, 0), (3, 300)])
        self.assertEqual([one.id for one in self.state.channels], [SPEED, ("move", "x"), ("move", "y")])
        self.assertIn(("move", "x"), [one.id for one in self.state.shown])
        self.w.player.show_frame(2.0)
        self.assertAlmostEqual(self.w.inspector._boxes["x"].value(), 150, delta=0.1)
        self.assertAlmostEqual(self.w.video.outline(self.one).boundingRect().center().x(),
                               self.w.video.to_screen(self.doc.project.width / 2 + 150, 0).x(), delta=1)

    def test_stopwatch_off_keeps_the_number(self):
        self.animate("rotation", (1.0, 0), (3.0, 90))
        self.w.player.show_frame(2.0)
        self.w.inspector.animated["rotation"].watch.click()
        self.assertEqual((self.one.moves, round(self.one.rotation)), ((), 45))
        press(self.w, "Ctrl+Z")
        self.assertEqual(len(self.one.move_keys("rotation")), 2)

    def test_key_buttons(self):
        self.animate("opacity", (1.0, 0), (3.0, 100))
        row = self.w.inspector.animated["opacity"]
        self.w.player.show_frame(2.0)
        row.keys.here.click()
        self.assertEqual(len(self.one.move_keys("opacity")), 3)
        row.keys.back.click()
        self.assertAlmostEqual(self.w.player.position, 1.0, delta=0.01)
        row.keys.next.click()
        self.assertAlmostEqual(self.w.player.position, 2.0, delta=0.01)
        row.keys.here.click()
        self.assertEqual(len(self.one.move_keys("opacity")), 2)

    def test_moving_in_the_preview_sets_a_key(self):
        self.animate("x", (1.0, 0))
        self.w.player.show_frame(3.0)
        video = self.w.video
        middle = video.outline(self.one).boundingRect().center() + QPointF(20, 20)
        drag(video._overlay, middle, middle + QPointF(50, 0), steps=6)
        keys = self.one.move_keys("x")
        self.assertEqual(len(keys), 2)
        self.assertGreater(keys[1].value, 20)
        self.assertEqual(keys[0].value, 0)

    def test_list_chooses_the_curves(self):
        self.animate("x", (1.0, 0), (3.0, 300))
        graph = self.graph
        click(graph, graph.row_center(SPEED))
        self.assertEqual([one.id for one in self.state.shown], [SPEED])
        QTest.mouseClick(graph, Qt.LeftButton, Qt.ControlModifier, graph.row_center(("move", "x")).toPoint())
        self.assertEqual([one.id for one in self.state.shown], [SPEED, ("move", "x")])
        self.assertNotEqual(graph.color_of(SPEED), graph.color_of(("move", "x")))
        self.assertNotEqual(graph.color_of(("move", "y")), graph.color_of(("move", "x")))

    def test_keys_can_be_dragged_and_deleted(self):
        self.animate("x", (1.0, 0), (3.0, 300))
        graph, x = self.graph, ("move", "x")
        self.state.show(x)
        goal = QPointF(graph.x_at(4.0), graph.y_of(x, 200))
        drag(graph, graph.point(1, x), goal, steps=10)
        key = self.one.move_keys("x")[1]
        self.assertAlmostEqual(key.time, 4, delta=0.05)
        self.assertAlmostEqual(key.value, 200, delta=8)
        press(self.w, "Ctrl+Z")
        self.assertEqual(self.one.move_keys("x")[1].value, 300)
        click(graph, graph.point(1, x))
        press(self.w, "Del")
        self.assertEqual(len(self.one.move_keys("x")), 1)
        self.assertEqual(len(self.doc.project.layers), 1)

    def test_box_selects_and_moves_together(self):
        self.animate("x", (1.0, 0), (2.0, 300), (3.0, 100))
        graph, x = self.graph, ("move", "x")
        self.state.show(x)
        drag(graph, QPointF(graph.x_at(1.5), 2), QPointF(graph.x_at(3.5), graph.height() - 2), steps=6)
        self.assertEqual(self.state.selected, {(x, 1), (x, 2)})
        before = self.one.move_keys("x")
        start = graph.point(1, x)
        drag(graph, start, QPointF(graph.x_at(2.5), start.y()), steps=8)
        after = self.one.move_keys("x")
        self.assertAlmostEqual(after[1].time - before[1].time, 0.5, delta=0.05)
        self.assertAlmostEqual(after[2].time - before[2].time, after[1].time - before[1].time, places=4)
        self.assertEqual(after[0], before[0])

    def test_double_click_adds_on_the_curve(self):
        self.animate("x", (1.0, 0), (3.0, 300))
        graph, x = self.graph, ("move", "x")
        self.state.show(x)
        QTest.mouseDClick(graph, Qt.LeftButton, pos=QPointF(graph.x_at(2.0), 5).toPoint())
        keys = self.one.move_keys("x")
        self.assertEqual(len(keys), 3)
        self.assertAlmostEqual(keys[1].value, 150, delta=8)

    def test_presets_between_two_keys(self):
        self.animate("x", (1.0, 0), (2.0, 300), (3.0, 100))
        x, shapes = ("move", "x"), self.w.graph_tools.shapes
        self.assertEqual(len(shapes), 7)
        self.state.show(x)
        self.state.select({(x, 0), (x, 1)})
        for name, button in shapes.items():
            button.click()
            self.assertEqual([shape_of(key) for key in self.one.move_keys("x")][:2], [name, "linear"])
        self.state.select(())
        self.w.player.show_frame(2.5)  # nothing selected: around the playhead
        shapes["sharp"].click()
        self.assertEqual([shape_of(key) for key in self.one.move_keys("x")][:2], ["hold", "sharp"])

    def test_handles(self):
        self.animate("x", (1.0, 0), (2.0, 200), (3.0, 400))
        graph, x = self.graph, ("move", "x")
        self.state.show(x)
        click(graph, graph.point(1, x))
        self.assertTrue(self.state.joined(x, 1))
        start = graph.handle(x, 1, "out")
        drag(graph, start, start + QPointF(0, 14), steps=6)  # both turn together
        keys = self.one.move_keys("x")
        self.assertTrue(keys[1].bend and keys[0].bend)
        self.assertTrue(self.state.joined(x, 1))
        self.assertEqual([key.value for key in keys], [0, 200, 400])
        start, before = graph.handle(x, 1, "out"), keys[0]
        QTest.mousePress(graph, Qt.LeftButton, Qt.AltModifier, start.toPoint())
        held = start + QPointF(0, -20)
        for part in (0.5, 1):
            place = start + (held - start) * part
            QApplication.sendEvent(graph, QMouseEvent(QEvent.MouseMove, place, graph.mapToGlobal(place), Qt.NoButton,
                                                      Qt.LeftButton, Qt.AltModifier))
        QTest.mouseRelease(graph, Qt.LeftButton, Qt.AltModifier, held.toPoint())
        keys = self.one.move_keys("x")
        self.assertEqual(keys[0], before)
        self.assertFalse(self.state.joined(x, 1))
        self.state.smooth()
        self.assertTrue(self.state.joined(x, 1))

    def test_speed_has_handles_within_its_limits(self):
        self.state.show(SPEED)
        self.graph.add_at(2.0)
        self.graph.add_at(4.0)
        self.state.select({(SPEED, 1), (SPEED, 2)})
        self.state.place(4.0, 1.0)
        self.state.select({(SPEED, 2)})
        self.state.place(4.0, 8.0)
        self.state.select({(SPEED, 1), (SPEED, 2)})
        self.w.graph_tools.shapes["over"].click()
        self.assertTrue(self.one.keys[1].bend)
        speeds = self.one.curve.speeds(np.linspace(0, 6, 400))
        self.assertLessEqual(speeds.max(), 10.0001)
        self.assertGreater(speeds.max(), 8)
        self.state.select({(SPEED, 2)})
        self.state.place(3.5, 6.0)
        self.assertTrue(self.one.keys[1].bend)  # moving a keyframe keeps its curve

    def test_values_can_be_typed(self):
        self.animate("x", (1.0, 0), (3.0, 300))
        x, tools = ("move", "x"), self.w.graph_tools
        self.state.show(x)
        self.state.select({(x, 1)})
        tools.value_box.setValue(222)
        self.assertEqual(self.one.move_keys("x")[1].value, 222)
        tools.time_box.entered.emit(2.0)
        self.assertAlmostEqual(self.one.move_keys("x")[1].time, 2, delta=0.04)

    def test_split_and_undo_keep_keyframes(self):
        self.animate("x", (1.0, 0), (3.0, 300))
        self.w.player.show_frame(2.0)
        press(self.w, "S")
        self.assertEqual([len(one.move_keys("x")) for one in self.doc.project.layers], [2, 2])
        self.assertAlmostEqual(self.doc.project.layers[0].at(2.5).x, self.doc.project.layers[1].at(2.5).x, delta=0.01)

    def test_adjustment_layer(self):
        w, before = self.w, self.grab().copy()
        w.add_adjustment()
        made = self.doc.layer
        self.assertEqual((made.kind, made.start, round(made.end, 2)), ("adjust", 0, round(self.one.end, 2)))
        np.testing.assert_array_equal(np.asarray(self.grab()), np.asarray(before))
        w.effect_controls.add("correct")
        card = w.effect_controls.cards[0]
        card.rows["exposure"].box.setValue(-2)
        self.assertLess(np.asarray(self.grab()).mean(), np.asarray(before).mean() * 0.8)
        w.player.show_frame(2.0)
        press(w, "S")
        self.assertEqual([one.kind for one in self.doc.project.layers].count("adjust"), 2)
        self.doc.select([])
        self.assertEqual(w.video.layer_at(w.video.outline(self.one).boundingRect().center()).id, self.clip)


def tearDownModule():
    clean_up()


if __name__ == "__main__":
    unittest.main()
