"""The keyframes below the clips (U), and time remap in the window (Alt+T)."""
import unittest
from unittest import mock

from tests.editor import clean_up, click, counter, drag, picture_file, press, until, wait

from PySide6.QtCore import QPointF, Qt
from PySide6.QtTest import QTest

from app.effects.model import Key
from app.project.channels import REMAP, SPEED
from app.settings.store import Settings
from app.timeline.speed import Keyframe
from app.ui.key_rows import KEY_ROW
from app.ui.layer_timeline import ROW
from app.ui.main_window import MainWindow
from app.ui.theme import theme

FRAME = 1 / 30
X, TURN = ("move", "x"), ("move", "rotation")
MOVES = (("x", (Key(1.0, 0.0), Key(2.0, 100.0), Key(4.0, 50.0))), ("rotation", (Key(2.0, 0.0), Key(3.0, 90.0))))


class Rows(unittest.TestCase):
    def setUp(self):
        theme.apply()
        settings = Settings()
        settings.set("workspace", "")
        self.window = MainWindow(settings)
        self.window.controls.mute_button.setChecked(True)
        self.window.show()
        self.doc, self.timeline, self.graph = self.window.document, self.window.timeline, self.window.graph_state
        self.rows = self.timeline.keys
        until(lambda: self.window.video.canvas.drawn > 0, "the window")
        self.window.add_files([counter("a.mp4"), counter("b.mp4", color=(20, 90, 160), tone=1200)], 0.0)
        until(lambda: len(self.doc.project.layers) == 2, "adding")
        wait(100)
        self.top, self.low = (layer.id for layer in self.doc.project.layers)
        self.doc.change_layers("x", lambda layer: layer.change(moves=MOVES), layers=[self.layer()])
        self.doc.end_merge()
        self.doc.select([self.top])
        self.window.view.fit()

    def tearDown(self):
        self.window.files.forget_copy()
        self.doc.mark_saved()
        self.window.close()
        self.window.deleteLater()
        wait(20)

    def layer(self, layer_id: int = 0):
        return self.doc.project.layer(layer_id or self.top)

    def place(self, channel, index: int) -> QPointF:
        return self.rows.place(self.layer(), channel, index)

    def times(self, channel) -> list[float]:
        return [round(key.time, 3) for key in self.graph.keys(channel)]

    def by(self, seconds: float) -> QPointF:
        return QPointF(seconds * self.window.view.scale(self.timeline.width()), 0)

    def test_u_opens_and_closes_them(self):
        press(self.window, "U")
        self.assertEqual([one.name for one in self.rows.rows(self.layer())], ["Position X", "Rotation"])
        self.assertEqual(self.timeline.row_top(1) - self.timeline.row_top(0), ROW + 2 * KEY_ROW)
        self.assertEqual(self.timeline.hit(QPointF(400, self.timeline.row_top(1) + ROW / 2)).layer.id, self.low)
        self.timeline.grab()
        press(self.window, "U")
        self.assertEqual(self.timeline.row_top(1), ROW)
        click(self.timeline, QPointF(76, ROW / 2))  # the triangle does the same
        self.assertEqual(self.timeline.row_top(1), ROW + 2 * KEY_ROW)
        self.doc.select([self.low])
        with mock.patch.object(self.window, "_notice") as notice:
            press(self.window, "U")
        self.assertIn("No keyframes", notice.call_args[0][0])
        self.doc.select([])
        press(self.window, "U")  # nothing selected: all of them
        self.assertEqual(self.timeline.row_top(1), ROW)

    def test_dragging_one_moves_it_in_the_graph(self):
        press(self.window, "U")
        self.window.player.show_frame(5.5)
        drag(self.timeline, self.place(X, 1), self.place(X, 1) + self.by(1.0))
        self.assertAlmostEqual(self.times(X)[1], 3.0, delta=0.07)
        self.assertEqual([key.value for key in self.graph.keys(X)], [0, 100, 50])
        self.assertEqual(self.graph.selected, {(X, 1)})
        self.assertIn(X, [one.id for one in self.graph.shown])
        self.assertAlmostEqual(self.times(X)[1] * 30, round(self.times(X)[1] * 30), 1, "on a frame")
        self.window.undo()  # one step
        self.assertEqual(self.times(X), [1.0, 2.0, 4.0])
        drag(self.timeline, self.place(X, 1), self.place(X, 1) + self.by(4.0))
        self.assertAlmostEqual(self.times(X)[1], 4 - FRAME, 2, "not past the next one")

    def test_it_sticks_to_the_playhead(self):
        press(self.window, "U")
        self.window.player.show_frame(2.5)
        wait(50)
        drag(self.timeline, self.place(TURN, 0), self.place(TURN, 0) + self.by(0.5) + QPointF(4, 0))
        self.assertAlmostEqual(self.times(TURN)[0], 2.5, 3)

    def test_several_at_once(self):
        press(self.window, "U")
        self.window.player.show_frame(5.9)
        click(self.timeline, self.place(X, 1))
        click(self.timeline, self.place(TURN, 1), Qt.ControlModifier)
        self.assertEqual(self.graph.selected, {(X, 1), (TURN, 1)})
        drag(self.timeline, self.place(TURN, 1), self.place(TURN, 1) + self.by(0.5))
        self.assertAlmostEqual(self.times(X)[1], 2.5, delta=0.07)
        self.assertAlmostEqual(self.times(TURN)[1], 3.5, delta=0.07)
        # A box over all of both rows
        start = QPointF(self.timeline.x_at(0.4), self.place(X, 0).y() - 5)
        drag(self.timeline, start, QPointF(self.timeline.x_at(5), self.place(TURN, 0).y() + 5))
        self.assertEqual(len(self.graph.selected), 5)
        click(self.timeline, QPointF(120, self.place(TURN, 0).y()))  # the name: all of that row
        self.assertEqual(self.graph.selected, {(TURN, 0), (TURN, 1)})

    def test_delete_takes_the_keyframe_or_the_clip(self):
        press(self.window, "U")
        click(self.timeline, self.place(X, 1))
        self.timeline.setFocus()
        self.window._delete()
        self.assertEqual(self.times(X), [1.0, 4.0])
        self.assertEqual(len(self.doc.project.layers), 2)
        click(self.timeline, QPointF(self.timeline.x_at(3.0), ROW / 2))
        self.window._delete()
        self.assertEqual([layer.id for layer in self.doc.project.layers], [self.low])

    def test_double_click_adds(self):
        press(self.window, "U")
        place = QPointF(self.timeline.x_at(3.0), self.place(X, 0).y())
        QTest.mouseDClick(self.timeline, Qt.LeftButton, Qt.NoModifier, place.toPoint())
        self.assertEqual(len(self.times(X)), 4)
        self.assertAlmostEqual(self.times(X)[2], 3.0, delta=0.07)

    def test_speed_keyframes_slide_too(self):
        keys = (Keyframe(0.0, 1.0), Keyframe(2.0, 0.5), Keyframe(4.0, 1.0))
        self.doc.change_layers("x", lambda layer: layer.change(moves=(), ramp=True, keys=keys), layers=[self.layer()])
        press(self.window, "U")
        self.window.player.show_frame(0.0)
        was = self.layer().time_of(self.layer().keys[1].time)
        drag(self.timeline, self.place(SPEED, 1), self.place(SPEED, 1) + self.by(0.6))
        key = self.layer().keys[1]
        self.assertAlmostEqual(self.layer().time_of(key.time), was + 0.6, delta=0.1)
        self.assertAlmostEqual(key.speed, 0.5, 3)

    def test_time_remap(self):
        self.window.player.show_frame(0.0)
        press(self.window, "Alt+T")
        layer = self.layer()
        self.assertEqual(len(layer.remap), 2)
        self.assertIn(REMAP, [one.id for one in self.rows.rows(layer)])
        self.assertEqual(self.graph.active.id, REMAP)
        self.assertEqual(self.window.speed_controls.remap_button.text(), "Time Remap: On")
        self.timeline.grab()
        self.window.speed_lane.grab()
        # The end dragged to the left: the same footage in less time
        drag(self.timeline, self.place(REMAP, 1), self.place(REMAP, 1) + self.by(-3.0))
        layer = self.layer()
        self.assertAlmostEqual(layer.footage_at(layer.time_of(layer.remap[1].time)), 6 - FRAME, 2)
        self.assertAlmostEqual(layer.footage_at(5.5), layer.remap[1].value, 2)
        press(self.window, "Alt+T")
        self.assertEqual(self.layer().remap, ())
        self.window.undo()
        self.assertEqual(len(self.layer().remap), 2)

    def test_a_picture_has_no_time(self):
        self.window.add_files([picture_file()], 0.0)
        until(lambda: len(self.doc.project.layers) == 3, "adding")
        self.doc.select([self.doc.project.layers[0].id])
        with mock.patch.object(self.window, "_notice") as notice:
            press(self.window, "Alt+T")
        self.assertIn("Select a video", notice.call_args[0][0])

    def test_another_project_begins_closed(self):
        press(self.window, "U")
        self.doc.reset(self.doc.project)
        self.assertEqual(self.timeline.row_top(1), ROW)


def tearDownModule():
    clean_up()


if __name__ == "__main__":
    unittest.main()
