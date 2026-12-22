"""The Add menu and the Add tab, solids, and the 3D handles, in the real window."""
import os
import unittest
from unittest import mock

from tests.editor import FOLDER, clean_up, counter, drag, frames_of, picture_file, until, wait

import numpy as np
from PySide6.QtCore import QMimeData, QPointF, Qt
from PySide6.QtGui import QDropEvent
from PySide6.QtWidgets import QFileDialog, QMenu, QMessageBox

from app.effects.model import Key
from app.engine.motion_blur import Shutter
from app.export.formats import format_by_key
from app.export.render import RenderRequest
from app.project import space
from app.project.channels import channels
from app.project.files import load_project, save_project
from app.project.things import SOLIDS, SPACE
from app.settings.store import Settings
from app.ui.adding import ADD_MIME, Place
from app.ui.layer_timeline import FLOW_BOX, HEADER, LINES, ROW, SPACE_BOX
from app.ui.main_window import MainWindow
from app.ui.theme import theme
from app.ui.workspace import BEFORE_ADD

W, H = 640, 360


def cube_file(name: str = "box.obj") -> str:
    path = os.path.join(FOLDER, name)
    corners = [(x, y, z) for x in (0, 2) for y in (0, 1) for z in (0, 4)]
    faces = ((1, 2, 4, 3), (5, 7, 8, 6), (1, 5, 6, 2), (3, 4, 8, 7), (1, 3, 7, 5), (2, 6, 8, 4))
    with open(path, "w", encoding="utf-8") as file:
        file.writelines(f"v {x} {y} {z}\n" for x, y, z in corners)
        file.writelines("f " + " ".join(map(str, face)) + "\n" for face in faces)
    return path


