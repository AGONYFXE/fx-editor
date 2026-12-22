"""Zoom, panels, keys and colors in the real window."""
import unittest
from unittest import mock

from tests.editor import clean_up, click, counter, drag, press, until, wait

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QKeySequence, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QTabBar

from app.effects.model import Key
from app.project.clips import text_layer
from app.settings.store import Settings
from app.ui.layer_timeline import FLOW_BOX, HEADER, LINES, ROW
from app.ui.main_window import MainWindow
from app.ui.settings_dialog import SettingsDialog
from app.ui.theme import PRESETS, STANDARD, theme


class Panels(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        theme.apply()
        cls.clips = [counter("a.mp4"), counter("b.mp4", color=(20, 90, 160))]
        cls.window = MainWindow(Settings())
        cls.window.controls.mute_button.setChecked(True)
        cls.window.show()
        until(lambda: cls.window.video.canvas.drawn, "the window")
        wait(200)

    @classmethod
    def tearDownClass(cls):
        cls.window.document.mark_saved()
        cls.window.close()
        assert Settings().get("workspace")
        clean_up()

    def setUp(self):
        w = self.window
        w.workspace.arrange()
        w.document.mark_saved()
        w.files.new()
        w.add_files([self.clips[0]], 0.0)
        until(lambda: w.document.project.layers, "adding")
        wait(80)

    def wheel(self, widget, x, steps=1, modifiers=Qt.AltModifier, y=10):
        # With Alt, Windows reports the wheel as sideways.
        delta = QPoint(120 * steps, 0) if modifiers & Qt.AltModifier else QPoint(0, 120 * steps)
        place = QPointF(x, y)
        QApplication.sendEvent(widget, QWheelEvent(
            place, widget.mapToGlobal(place), QPoint(), delta, Qt.NoButton, modifiers, Qt.NoScrollPhase, False))

    def dialog(self):
        return SettingsDialog(self.window.settings, self.window.flow.gpus, self.window.cache, self.window)

    def test_alt_wheel_zooms_timeline_and_graph_together(self):
        w = self.window
        for widget in (w.speed_lane, w.timeline, w.playhead, w.navigator):
            with self.subTest(type(widget).__name__):
                w.view.fit()
                x = widget.width() * 0.4
                under = w.view.time_at(x, widget.width())
                self.wheel(widget, x, 4)
                self.assertAlmostEqual(w.view.span, w.view.last / 1.25 ** 4, places=4)
                self.assertAlmostEqual(w.view.time_at(x, widget.width()), under, places=4)
        w.workspace.arrange("graph")  # one below the other
        wait(50)
        self.assertAlmostEqual(w.speed_lane.x_at(4), w.timeline.x_at(4))
        self.assertAlmostEqual(w.speed_lane.x_at(4), w.playhead.x_at(4))
        start = w.view.start
        self.wheel(w.timeline, 400, -1, Qt.NoModifier)  # the wheel alone scrolls
        self.assertGreater(w.view.start, start)
        self.wheel(w.speed_lane, 400, -50)
        self.assertFalse(w.view.zoomed)

    def test_alt_does_not_open_the_menu(self):
        w = self.window
        QTest.keyPress(w, Qt.Key_Alt, Qt.AltModifier)
        self.wheel(w.timeline, 400)
        QTest.keyRelease(w, Qt.Key_Alt)
        self.assertIsNone(w.menuBar().activeAction())
        w.view.fit()

    def test_edits_keep_the_zoom(self):
        w = self.window
        w.view.set_range(2, 3)
        w.add_files([self.clips[1]], 5.0)
        until(lambda: len(w.document.project.layers) == 2, "adding")
        self.assertEqual((w.view.start, w.view.end), (2, 3))
        w.view.fit()
        self.assertGreater(w.view.end, 11)

    def test_vertical_zoom_and_fit(self):
        lane = self.window.speed_lane
        before = lane.y_at(0.25) - lane.y_at(0.5)
        y = lane.y_at(0.5)
        self.wheel(lane, 400, 4, Qt.AltModifier | Qt.ShiftModifier, y)
        self.assertGreater(lane.y_at(0.25) - lane.y_at(0.5), before * 2)
        self.assertAlmostEqual(lane.y_at(0.5), y, delta=0.01)
        lane.fit()
        self.assertAlmostEqual(lane.y_at(0.25) - lane.y_at(0.5), before)

    def test_double_click_starts_a_ramp(self):
        w, lane = self.window, self.window.speed_lane
        QTest.mouseDClick(lane, Qt.LeftButton, pos=QPoint(round(lane.x_at(3)), 40))
        self.assertTrue(w.speed.ramp)
        self.assertEqual(len(w.speed.keys), 3)
        press(w, "Ctrl+Z")
        press(w, "Ctrl+Z")
        self.assertFalse(w.speed.ramp)

    def test_navigator(self):
        w, bar = self.window, self.window.navigator
        w.view.set_range(1, 3)
        left, right = bar.edges()
        middle = QPointF((left + right) / 2, 7)
        drag(bar, middle, middle + QPointF(100, 0))
        self.assertGreater(w.view.start, 1.3)
        self.assertAlmostEqual(w.view.span, 2)
        QTest.mouseDClick(bar, Qt.LeftButton, pos=middle.toPoint())
        self.assertFalse(w.view.zoomed)

    def test_view_follows_playback(self):
        w = self.window
        w.view.set_range(0.2, 1.2)
        w.player.show_frame(0.9)
        w.player.play()
        until(lambda: w.view.start > 1, "page turns")
        w.player.pause()
        self.assertAlmostEqual(w.view.span, 1)
        w.view.fit()

    def test_many_layers_scroll(self):
        w, timeline = self.window, self.window.timeline
        for _ in range(14):
            w.document.duplicate_selected()
        self.assertTrue(timeline._bar.isVisible())
        last = w.document.project.layers[-1].id
        w.document.select([last])
        rect = timeline.clip_rect(w.document.layer)
        self.assertLessEqual(rect.bottom(), timeline.height())
        self.wheel(timeline, 100, 40, Qt.NoModifier)  # over the names
        self.assertEqual(timeline._bar.value(), 0)

    def test_my_workspace(self):
        w, panels = self.window, self.window.workspace.panels
        w.tabifyDockWidget(panels["project"], panels["preview"])
        w._save_my_workspace()
        w.workspace.arrange()
        self.assertEqual(w.tabifiedDockWidgets(panels["project"]), [panels["effects"], panels["add"]])
        w.my_workspace_action.trigger()
        self.assertIn(panels["preview"], w.tabifiedDockWidgets(panels["project"]))
        # One of an earlier version, which had other panels.
        w.settings.set("my_workspace", w.saveState(2).toBase64().data().decode("ascii"))
        w.my_workspace_action.trigger()
        self.assertEqual(w.tabifiedDockWidgets(panels["project"]), [panels["effects"], panels["add"]])
        self.assertIn("save it again", w.statusBar().currentMessage())

    def in_front(self) -> set[str]:
        wait(50)
        return {key for key, panel in self.window.workspace.panels.items() if not panel.visibleRegion().isEmpty()}

    def test_tabs(self):
        w, panels = self.window, self.window.workspace.panels
        self.assertEqual(self.in_front(), {"project", "preview", "inspector", "timeline"})
        right = {panels[key] for key in ("tracking", "roto", "graph")}
        self.assertEqual(set(w.tabifiedDockWidgets(panels["inspector"])), right)
        self.assertAlmostEqual(panels["timeline"].width(), w.width(), delta=4)
        width = panels["preview"].width()
        for tab in w.findChildren(QTabBar):
            for index in range(tab.count()):
                tab.setCurrentIndex(index)  # what a click does
                name = tab.tabText(index)
                key = next((key for key, panel in panels.items() if panel.windowTitle() == name), None)
                if key:
                    self.assertIn(key, self.in_front())
                    self.assertEqual(panels["preview"].width(), width, f"{name} moves the others")
        self.assertEqual(self.in_front(), {"add", "preview", "graph", "timeline"})

    def test_commands_open_their_tab(self):
        w = self.window

        def choose():
            with mock.patch.object(QFileDialog, "getOpenFileNames", return_value=([self.clips[1]], "")):
                w.choose_import()
        for run, key in ((w.toggle_roto, "roto"), (w.add_target, "tracking"), (w.add_text, "inspector"),
                         (w.add_adjustment, "effects"), (choose, "project")):
            run()
            self.assertIn(key, self.in_front())
            if key == "roto":
                w.toggle_roto()
            if key == "tracking":
                w.add_target()
        self.assertEqual(len(w.project.paths()), 2)

    def test_fullscreen_keeps_the_tabs(self):
        w = self.window
        w.workspace.reveal("effects")
        w.workspace.reveal("roto")
        before = self.in_front()
        w.toggle_fullscreen()
        wait(200)
        w.exit_fullscreen()
        wait(200)
        self.assertEqual(self.in_front(), before)
        state = w.workspace.save()
        w.workspace.arrange()
        self.assertNotEqual(self.in_front(), before)
        self.assertTrue(w.workspace.restore(state))
        self.assertEqual(self.in_front(), before)

    def test_graph_in_a_narrow_tab(self):
        w, lane = self.window, self.window.speed_lane
        w.workspace.reveal("graph")
        wait(80)
        self.assertTrue(lane.narrow)
        for widget in (lane, w.graph_tools):
            self.assertLessEqual(widget.width(), w.workspace.panels["graph"].width())
        layer = w.document.layer
        w.document.change_layers("x", lambda old: old.change(moves=(
            ("x", (Key(0.0, 0.0), Key(2.0, 100.0))), ("y", (Key(0.0, 0.0), Key(2.0, 50.0))))), layers=[layer])
        wait(50)
        x, y = ("move", "x"), ("move", "y")
        click(lane, lane.row_center(x))
        self.assertEqual([one.id for one in w.graph_state.shown], [x])
        click(lane, lane.row_center(y))
        self.assertEqual([one.id for one in w.graph_state.shown], [y])
        self.assertGreater(lane.point(1, y).y(), lane.row_center(y).y() + 10, "the curves are below the list")
        goal = QPointF(lane.x_at(4.0), lane.point(1, y).y())
        drag(lane, lane.point(1, y), goal, steps=8)
        self.assertAlmostEqual(dict(w.document.layer.moves)["y"][1].time, 4.0, delta=0.1)
        w.view.set_range(1, 3)
        self.assertAlmostEqual(lane.x_at(1), lane.view.left)
        self.assertAlmostEqual(lane.x_at(3), lane.width() - 10)
        w.workspace.arrange("graph")
        wait(80)
        self.assertFalse(lane.narrow)
        self.assertAlmostEqual(lane.x_at(2), w.timeline.x_at(2))

    def test_optical_flow_toggle(self):
        w, document, timeline = self.window, self.window.document, self.window.timeline
        w.add_files([self.clips[1]], 0.0)
        until(lambda: len(document.project.layers) == 2, "adding")
        text = document.add(text_layer(document.project, 0.0), "Add text")
        one, two = [layer.id for layer in document.project.layers if layer.kind == "video"]
        document.select([text.id])
        spot = lambda which: QPointF(HEADER - LINES - 20 - FLOW_BOX / 2, timeline.row_top(
            next(i for i, layer in enumerate(document.project.layers) if layer.id == which)) + ROW / 2)
        flows = lambda: [document.project.layer(i).flow for i in (one, two)]
        self.assertEqual(timeline.hit(spot(one)).part, "flow")
        self.assertEqual(timeline.hit(spot(text.id)).part, "name", "only videos have it")
        click(timeline, spot(one))
        self.assertEqual((flows(), document.selection), ([True, False], (text.id,)))
        press(w, "Ctrl+Z")
        self.assertEqual(flows(), [False, False])
        document.select([one, two])
        click(timeline, spot(one))
        self.assertEqual(flows(), [True, True], "all selected videos")
        w._flow_action.trigger()
        self.assertEqual(flows(), [False, False])
        document.select([text.id])
        w._flow_action.trigger()
        self.assertEqual(flows(), [False, False])

    def test_speed_and_export_have_a_place(self):
        w = self.window
        wait(50)
        self.assertTrue(w.inspector.speed.isVisible())
        self.assertFalse(w.controls.export_button.visibleRegion().isEmpty())
        self.assertFalse(w.rate_box.visibleRegion().isEmpty())
        w.add_text()
        self.assertFalse(w.inspector.speed.isVisible(), "text has no speed")

    def test_panels_fit_where_they_belong(self):
        w, panels = self.window, self.window.workspace.panels
        wait(100)
        self.assertGreater(panels["inspector"].x(), panels["preview"].x())
        self.assertLess(panels["inspector"].y(), panels["timeline"].y())
        w.workspace.arrange("graph")
        wait(100)
        self.assertGreater(panels["graph"].y(), panels["timeline"].y())
        self.assertGreater(w.timeline.height(), 100)
        self.assertGreater(w.video.height(), 250)

    def test_change_keys(self):
        w, dialog = self.window, self.dialog()
        dialog.key_edits["mute"].setKeySequence(QKeySequence("Space"))
        self.assertEqual(dialog.key_edits["play"].keySequence().toString(), "")
        dialog.key_edits["play"].setKeySequence(QKeySequence("P"))
        dialog.key_edits["split"].setKeySequence(QKeySequence("X"))
        dialog.key_edits["loop"].setKeySequence(QKeySequence("Esc"))
        self.assertEqual(dialog.key_edits["loop"].keySequence().toString(), "")
        dialog.zoom_key_box.setCurrentIndex(dialog.zoom_key_box.findData("ctrl"))
        dialog.accept()
        w._apply_options()
        press(w, "P")
        until(lambda: not w.player.paused, "the new key plays")
        press(w, "P")
        w.player.show_frame(2.0)
        press(w, "X")
        self.assertEqual(len(w.document.project.layers), 2)
        self.assertIn("(X)", w.tools.buttons["split"].toolTip())
        self.wheel(w.speed_lane, 400, 2, Qt.ControlModifier)
        self.assertTrue(w.view.zoomed)
        w.view.fit()
        dialog = self.dialog()
        dialog.reset_keys()
        dialog.zoom_key_box.setCurrentIndex(0)
        dialog.accept()
        w._apply_options()
        self.assertEqual(w.settings.get("keys"), {})

    def test_colors_show_at_once_and_cancel_undoes(self):
        w = self.window
        before = theme["timeline"].name()
        dialog = self.dialog()
        dialog.set_color("timeline", QColor("#ff0000"))
        self.assertEqual(w.speed_lane.grab().toImage().pixelColor(3, 60).name(), "#ff0000")
        dialog.reject()
        self.assertEqual(theme["timeline"].name(), before)
        dialog = self.dialog()
        dialog.set_color("words", QColor("#00ff00"))
        dialog.accept()
        self.assertEqual(Settings().get("colors"), {"words": "#00ff00"})
        dialog = self.dialog()
        dialog.reset_colors_button.click()
        dialog.accept()
        self.assertEqual(theme["words"].name(), PRESETS[STANDARD]["words"])

    def test_import_window(self):
        w = self.window
        with mock.patch.object(QFileDialog, "getOpenFileNames", return_value=(self.clips, "")):
            press(w, "Ctrl+I")
        self.assertEqual(len(w.project.paths()), 2)
        self.assertEqual(len(w.document.project.layers), 1, "only into the Project panel")

    def test_project_settings(self):
        from app.ui.project_dialog import ProjectDialog
        dialog = ProjectDialog(self.window.document.project, self.window)
        dialog.size_box.setCurrentIndex(4)
        dialog.size_box.activated.emit(4)
        result = dialog.result_project()
        self.assertEqual((result.width, result.height, result.rate), (1080, 1920, 30))
        self.window.document.edit("Project settings", result)
        wait(50)
        rect = self.window.video.canvas.picture_rect()
        self.assertGreater(rect.height(), rect.width())

    def test_unused_footage_is_drawn_in_the_color_of_its_clip(self):
        self.addCleanup(theme.set, STANDARD, {})
        theme.set("After Dark", {})  # video clips are blue there, nothing like a text clip
        w, timeline = self.window, self.window.timeline
        clip = w.document.layer.id
        w.player.show_frame(1.0)
        w.trim("end")
        w.add_text()  # its orange label is drawn just before
        w.document.select([clip])
        wait(50)
        layer = w.document.project.layer(clip)
        rest, used = timeline.spare_rect(layer), timeline.clip_rect(layer)
        self.assertGreater(rest.right(), used.right() + 20)
        image = timeline.grab().toImage()
        ratio = image.devicePixelRatio()
        y = round((used.center().y() - 4) * ratio)
        for x in range(round((used.right() + 6) * ratio), round(min(rest.right(), timeline.width()) * ratio) - 6):
            color = image.pixelColor(x, y)
            self.assertGreaterEqual(color.blue(), color.red(), x)

    def test_click_on_empty_timeline_moves_the_playhead(self):
        w = self.window
        click(w.timeline, QPointF(w.timeline.x_at(3.0), w.timeline.height() - 8))
        self.assertAlmostEqual(w.player.position, 3, delta=0.05)
        self.assertEqual(w.document.selection, ())


if __name__ == "__main__":
    unittest.main()
