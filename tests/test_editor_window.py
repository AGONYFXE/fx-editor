"""The real window, used with the mouse and the keyboard."""
import os
import unittest
from unittest import mock

from tests.editor import (
    FOLDER, clean_up, click, counter, drag, frames_of, number_in, picture_file, press, song, until, wait)

import numpy as np
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QContextMenuEvent, QDropEvent, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QMenu, QMessageBox

from app.project.files import load_project
from app.settings.store import Settings
from app.ui.main_window import MainWindow
from app.ui.theme import theme

FRAME = 1 / 30
W, H = 640, 360


class Window(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        theme.apply()
        cls.a, cls.b = counter("a.mp4"), counter("b.mp4", color=(20, 90, 160), tone=1200)

    def setUp(self):
        self.settings = Settings()
        self.settings.set("workspace", "")
        self.open_window()

    def open_window(self):
        self.window = MainWindow(self.settings)
        self.window.controls.mute_button.setChecked(True)
        self.window.show()
        self.doc = self.window.document
        self.timeline = self.window.timeline
        until(lambda: self.window.isVisible() and self.window.video.canvas.drawn > 0, "the window")
        wait(150)

    def tearDown(self):
        self.close()

    def close(self):
        self.window.files.forget_copy()
        self.doc.mark_saved()
        self.window.close()
        self.window.deleteLater()
        wait(20)

    # --- helpers ---

    def add(self, *paths, start: float = 0.0) -> list[int]:
        before = {layer.id for layer in self.doc.project.layers}
        self.window.add_files(list(paths), start)
        until(lambda: len(self.doc.project.layers) == len(before) + len(paths), "adding")
        wait(50)
        return [layer.id for layer in self.doc.project.layers if layer.id not in before]

    def layer(self, layer_id: int):
        return self.doc.project.layer(layer_id)

    def grab(self) -> np.ndarray:
        """What the preview shows, at the size of the project."""
        canvas = self.window.video.canvas
        until(self.window.player.ready, "the pictures")
        wait(60)
        image = canvas.grabFramebuffer().convertToFormat(QImage.Format_RGB888)
        data = np.frombuffer(bytes(image.constBits()), np.uint8).reshape(image.height(), image.bytesPerLine())
        data = data[:, :image.width() * 3].reshape(image.height(), image.width(), 3)
        rect, ratio = canvas.picture_rect(), canvas.devicePixelRatioF()
        left, top = round(rect.left() * ratio), round(rect.top() * ratio)
        return data[top:top + round(rect.height() * ratio), left:left + round(rect.width() * ratio)]

    def color_at(self, x: float, y: float) -> tuple:
        """x and y from 0 to 1."""
        picture = self.grab()
        return tuple(int(v) for v in picture[int(y * picture.shape[0]), int(x * picture.shape[1])])

    def spot(self, layer_id: int, seconds: float) -> QPointF:
        """A place on a clip of the timeline."""
        return QPointF(self.timeline.x_at(seconds), self.timeline.clip_rect(self.layer(layer_id)).center().y())

    def move_by(self, seconds: float) -> QPointF:
        return QPointF(seconds * self.window.view.scale(self.timeline.width()), 0)

    # --- the timeline ---

    def test_adding_files_of_all_kinds(self):
        clip, = self.add(self.a)
        project = self.doc.project
        self.assertEqual((project.width, project.height, project.rate), (W, H, 30))
        self.assertEqual(len(project.media), 1)
        self.add(picture_file(), song(), start=1.0)
        self.assertEqual({layer.kind for layer in self.doc.project.layers}, {"video", "image", "audio"})
        self.assertEqual(self.doc.project.layers[-1].id, clip, "new ones go on top")
        self.window.player.show_frame(1.5)
        red = self.color_at(0.5, 0.5)
        self.assertLess(max(abs(a - b) for a, b in zip(red, (224, 64, 96))), 10)
        self.assertEqual(self.window.project.list.topLevelItemCount(), 3)
        until(lambda: self.window.sounds.peaks(song()) is not None, "the wave")

    def test_drag_moves_and_sticks(self):
        low, = self.add(self.a)
        top, = self.add(self.b)
        self.window.view.fit()
        drag(self.timeline, self.spot(top, 3), self.spot(top, 3) + self.move_by(1.5))
        self.assertAlmostEqual(self.layer(top).start, 1.5, delta=0.12)
        self.assertEqual(self.layer(low).start, 0)
        self.assertEqual(self.doc.selection, (top,))
        near = self.move_by(self.layer(low).end - self.layer(top).start) + QPointF(4, 0)
        drag(self.timeline, self.spot(top, 3), self.spot(top, 3) + near)
        self.assertAlmostEqual(self.layer(top).start, 6, 4, "sticks to the other clip's end")
        press(self.window, "N")
        drag(self.timeline, self.spot(top, 7), self.spot(top, 7) + self.move_by(-0.1))
        self.assertNotEqual(self.layer(top).start, 6)
        for _ in range(3):
            press(self.window, "Ctrl+Z")
        self.assertEqual(self.layer(top).start, 0, "three drags are three steps")
        press(self.window, "Ctrl+Shift+Z")
        self.assertAlmostEqual(self.layer(top).start, 1.5, delta=0.12)
        press(self.window, "N")

    def test_clips_cannot_start_before_zero(self):
        clip, = self.add(self.a, start=1.0)
        drag(self.timeline, self.spot(clip, 3), self.spot(clip, 3) + self.move_by(-2.9))
        self.assertEqual(self.layer(clip).start, 0)

    def test_drag_up_and_down_changes_the_order(self):
        low, = self.add(self.a)
        top, = self.add(self.b)
        drag(self.timeline, self.spot(top, 2), self.spot(low, 2))
        self.assertEqual([layer.id for layer in self.doc.project.layers], [low, top])
        press(self.window, "Ctrl+Z")
        self.assertEqual([layer.id for layer in self.doc.project.layers], [top, low])

    def test_trim_by_dragging_the_edges_then_slip(self):
        clip, = self.add(self.a, start=1.0)
        press(self.window, "N")
        left, right = self.spot(clip, 1.0) + QPointF(2, 0), self.spot(clip, 7.0) - QPointF(2, 0)
        drag(self.timeline, left, left + self.move_by(1))
        drag(self.timeline, right, right + self.move_by(-2))
        layer = self.layer(clip)
        self.assertAlmostEqual(layer.start, 2, delta=FRAME * 2)
        self.assertAlmostEqual(layer.first, 1, delta=FRAME * 2)
        self.assertAlmostEqual(layer.end, 5, delta=FRAME * 2)
        # Pulling the shadow on the right brings earlier footage into the clip.
        self.assertEqual(self.timeline.hit(self.spot(clip, 6)).part, "spare")
        drag(self.timeline, self.spot(clip, 6), self.spot(clip, 6) + self.move_by(0.5))
        slipped = self.layer(clip)
        self.assertEqual(slipped.start, layer.start)
        self.assertAlmostEqual(slipped.end, layer.end, 5)
        self.assertAlmostEqual(slipped.first, layer.first - 0.5, delta=FRAME)
        # The same with Alt on the clip itself.
        drag(self.timeline, self.spot(clip, 3), self.spot(clip, 3) + self.move_by(-0.5), Qt.AltModifier)
        self.assertAlmostEqual(self.layer(clip).first, layer.first, delta=FRAME)
        press(self.window, "N")

    def test_trim_keys(self):
        clip, = self.add(self.a)
        self.window.player.show_frame(2.0)
        press(self.window, "I")
        self.window.player.show_frame(4.0)
        press(self.window, "O")
        layer = self.layer(clip)
        self.assertAlmostEqual(layer.start, 2, 5)
        self.assertAlmostEqual(layer.end, 4 + FRAME, 5, "the frame you see stays")
        self.assertEqual(number_in(self.grab()), 120)
        self.window.untrim()
        self.assertAlmostEqual(self.layer(clip).length, 6, 2)

    def test_split_and_delete(self):
        clip, = self.add(self.a)
        self.window.player.show_frame(3.0)
        press(self.window, "S")
        self.assertEqual(len(self.doc.project.layers), 2)
        right = self.doc.layer
        self.assertEqual((right.start, self.layer(clip).end), (3, 3))
        self.assertEqual(number_in(self.grab()), 90)
        press(self.window, "Del")
        self.assertEqual([layer.id for layer in self.doc.project.layers], [clip])
        press(self.window, "Ctrl+Z")
        self.assertEqual(len(self.doc.project.layers), 2)
        self.doc.select([])
        self.window.player.show_frame(1.0)
        press(self.window, "S")  # without a selection: whatever is there
        self.assertEqual(len(self.doc.project.layers), 3)

    def test_eye_and_speaker(self):
        self.add(self.a)
        top, = self.add(self.b)
        y = self.spot(top, 1).y()
        self.assertGreater(self.color_at(0.5, 0.8)[2], 130)
        click(self.timeline, QPointF(14, y))
        self.assertLess(self.color_at(0.5, 0.8)[2], 90)
        click(self.timeline, QPointF(38, y))
        self.assertEqual((self.layer(top).visible, self.layer(top).audible), (False, False))

    def test_selecting_several(self):
        low, = self.add(self.a)
        top, = self.add(self.b, start=1.0)
        click(self.timeline, self.spot(low, 2))
        click(self.timeline, self.spot(top, 2), Qt.ControlModifier)
        self.assertEqual(set(self.doc.selection), {low, top})
        drag(self.timeline, self.spot(top, 3), self.spot(top, 3) + self.move_by(1))
        self.assertAlmostEqual(self.layer(top).start - self.layer(low).start, 1, 5, "both moved")
        self.assertGreater(self.layer(low).start, 0.8)
        press(self.window, "Ctrl+D")
        self.assertEqual(len(self.doc.project.layers), 4)
        press(self.window, "Ctrl+A")
        press(self.window, "Del")
        self.assertEqual(len(self.doc.project.layers), 0)

    def test_drop_from_the_project_panel(self):
        self.window.import_files([self.a])
        until(lambda: self.window.project.info(self.a), "reading")
        self.assertEqual(self.doc.project.layers, ())
        items = [self.window.project.list.topLevelItem(0)]
        data = self.window.project.list.mimeData(items)
        place = QPointF(self.timeline.x_at(2.0), 40)
        event = QDropEvent(place, Qt.CopyAction, data, Qt.LeftButton, Qt.NoModifier)
        self.timeline._drop = self.timeline._time(place.x())
        self.timeline.dropEvent(event)
        until(lambda: self.doc.project.layers, "the clip")
        self.assertAlmostEqual(self.doc.project.layers[0].start, 2, delta=FRAME)

    def test_context_menu(self):
        clip, = self.add(self.a)
        texts = []

        class Menu(QMenu):
            def exec(self, *_):
                texts.extend(a.text().replace("&", "") for a in self.actions())

        with mock.patch("app.ui.layer_timeline.QMenu", Menu):
            place = self.spot(clip, 2).toPoint()
            QApplication.sendEvent(self.timeline, QContextMenuEvent(
                QContextMenuEvent.Mouse, place, self.timeline.mapToGlobal(place)))
        self.assertIn("Split at the Playhead", texts)
        self.assertIn("Blend mode", texts)

    # --- playing ---

    def test_playing_steps_and_loop(self):
        self.add(self.a)
        w = self.window
        seen = []
        w.player.position_changed.connect(seen.append)
        press(w, "Space")
        until(lambda: w.player.position > 1, "playing")
        press(w, "Space")
        self.assertTrue(w.player.paused)
        self.assertGreater(len(seen), 20)
        here = round(w.player.position * 30)
        self.assertEqual(number_in(self.grab()), here)
        for key, number in (("Right", here + 1), ("Left", here), ("Shift+Right", here + 30), ("End", 179), ("Home", 0)):
            press(w, key)
            self.assertEqual(number_in(self.grab()), number, key)
        press(w, "L")
        w.player.show_frame(5.7)
        press(w, "Space")
        until(lambda: 0.1 < w.player.position < 2, "the loop", 5)
        press(w, "Space")
        press(w, "L")

    def test_scrubbing_shows_the_right_frame(self):
        self.add(self.a)
        ruler = self.window.playhead
        place = QPointF(ruler.x_at(4.0), 15)
        drag(ruler, QPointF(ruler.x_at(1.0), 15), place, steps=15)
        self.assertEqual(number_in(self.grab()), round(self.window.player.position * 30))
        self.assertAlmostEqual(self.window.player.position, 4, delta=0.05)

    def test_editing_while_playing(self):
        clip, = self.add(self.a)
        w = self.window
        press(w, "Space")
        until(lambda: w.player.position > 0.5, "playing")
        self.doc.split(3.0)
        self.doc.select([clip])
        w.speed.set_speed(2.0)
        self.add(self.b)
        press(w, "Ctrl+A")
        press(w, "Del")
        until(lambda: w.player.paused, "stopping with nothing left")
        self.assertEqual(w.player.position, 0)

    # --- the preview ---

    def test_move_scale_and_turn_in_the_preview(self):
        self.add(self.a)
        top, = self.add(self.b)
        video, overlay = self.window.video, self.window.video._overlay
        self.doc.select([top])
        self.doc.set_values("Size", scale_x=50.0, scale_y=50.0)
        unit = video.canvas.picture_rect().width() / W
        middle = video.to_screen(W / 2, H / 2)
        drag(overlay, middle + QPointF(20, 20), middle + QPointF(20, 20) + QPointF(-100, 60) * unit, steps=10)
        self.assertAlmostEqual(self.layer(top).x, -100, delta=2)
        self.assertAlmostEqual(self.layer(top).y, 60, delta=2)
        corner = video.point_on(self.layer(top), 1, 1)
        drag(overlay, corner, corner + QPointF(80, 45) * unit)
        self.assertAlmostEqual(self.layer(top).scale_x, 75, delta=2)
        self.assertEqual(self.layer(top).scale_x, self.layer(top).scale_y)
        side = video.point_on(self.layer(top), -1, 0)
        drag(overlay, side, side + QPointF(80, 0) * unit)
        self.assertLess(self.layer(top).scale_x, 60)
        self.assertEqual(self.layer(top).scale_x, self.layer(top).scale_y, "the side keeps the proportions as well")
        handle, center = video.turn_handle(self.layer(top)), video.point_on(self.layer(top), 0, 0)
        reach = center.y() - handle.y()
        drag(overlay, handle, center + QPointF(reach, 0), steps=12)
        self.assertAlmostEqual(self.layer(top).rotation, 90, delta=1)
        drag(overlay, center, center + QPointF(103, -58) * unit)
        self.assertEqual((self.layer(top).x, self.layer(top).y), (0, 0), "sticks to the middle")
        for _ in range(5):
            press(self.window, "Ctrl+Z")
        self.assertEqual((self.layer(top).x, self.layer(top).rotation, self.layer(top).scale_x), (0, 0, 50))

    def test_click_selects_what_is_on_top(self):
        low, = self.add(self.a)
        top, = self.add(self.b)
        self.doc.set_values("Size", scale_x=30.0, scale_y=30.0)
        video = self.window.video
        click(video._overlay, video.to_screen(30, 330))
        self.assertEqual(self.doc.selection, (low,))
        click(video._overlay, video.to_screen(W / 2, H / 2))
        self.assertEqual(self.doc.selection, (top,))
        press(self.window, "Del")
        self.assertEqual(len(self.doc.project.layers), 1)

    def test_pop_out_and_fullscreen_keep_the_picture(self):
        self.add(self.a)
        self.window.player.show_frame(2.0)
        panel = self.window.workspace.panels["preview"]
        panel.toggle_floating()
        wait(300)
        self.assertEqual(number_in(self.grab()), 60)
        panel.toggle_floating()
        wait(300)
        self.assertEqual(number_in(self.grab()), 60)
        press(self.window, "F")
        until(self.window.isFullScreen, "fullscreen")
        wait(300)
        self.assertEqual(number_in(self.grab()), 60)
        self.assertFalse(self.window.timeline.isVisible())
        press(self.window, "Esc")
        wait(300)
        self.assertTrue(self.window.timeline.isVisible())
        self.assertEqual(number_in(self.grab()), 60)

    # --- Inspector ---

    def test_inspector_numbers(self):
        self.add(self.a)
        top, = self.add(self.b)
        box = self.window.inspector._boxes
        box["x"].setFocus()
        box["x"].lineEdit().selectAll()
        QTest.keyClicks(box["x"].lineEdit(), "120")
        QTest.keyClick(box["x"].lineEdit(), Qt.Key_Return)
        self.assertEqual(self.layer(top).x, 120)
        box["scale_x"].setValue(40)
        self.assertEqual((self.layer(top).scale_x, self.layer(top).scale_y), (40, 40))
        self.assertFalse(box["scale_y"].isVisible(), "one number")
        self.window.inspector.link.click()
        self.assertTrue(box["scale_y"].isVisible())
        box["scale_y"].setValue(80)
        self.assertEqual((self.layer(top).scale_x, self.layer(top).scale_y), (40, 80))
        self.window.inspector.link.click()
        self.assertEqual((self.layer(top).scale_x, self.layer(top).scale_y), (40, 40), "no longer stretched")
        self.window.inspector.place("fill")
        self.assertEqual((self.layer(top).scale_x, self.layer(top).x), (100, 0))
        box["crop_left"].setValue(50)
        left, right = self.color_at(0.25, 0.8), self.color_at(0.75, 0.8)
        self.assertLess(left[2], 90)
        self.assertGreater(right[2], 130)
        box["crop_right"].setValue(80)
        self.assertEqual(self.layer(top).crop_right, 49, "something always stays")

    def test_blend_modes(self):
        self.add(self.a)
        self.add(self.b)
        box = self.window.inspector.blend_box
        self.assertGreaterEqual(box.count(), 20)
        for name, wanted in (("Multiply", (5, 21, 38)), ("Screen", (75, 129, 182)), ("Difference", (40, 30, 100)),
                             ("Divide", (255, 170, 96)), ("Overlay", (9, 42, 75))):
            index = box.findText(name)
            box.setCurrentIndex(index)
            box.activated.emit(index)
            shown = self.color_at(0.5, 0.8)
            self.assertLess(max(abs(a - b) for a, b in zip(shown, wanted)), 8, (name, shown))

    def test_text(self):
        self.add(self.a)
        press(self.window, "Ctrl+T")
        inspector, layer = self.window.inspector, self.doc.layer
        self.assertEqual(layer.kind, "text")
        self.assertTrue(inspector.text.isVisible())
        self.assertIs(self.window.focusWidget(), inspector.text_box)
        QTest.keyClicks(inspector.text_box, "Big sale k s")  # letters must not trigger keys of the app
        self.assertEqual(self.doc.layer.text.text, "Big sale k s")
        self.assertEqual(len(self.doc.project.layers), 2)
        wide = self.doc.layer.width
        index = inspector.font_box.findText("Anton")
        inspector.font_box.setCurrentIndex(index)
        inspector.font_box.activated.emit(index)
        self.assertEqual(self.doc.layer.text.font, "Anton")
        self.assertNotEqual(self.doc.layer.width, wide)
        before = self.grab().astype(int)
        inspector.style_buttons["bold"].click()
        inspector._style("Text color", color="#ff0000")
        after = self.grab().astype(int)
        self.assertGreater((abs(after - before).max(-1) > 60).sum(), 200)
        press(self.window, "Ctrl+Z")
        press(self.window, "Ctrl+Z")
        press(self.window, "Ctrl+Z")
        self.assertEqual(self.doc.layer.text.font, "Montserrat")
        press(self.window, "Ctrl+Z")
        self.assertEqual(self.doc.layer.text.text, "Your text")

    # --- speed ---

    def test_every_clip_has_its_own_graph(self):
        one, = self.add(self.a)
        two, = self.add(self.b, start=3.0)
        w, lane = self.window, self.window.speed_lane
        click(self.timeline, self.spot(one, 1))
        w.player.show_frame(1.0)
        press(w, "K")
        w.player.show_frame(2.0)
        press(w, "K")
        self.assertEqual(len(self.layer(one).keys), 4)
        self.assertEqual(len(lane._state.shown_keys), 4)
        click(self.timeline, self.spot(two, 4))
        self.assertEqual(lane._state.shown_keys, [])
        self.assertFalse(w.speed.ramp)
        w.player.show_frame(4.0)
        press(w, "K")
        self.assertEqual((len(self.layer(one).keys), len(self.layer(two).keys)), (4, 3))
        self.assertAlmostEqual(lane.point(1).x(), lane.x_at(4.0), delta=1)
        # Dragging one of them changes that clip only.
        before = self.layer(one)
        place = lane.point(1)
        drag(lane, place, QPointF(lane.x_at(5.0), lane.y_at(0.5)), steps=10)
        self.assertAlmostEqual(self.layer(two).keys[1].speed, 0.5, delta=0.04)
        self.assertAlmostEqual(w.speed.key_time(1), 5, delta=0.1)
        self.assertEqual(self.layer(one), before)
        press(w, "Del")
        self.assertEqual(len(self.layer(two).keys), 2)
        self.assertEqual(len(self.doc.project.layers), 2)

    def test_speed_box(self):
        clip, = self.add(self.a)
        controls = self.window.speed_controls
        index = controls.preset_box.findText("0.5x")
        controls.preset_box.setCurrentIndex(index)
        controls.preset_box.activated.emit(index)
        self.assertAlmostEqual(self.layer(clip).length, 12, 2)
        self.window.player.show_frame(4.0)
        self.assertEqual(number_in(self.grab()), 60)
        controls.speed_box.setValue(2)
        self.assertAlmostEqual(self.layer(clip).length, 3, 2)

    # --- projects ---

    def test_save_open_and_title(self):
        clip, = self.add(self.a)
        self.doc.set_values("Opacity", opacity=30.0)
        self.assertIn("*", self.window.windowTitle())
        path = str(FOLDER / "my film.vfxproj")
        with mock.patch.object(QFileDialog, "getSaveFileName", return_value=(path, "")):
            press(self.window, "Ctrl+S")
        self.assertEqual(self.window.windowTitle(), "my film - FX Editor")
        saved = self.doc.project
        self.assertEqual(load_project(path), saved)
        self.doc.delete_selected()
        with mock.patch.object(QMessageBox, "exec", return_value=QMessageBox.Cancel):
            press(self.window, "Ctrl+N")
            self.assertEqual(len(self.doc.project.layers), 0)
            self.assertEqual(self.window.files.name, "my film")
        with mock.patch.object(QMessageBox, "exec", return_value=QMessageBox.Discard):
            press(self.window, "Ctrl+N")
        self.assertEqual(self.window.files.name, "Untitled")
        self.window.open_file(path)
        self.assertEqual(self.doc.project, saved)
        self.assertFalse(self.doc.dirty)
        self.window._fill_recent()
        self.assertEqual(self.window.recent_menu.actions()[0].text(), "my film.vfxproj")

    def test_recovery_after_a_crash(self):
        self.add(self.a)
        self.window.files.write_copy()
        lost = self.doc.project
        copy = self.window.files._copy_file()
        self.assertTrue(os.path.isfile(copy))
        with open(copy, "rb") as stream:
            data = stream.read()
        self.close()
        self.assertFalse(os.path.isfile(copy), "not left behind when closed properly")
        with open(copy, "wb") as stream:
            stream.write(data)
        self.open_window()
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            self.window.start()
        self.assertEqual(self.doc.project, lost)
        self.assertTrue(self.doc.dirty)

    def test_closing_asks(self):
        self.add(self.a)
        with mock.patch.object(QMessageBox, "exec", return_value=QMessageBox.Cancel):
            self.assertFalse(self.window.close())
        self.assertTrue(self.window.isVisible())

    def test_damaged_files(self):
        bad = FOLDER / "bad.mp4"
        bad.write_bytes(b"nothing" * 50)
        with mock.patch.object(QMessageBox, "warning") as warning:
            self.window.add_files([str(bad)])
            until(lambda: warning.called, "the message")
            self.window.add_files([str(FOLDER / "not there.mp4")])
            self.assertEqual(warning.call_count, 2)
        self.assertEqual(self.doc.project.layers, ())

    def test_selecting_a_file_while_ctrl_is_held(self):
        """The list must not keep the file from before: Remove would take the wrong one."""
        self.add(self.a)
        self.add(self.b)
        project, keyboard = self.window.project, self.window.windowHandle()
        project.select(self.a)
        QTest.keyPress(keyboard, Qt.Key_Control, Qt.ControlModifier)
        try:
            for _ in range(2):  # the second time must not switch it off
                project.select(self.b)
                self.assertEqual(project.selected_paths(), [self.b])
        finally:
            QTest.keyRelease(keyboard, Qt.Key_Control)

    def test_taking_out_a_file(self):
        self.add(self.a)
        self.add(self.b)
        self.window.project.select(self.b)
        self.window.project.remove_selected()
        self.assertEqual([layer.path for layer in self.doc.project.layers], [self.a])
        press(self.window, "Ctrl+Z")
        self.assertEqual(len(self.doc.project.layers), 2)
        self.assertEqual(self.window.project.list.topLevelItemCount(), 2)

    # --- export ---

    def test_export_from_the_window(self):
        from app.ui.export_dialog import ExportDialog
        self.add(self.a)
        self.add(picture_file(), start=1.0)
        until(lambda: self.window.exports.encoders.checked, "the encoders")
        output = str(FOLDER / "window.mp4")

        def fill(dialog):
            self.assertIn("2 layers", dialog.part_label.text())
            self.assertTrue(dialog.save_button.isEnabled())
            dialog.accept_output(output)
            return dialog.result()

        with mock.patch.object(ExportDialog, "exec", fill):
            press(self.window, "Ctrl+E")
        self.assertIsNotNone(self.window.exports.job)
        until(lambda: self.window.exports.job is None, "the export", 60)
        frames = frames_of(output, W, H)
        self.assertEqual([number_in(f) for f in frames], list(range(180)))
        self.assertTrue(self.window.exports.strip.folder_button.isVisible())

    def test_export_of_one_clip_can_be_copied(self):
        from app.ui.export_dialog import ExportDialog
        clip, = self.add(self.a)
        self.doc.change_layers("Trim", lambda layer: layer.change(first=2.0, last=4.0))
        until(lambda: self.window.exports.encoders.checked, "the encoders")

        def fill(dialog):
            until(lambda: dialog.save_button.isEnabled(), "the check")
            self.assertTrue(dialog.fast_button.isEnabled())
            with mock.patch.object(QMessageBox, "warning") as warning:
                dialog.accept_output(self.a)
                self.assertTrue(warning.called, "never over the original")
            dialog.accept_output(str(FOLDER / "one.mp4"))
            return dialog.result()

        with mock.patch.object(ExportDialog, "exec", fill):
            press(self.window, "Ctrl+E")
        until(lambda: self.window.exports.job is None, "the export", 60)
        self.assertEqual([number_in(f) for f in frames_of(str(FOLDER / "one.mp4"), W, H)], list(range(60, 120)))

    # --- Optical Flow and the cache ---

    def test_optical_flow_preview_of_two_clips(self):
        w = self.window
        until(lambda: w.flow.gpus.checked, "the graphics cards")
        if not w.flow.gpus.available:
            self.skipTest("no graphics card for the AI")
        small = counter("flow.mp4", frames=45, size=(320, 240), sound=False)
        one, = self.add(small)
        two, = self.add(small, start=1.0)
        self.doc.select([one, two])
        w.timeline.toggle_flow()
        self.assertTrue(self.layer(one).flow and self.layer(two).flow)
        w.rate_box.set_rate(60)
        until(lambda: "ready" in w.flow_label.text(), "the preview", 40)
        self.assertEqual(len(w.cache_bar.ranges), 1, w.cache_bar.ranges)
        segment = w.player.segment_for(self.layer(one), 0.5)
        self.assertIn("Cache", segment.path)
        w.player.show_frame(0.5)
        self.assertEqual(number_in(self.grab()), 15)
        # Purging while it is in use.
        w.purge("")
        until(lambda: not w.flow.purging, "the purge")
        self.assertEqual(number_in(self.grab()), 15)
        until(lambda: "ready" in w.flow_label.text(), "the preview again", 40)
        # A clip that is taken away needs nothing any more.
        self.doc.delete_selected()
        wait(600)
        self.assertFalse(w.flow.preview.active)

    def test_settings_window(self):
        from app.ui.settings_dialog import SettingsDialog

        def fill(dialog):
            for number in range(dialog.list.count()):
                dialog.list.setCurrentRow(number)
                wait(20)
            dialog.accept()
            return dialog.result()

        with mock.patch.object(SettingsDialog, "exec", fill):
            self.window.choose_settings()


def tearDownModule():
    clean_up()


if __name__ == "__main__":
    unittest.main()