class Adding(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        theme.apply()
        cls.clip = counter("add.mp4")

    def setUp(self):
        self.settings = Settings()
        self.settings.set("workspace", "")
        self.window = MainWindow(self.settings)
        self.window.controls.mute_button.setChecked(True)
        self.window.show()
        self.doc, self.timeline, self.video = self.window.document, self.window.timeline, self.window.video
        until(lambda: self.video.canvas.drawn > 0, "the window")
        wait(150)

    def tearDown(self):
        self.window.files.forget_copy()
        self.doc.mark_saved()
        self.window.close()
        self.window.deleteLater()
        wait(20)

    def names(self) -> list[str]:
        return [layer.name for layer in self.doc.project.layers]

    def make(self, key: str, **values):
        self.window.add_thing(key)
        if values:
            self.doc.change_layers("Test", lambda layer: layer.change(**values))
        return self.doc.layer

    def pull(self, start: QPointF, end: QPointF, modifiers=Qt.NoModifier):
        drag(self.video._overlay, start, end, modifiers)
        return self.doc.layer

    # --- the list ---

    def test_everything_can_be_added(self):
        tiles = self.window.adding.tiles
        for thing in (*SOLIDS, *SPACE):
            tiles[thing.key].wanted.emit(thing.key)
            self.assertEqual(self.doc.layer.name, "Light" if thing.key == "light" else thing.name)
            wait(20)
        count = len(self.doc.project.layers)
        self.assertEqual(count, len(SOLIDS) + len(SPACE))
        path = os.path.join(FOLDER, "all.vfxproj")
        save_project(self.doc.project, path)
        self.assertEqual(load_project(path).layers, self.doc.project.layers)
        for _ in range(count):
            self.window.undo()
        self.assertFalse(self.doc.project.layers)

    def test_goes_above_the_selected_layer_at_the_playhead(self):
        self.make("full")
        self.make("circle")
        self.make("star")
        self.doc.select([self.doc.project.layers[1].id])
        self.window.player.show_frame(1.0)
        layer = self.make("ring")
        self.assertEqual(self.names(), ["Star", "Ring", "Circle", "Full Frame"])
        self.assertAlmostEqual(layer.start, 1.0)

    def test_place_of_the_mouse(self):
        for key in ("full", "circle", "star"):
            self.make(key)
        x = HEADER + 400
        seconds = self.timeline._time(x)
        self.assertGreater(seconds, 0.2)
        menu = QMenu(self.window)
        self.doc.select(())
        self.window._fill_clip_menu(menu, QPointF(x, ROW * 1.5))
        parts = {action.text(): action.menu() for action in menu.actions()}
        self.assertEqual(list(parts), ["Tools", "Solids", "Media", "3D"])
        next(action for action in parts["Solids"].actions() if action.text() == "Line").trigger()
        self.assertEqual(self.names(), ["Star", "Line", "Circle", "Full Frame"])
        self.assertAlmostEqual(self.doc.layer.start, seconds)
        # Below all layers, and what covers everything starts at the beginning.
        self.window.add_thing("gradient", Place(*self.timeline.place_at(QPointF(x, ROW * 8))))
        self.assertEqual(self.names()[-1], "Gradient")
        self.assertEqual(self.doc.layer.start, 0)
        # The shortcuts look where the mouse is.
        with mock.patch.object(self.timeline, "under_mouse", return_value=(2, seconds)):
            self.window._menu_keys["add_text"].trigger()
            self.window._menu_keys["add_adjust"].trigger()
        self.assertEqual(self.names()[:4], ["Star", "Line", "Adjustment Layer", "Text"])
        self.assertAlmostEqual(self.doc.project.layers[3].start, seconds)
        menu.deleteLater()

    def test_menu_on_a_clip(self):
        self.make("star")
        menu = QMenu(self.window)
        self.window._fill_clip_menu(menu, QPointF(HEADER + 50, ROW / 2))
        self.assertEqual(menu.actions()[0].text(), "Add")
        self.assertIn("&Duplicate", [action.text() for action in menu.actions()])
        menu.deleteLater()

    def test_drop_from_the_tab(self):
        self.make("full")
        self.make("star")
        data = QMimeData()
        data.setData(ADD_MIME, b"cube")
        place = QPointF(HEADER + 300, ROW * 1.4)
        seconds = self.timeline._time(place.x())  # everything is shown smaller afterwards
        self.timeline.dropEvent(QDropEvent(place, Qt.CopyAction, data, Qt.LeftButton, Qt.NoModifier))
        self.assertEqual(self.names(), ["Star", "Cube", "Full Frame"])
        self.assertAlmostEqual(self.doc.layer.start, seconds)

    def test_files_are_on_the_list(self):
        self.window.import_files([self.clip, cube_file()])
        until(lambda: all(self.window.project.info(path) for path in self.doc.project.media), "reading")
        wait(50)
        key = f"file:{os.path.abspath(cube_file())}"
        groups = dict(self.window.catalog.groups())
        self.assertIn(key, [thing.key for thing in groups["3D"]])
        self.assertEqual(sum(thing.key.startswith("file:") for thing in groups["Media"]), 1)
        self.window.add_thing(key, Place(0, 0.5))
        until(lambda: self.doc.project.layers, "the model")
        layer = self.doc.layer
        self.assertEqual((layer.kind, layer.name, layer.start), ("model", "box.obj", 0.5))
        self.assertAlmostEqual(layer.depth / layer.width, 2, delta=0.01)
        self.assertAlmostEqual(layer.width / layer.height, 2, delta=0.01)

    def test_import_at_a_place(self):
        self.make("star")
        self.make("ring")
        with mock.patch.object(QFileDialog, "getOpenFileNames", return_value=([picture_file("p.png", 200, 100)], "")):
            self.window.add_thing("import", Place(1, 0.5))
        until(lambda: len(self.doc.project.layers) == 3, "the picture")
        self.assertEqual(self.names(), ["Ring", "p.png", "Star"])

    def test_models_that_cannot_be_read(self):
        for name, content, word in (("a.fbx", b"Kaydara", "FBX"), ("a.glb", b"glTF" + b"\x02" * 40, "damaged"), ("a.obj", b"# nothing", "nothing")):
            path = os.path.join(FOLDER, name)
            with open(path, "wb") as file:
                file.write(content)
            with mock.patch.object(QMessageBox, "warning") as warning:
                self.window.add_files([path])
                until(lambda: warning.called, name)
            self.assertIn(word, warning.call_args[0][2])
        self.assertFalse(self.doc.project.layers)

    def test_an_arrangement_from_before(self):
        w = self.window
        add = w.workspace.panels["add"]
        w.removeDockWidget(add)
        state = w.saveState(BEFORE_ADD).toBase64().data().decode("ascii")
        self.assertTrue(w.workspace.restore(state))
        wait(50)
        self.assertIn(add, w.tabifiedDockWidgets(w.workspace.panels["effects"]))
        w.workspace.reveal("add")
        wait(50)
        self.assertFalse(add.visibleRegion().isEmpty())

    # --- the Inspector ---

    def test_solid_settings(self):
        layer, panel = self.make("circle"), self.window.inspector.space
        self.assertTrue(panel.solid.isVisibleTo(self.window.inspector))
        panel._checks["solid", "invert"].click()
        self.assertTrue(self.doc.layer.solid.invert)
        self.assertTrue(self.doc.layer.active(0))
        panel._sizes["width"].setValue(700)
        self.assertEqual((self.doc.layer.width, self.doc.layer.height), (700, layer.height))
        shape = panel._choices["solid", "shape"]
        shape.activated.emit(shape.findData("star"))
        self.assertTrue(panel.points.isVisibleTo(panel.solid))
        panel.points.setValue(9)
        self.assertEqual((self.doc.layer.solid.shape, self.doc.layer.solid.points), ("star", 9))
        self.window.inspector._boxes["edge_soft"].setValue(25)
        self.assertEqual(self.doc.layer.edge_soft, 25)

    def test_sections_for_each_kind(self):
        panel, inspector = self.window.inspector.space, self.window.inspector
        for key, wanted in (("light", {"light"}), ("camera", {"camera", "aim"}), ("cube", {"material"}), ("star", {"solid"}), ("text", set())):
            self.window.add_thing(key)
            seen = {name for name in ("solid", "camera", "light", "aim", "material") if getattr(panel, name).isVisibleTo(inspector)}
            self.assertEqual(seen, wanted, key)
            self.assertEqual(inspector.crop.isVisibleTo(inspector), key == "star")

    def test_box_in_the_timeline(self):
        layer = self.make("star")
        place = QPointF(HEADER - LINES - 20 - FLOW_BOX - SPACE_BOX / 2, ROW / 2)
        self.assertEqual(self.timeline.hit(place).part, "space")
        before = np.array(self.video.outline(layer).boundingRect().getRect())
        drag(self.timeline, place, place)
        self.assertTrue(self.doc.layer.deep)
        self.assertLess(abs(np.array(self.video.outline(self.doc.layer).boundingRect().getRect()) - before).max(), 0.01)
        drag(self.timeline, place, place)
        self.assertFalse(self.doc.layer.deep)
        self.make("camera")
        self.assertNotEqual(self.timeline.hit(place).part, "space")

    # --- in the preview ---

    def seen(self, layer) -> QPointF:
        place = self.video.space.spot(self.video.space.pivot(layer))
        return self.video.to_screen(place.x(), place.y())

    def test_dragging_a_turned_layer_follows_the_mouse(self):
        self.make("camera", x=900.0, y=-500.0)
        layer = self.make("star", deep=True, turn_y=40.0, turn_x=10.0, z=200.0)
        begin = self.seen(layer)
        away = QPointF(-55, 40)
        grab = begin + QPointF(-25, -18)  # beside the arrows
        self.assertEqual(self.video.part_at(grab), "move")
        with mock.patch.object(self.video, "_stick", side_effect=lambda layer, moved, off: moved):
            layer = self.pull(grab, grab + away)
        end = self.seen(layer)
        self.assertLess((end - begin - away).manhattanLength(), 1.5)
        self.assertNotEqual(layer.z, 200)

    def test_arrows(self):
        self.make("camera", x=1400.0, y=-600.0)
        layer = self.make("cube", turn_x=0.0, turn_y=0.0)
        for name in "xyz":
            end, way, _ = self.video.space.arrows(layer)[name]
            place = end - way * 12
            self.assertEqual(self.video.part_at(place), f"axis {name}")
            before, seen = layer, self.seen(layer)
            layer = self.pull(place, place + way * 40)
            self.assertGreater(getattr(layer, name), getattr(before, name) + 20)
            self.assertEqual([getattr(layer, other) for other in "xyz" if other != name], [getattr(before, other) for other in "xyz" if other != name])
            self.assertLess((self.seen(layer) - seen - way * 40).manhattanLength(), 14, name)

    def test_corner_of_a_tilted_layer(self):
        layer = self.make("star", deep=True, turn_y=50.0)
        corner = self.video.point_on(layer, 1, 1)
        middle = self.seen(layer)
        goal = corner + (corner - middle) * 0.5
        layer = self.pull(corner, goal)
        self.assertGreater(layer.scale_x, 125)
        self.assertLess((self.video.point_on(layer, 1, 1) - goal).manhattanLength(), 25)

    def test_flying(self):
        self.make("cube")
        camera = self.make("camera")
        project = self.doc.project
        far = np.linalg.norm([camera.x, camera.y, camera.z])
        grab = QPointF(self.video.rect().center()) + QPointF(-120, -60)
        camera = self.pull(grab, grab + QPointF(100, 30))
        self.assertLess(camera.x, -500)
        self.assertLess(camera.y, -100)  # dragged down: seen from above
        self.assertAlmostEqual(np.linalg.norm([camera.x, camera.y, camera.z]), far, delta=1)
        self.assertEqual(camera.aim_x, 0)
        x, y, _ = space.point_on_screen(self.doc.project, (project.width / 2, project.height / 2, 0), 0)
        self.assertAlmostEqual(x, project.width / 2, delta=1)
        # Sliding takes the picture along with the mouse.
        camera = self.pull(grab, grab + QPointF(60, 0), Qt.ShiftModifier)
        x, y, _ = space.point_on_screen(self.doc.project, (project.width / 2, project.height / 2, 0), 0)
        seen = self.video.to_screen(x, y) - self.video.to_screen(project.width / 2, project.height / 2)
        self.assertLess((seen - QPointF(60, 0)).manhattanLength(), 2)
        before = camera.z
        self.assertTrue(self.video.wheel(2))
        self.assertNotEqual(self.doc.layer.z, before)
        # A click without dragging selects what is there.
        place = self.seen(project.layers[-1])
        drag(self.video._overlay, place, place)
        self.assertEqual(self.doc.layer.kind, "model")
        self.assertFalse(self.video.wheel(1))

    def test_a_free_camera_keeps_looking_ahead(self):
        camera = self.make("camera")
        self.window.inspector.space._checks["camera", "aims"].click()
        self.assertFalse(self.doc.layer.camera.aims)
        grab = QPointF(self.video.rect().center())
        camera = self.pull(grab, grab + QPointF(80, 40))
        self.assertGreater(abs(camera.turn_y), 10)
        project = self.doc.project
        x, y, _ = space.point_on_screen(project, (project.width / 2, project.height / 2, 0), 0)
        self.assertAlmostEqual(x, project.width / 2, delta=2)
        self.assertAlmostEqual(y, project.height / 2, delta=2)

    def test_light_and_its_aim(self):
        layer = self.make("light")
        shape = self.window.inspector.space._choices["light", "kind"]
        shape.activated.emit(shape.findData("spot"))
        layer = self.doc.layer
        icon = self.video.outline(layer).boundingRect().center()
        self.assertTrue(self.video.canvas.picture_rect().contains(icon))
        aim = self.video.space.aim(layer)
        self.assertEqual(self.video.part_at(aim), "aim")
        moved = self.pull(aim, aim + QPointF(50, 20))
        self.assertGreater(moved.aim_x, 60)
        self.assertEqual((moved.x, moved.y, moved.z), (layer.x, layer.y, layer.z))
        self.doc.select(())
        drag(self.video._overlay, icon, icon)
        self.assertEqual(self.doc.layer.kind, "light")

    def test_linked_by_the_usual_option(self):
        cube = self.make("cube")
        light = self.make("light")
        leader = self.make("adjust", deep=True)
        for one in (cube, light):
            self.doc.select([one.id])
            self.window.inspector.links.link_by_id(one.id, leader.id)
        now = lambda one: space.place_in_space(self.doc.project, self.doc.project.layer(one.id), 0)[:3, 3]
        before = [now(one) for one in (cube, light)]
        self.doc.select([leader.id])
        self.doc.change_layers("Test", lambda layer: layer.change(z=300.0, x=100.0))
        for one, old in zip((cube, light), before):
            np.testing.assert_allclose(now(one) - old, (100, 0, 300), atol=0.01)

    def test_keyframes_for_depth(self):
        self.make("star", deep=True)
        inspector = self.window.inspector
        inspector.animate(inspector.animated["z"], True)
        self.window.player.show_frame(1.0)
        inspector._boxes["z"].setValue(500)
        layer = self.doc.layer
        self.assertEqual([key.value for key in layer.move_keys("z")], [0, 500])
        self.assertTrue(any("Z" in channel.name for channel in channels(layer)))
        self.assertTrue(self.window.graph_state.channels)


    # --- the same everywhere ---

    def live(self, seconds: float, size: tuple[int, int]) -> np.ndarray:
        w, canvas = self.window, self.video.canvas
        w.player.show_frame(seconds)
        until(w.player.ready, "the picture")
        canvas.makeCurrent()
        data = np.empty((size[1], size[0], 4), np.uint8)
        canvas._compositor.compose(size, (W, H), w.player.items())
        canvas._compositor.read_into(data)
        canvas.doneCurrent()
        return data[..., :3].astype(int)

    def test_preview_cache_and_export_are_the_same(self):
        w = self.window
        self.doc.edit("Small", self.doc.project.change(width=W, height=H))
        w.add_files([cube_file()])
        until(lambda: self.doc.project.layers, "the model")
        self.doc.change_layers("Test", lambda layer: layer.change(x=-90.0, turn_y=30.0))
        self.make("star", deep=True, width=100, height=100, x=90.0)
        self.make("light", flicker=60.0, flare=50.0)
        self.make("camera")
        self.doc.change_layers("Test", lambda layer: layer.with_move("x", (Key(0.0, -300.0), Key(1.0, 300.0))))
        self.doc.change_layers("Short", lambda layer: layer.change(last=1.0), layers=list(self.doc.project.layers))
        until(lambda: w.frames.idle and w.frames.ranges(), "the cache", 40)
        size = w.frames._size
        for number in (0, 10, 25):
            kept = w.frames.find(self.doc.project, number / 30, size)
            self.assertIsNotNone(kept, number)
            kept = kept.reshape(size[1], size[0], 4)[..., :3].astype(int)
            self.assertLessEqual(abs(kept - self.live(number / 30, size)).max(), 2, number)
        pictures = {number: self.live(number / 30, (W, H)) for number in (0, 10, 25)}
        self.assertGreater(abs(pictures[0] - pictures[25]).mean(), 3)
        output = str(FOLDER / "space.mp4")
        w.start_export(RenderRequest(project=self.doc.project, sounds=w.sounds, output=output, format=format_by_key("mp4_h264"),
                                     quality=0, flow=None, mute_below=0.25, masks=w.masks, shutter=Shutter()))
        until(lambda: w.exports.job is None, "the export", 60)
        frames = frames_of(output, W, H).astype(int)
        self.assertEqual(len(frames), 30)
        for number, live in pictures.items():
            self.assertLess(abs(frames[number] - live).mean(), 3, number)


def tearDownModule():
    clean_up()


if __name__ == "__main__":
    unittest.main()
