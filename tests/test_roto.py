"""Checks for the Roto Brush: the masks and their files, drawing with them, the
AI itself on a video whose right answer is known, and the tool in the window.

Run:  .venv\\Scripts\\python.exe -m unittest tests.test_roto
"""
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMenu, QMessageBox

from tests import test_editor_export as export_helper
from tests import test_editor_window as helper
from tests.editor import FOLDER, clean_up, drag, ffmpeg, frames_of, press, until, wait

import cv2
import moderngl
from app.effects.library import make
from app.effects.model import Key
from app.engine.compositor import Compositor, Item
from app.engine.decoder import Picture
from app.export.render import RenderRequest, plain_layer
from app.project.channels import channels
from app.project.files import ProjectError, load_project, save_project
from app.project.model import Layer, Project
from app.roto.edges import Finish, finished
from app.roto.model import BY_HAND, FOLLOWED, TOUCHED, Masks, Roto
from app.roto.select import Stroke, touched
from app.roto.shown import ShownMasks
from app.roto.store import MaskStore, folder_of
from app.roto.worker import FollowTask, RotoWorker
from app.settings.store import Settings
from app.ui.theme import theme

W, H, RATE, COUNT = 640, 360, 30, 30
FRAME = 1 / RATE


def ball(number: int) -> tuple[int, int]:
    return 160 + number * 8, 180 + round(40 * np.sin(number / 6))


def truth(number: int) -> np.ndarray:
    mask = np.zeros((H, W), np.uint8)
    cv2.circle(mask, ball(number), 50, 255, -1)
    return mask


def moving(name: str = "ball.mp4") -> str:
    """An orange ball that moves over a busy background."""
    path = FOLDER / name
    if not path.exists():
        rough = np.random.default_rng(3).integers(40, 150, (H // 20, W // 20, 3), dtype=np.uint8)
        ground = cv2.resize(rough, (W, H), interpolation=cv2.INTER_CUBIC)
        ground[..., 0] //= 2
        data = bytearray()
        for number in range(COUNT):
            frame = ground.copy()
            cv2.circle(frame, ball(number), 50, (240, 130, 20), -1, cv2.LINE_AA)
            data += frame.tobytes()
        ffmpeg("-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", RATE, "-i", "pipe:0", "-c:v", "libx264",
               "-preset", "veryfast", "-crf", "12", "-g", "15", "-pix_fmt", "yuv420p", "-vf",
               "scale=out_color_matrix=bt709:out_range=tv", "-colorspace", "bt709", "-color_range", "tv", path,
               data=bytes(data))
    return str(path)


def alike(one: np.ndarray, other: np.ndarray) -> float:
    """1 if both masks are the same."""
    one, other = one >= 128, other >= 128
    return (one & other).sum() / max((one | other).sum(), 1)


def name_of(number: int) -> str:
    return f"{number:020x}"


def clip(**values) -> Layer:
    return Layer(**{"id": 1, "kind": "video", "name": "x", "path": moving(), "last": COUNT / RATE, "width": W,
                    "height": H, "rate": float(RATE), "media_length": COUNT / RATE, **values})


class Rules(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(dir=FOLDER)
        self.store = MaskStore(self.folder)

    def tearDown(self):
        shutil.rmtree(self.folder, ignore_errors=True)

    def test_masks_know_their_frame(self):
        masks = Masks((0.0, FRAME, 2 * FRAME, 1.0), tuple(map(name_of, range(4))), "0120")
        self.assertEqual([masks.here(time, FRAME) for time in (0.0, 0.02, 0.034, 0.09, 0.5, 1.01)], [0, 0, 1, 2, -1, 3])
        first, second, part = masks.pair(FRAME * 1.5, FRAME)
        self.assertEqual((first, second), (1, 2))
        self.assertAlmostEqual(part, 0.5)
        self.assertIsNone(masks.pair(0.5, FRAME), "a gap is not bridged")
        new = masks.merged(Masks((FRAME + 0.001, 0.5), (name_of(8), name_of(9)), "00"), FRAME)
        self.assertEqual(new.ids, tuple(map(name_of, (0, 8, 2, 9, 3))))
        self.assertEqual(new.without(1).marks, "0200")

    def test_files_go_beside_the_project(self):
        mask = truth(0)
        name = self.store.add(mask)
        np.testing.assert_array_equal(MaskStore(self.folder).load(name), mask)
        project = f"{self.folder}/My film.vfxproj"
        self.store.copy_to(project, [name, name_of(1)])
        self.assertEqual(folder_of(project).name, "My film masks")
        other = MaskStore(f"{self.folder}/nothing")
        self.assertEqual(other.missing([name]), 1)
        other.use_project(project)
        self.assertEqual(other.missing([name]), 0)
        renamed = MaskStore(f"{self.folder}/nothing")
        renamed.use_project(f"{self.folder}/Other.vfxproj", "My film masks")
        self.assertIsNotNone(renamed.load(name), "the folder that the project file names")

    def test_edges(self):
        mask = truth(0)
        np.testing.assert_array_equal(finished(mask, Finish(0, 0, 0, 0), None, 0, ()), mask)
        area = lambda values: (finished(mask, Finish(*values), None, 0, ()) >= 128).sum()
        plain = area((0, 0, 0, 0))
        self.assertAlmostEqual(area((0, 0, 10, 0)) / plain, 1.44, delta=0.06)
        self.assertAlmostEqual(area((0, 0, -10, 0)) / plain, 0.64, delta=0.06)
        soft = finished(mask, Finish(20, 0, 0, 0), None, 0, ())
        self.assertEqual(soft.shape, (H // 2, W // 2), "soft ones need less detail")
        soft = cv2.resize(soft, (W, H))
        self.assertGreater(((soft > 10) & (soft < 245)).sum(), 2500)
        x, y = ball(0)
        self.assertEqual(soft[y, x], 255)

    def test_touching_up(self):
        mask = touched(np.zeros((H, W), np.uint8), Stroke(True, ((0.2, 0.5), (0.8, 0.5)), 0.05))
        self.assertEqual((mask[180, 320], mask[180, 135], mask[100, 320]), (255, 255, 0))
        mask = touched(mask, Stroke(False, ((0.5, 0.5),), 0.05))
        self.assertEqual((mask[180, 320], mask[180, 200]), (0, 255))

    def test_saving(self):
        masks = Masks((0.0, 0.033333, 0.066667), tuple(map(name_of, range(3))), "102")
        one = clip(roto=Roto(masks, True, False, True), mask_feather=4.0).with_move(
            "mask_grow", (Key(0, -3.0), Key(1, 5.0)))
        path = f"{self.folder}/a.vfxproj"
        project, _ = Project().add_layer(one)
        save_project(project, path)
        self.assertEqual(load_project(path), project)
        self.assertIsNone(plain_layer(project), "has to be drawn frame by frame")
        saved = json.loads(Path(path).read_text(encoding="utf-8"))
        for key, value in (("ids", "../../x y z"), ("marks", "10"), ("marks", "109"), ("times", "0 2 1")):
            broken = json.loads(json.dumps(saved))
            broken["project"]["layers"][0]["roto"]["masks"][key] = value
            with open(path, "w", encoding="utf-8") as stream:
                json.dump(broken, stream)
            with self.assertRaises(ProjectError, msg=value):
                load_project(path)

    def test_old_projects_open(self):
        path = f"{self.folder}/old.vfxproj"
        project, _ = Project().add_layer(clip())
        save_project(project, path)
        saved = json.loads(Path(path).read_text(encoding="utf-8"))
        saved.pop("masks")
        for key in [key for key in saved["project"]["layers"][0] if key == "roto" or key.startswith("mask_")]:
            del saved["project"]["layers"][0][key]
        with open(path, "w", encoding="utf-8") as stream:
            json.dump(saved, stream)
        self.assertEqual(load_project(path), project)


class Drawing(unittest.TestCase):
    def setUp(self):
        self.context = moderngl.create_context(standalone=True, require=330)
        self.compositor = Compositor(self.context)

    def tearDown(self):
        self.compositor.release()
        self.context.release()

    def draw(self, view: int = 0, **values) -> np.ndarray:
        one = Layer(**{"id": 1, "kind": "image", "name": "x", "last": 5.0, "width": 60, "height": 40, "roto": Roto(), **values})
        data = np.full((40, 60, 4), 200, np.uint8)
        data[..., 3] = 255
        mask = np.zeros((40, 60), np.uint8)
        mask[:20, :30] = 255  # the top left quarter
        picture = Picture(0.0, "rgba", ((data.tobytes(), 240, 40),), 60, 40)
        self.compositor.compose((60, 40), (60, 40), [Item(one, picture, mask=mask, view=view)])
        result = bytearray(60 * 40 * 4)
        self.compositor.read_into(result)
        return np.frombuffer(result, np.uint8).reshape(40, 60, 4)

    def corners(self, picture) -> list[int]:
        return [int(picture[y, x, 0]) for y, x in ((8, 10), (8, 50), (32, 10), (32, 50))]

    def test_subject_or_background(self):
        self.assertEqual(self.corners(self.draw()), [200, 0, 0, 0])
        self.assertEqual(self.corners(self.draw(roto=Roto(background=True))), [0, 200, 200, 200])

    def test_effects_come_after_the_cut(self):
        shown = self.draw(effects=(make("blur", 5).with_value("amount", 4.0),))
        self.assertEqual(shown[32, 50, 0], 0)
        self.assertGreater(shown[10, 32, 0], 20, "the cut edge is what gets blurred")
        self.assertGreater(shown[8, 10, 0], 150)

    def test_views(self):
        self.assertEqual(self.corners(self.draw(3)), [255, 0, 0, 0])
        overlay = self.draw(2)
        self.assertEqual(tuple(overlay[8, 10, :3]), (200, 200, 200))
        self.assertGreater(int(overlay[32, 50, 0]), int(overlay[32, 50, 1]) + 80)
        outline = self.draw(1)
        self.assertEqual(self.corners(outline), [200] * 4)
        self.assertLess(outline[8, 28:32, 1].min(), 100)


class Engine(unittest.TestCase):
    """The worker without the window."""

    @classmethod
    def setUpClass(cls):
        cls.store = MaskStore(FOLDER / "engine")
        cls.worker = RotoWorker(cls.store)
        cls.names = [cls.store.add(truth(number)) for number in range(COUNT)]
        moving()

    @classmethod
    def tearDownClass(cls):
        cls.worker.close()

    def follow(self, marks: dict[int, str], start: int, *ways, **values) -> Masks:
        masks = Masks(tuple(round(n * FRAME, 6) for n in sorted(marks)), tuple(self.names[n] for n in sorted(marks)),
                      "".join(marks[n] for n in sorted(marks)))
        done, failed = [], []
        self.worker.follow_done.connect(done.append)
        self.worker.failed.connect(lambda task, text: failed.append(text))
        self.task = FollowTask(clip(roto=Roto(masks), **values), start * FRAME, ways)
        self.worker.add(self.task)
        until(lambda: done or failed, "following", 60)
        self.worker.follow_done.disconnect()
        self.worker.failed.disconnect()
        self.assertEqual(failed, [])
        return self.task.masks

    def numbers(self, masks: Masks) -> list[int]:
        return [round(time * RATE) for time in masks.times]

    def test_both_ways(self):
        found = self.follow({12: BY_HAND}, 12, 1, -1)
        self.assertEqual(self.numbers(found), [n for n in range(COUNT) if n != 12])
        for number, name in zip(self.numbers(found), found.ids):
            self.assertGreater(alike(self.store.load(name), truth(number)), 0.93, number)
        self.assertIsNone(self.task.lost)
        self.assertAlmostEqual(self.task.done, 1.0, delta=0.05)

    def test_only_the_clip(self):
        found = self.follow({12: BY_HAND}, 12, 1, -1, first=8 * FRAME, last=18 * FRAME)
        self.assertEqual(self.numbers(found), [8, 9, 10, 11, 13, 14, 15, 16, 17])

    def test_stops_at_the_next_correction(self):
        marks = {number: FOLLOWED for number in range(COUNT)}
        found = self.follow({**marks, 5: BY_HAND, 15: BY_HAND}, 5, 1)
        self.assertEqual(self.numbers(found), list(range(6, 15)))

    def test_goes_on_from_a_lone_correction(self):
        found = self.follow({5: BY_HAND, 15: BY_HAND}, 5, 1)
        self.assertEqual(self.numbers(found), [n for n in range(6, COUNT) if n != 15])

    def test_touched_frames_stay(self):
        found = self.follow({5: BY_HAND, 9: TOUCHED}, 5, 1, last=14 * FRAME)
        self.assertEqual(self.numbers(found), [6, 7, 8, 10, 11, 12, 13])


class Exports(export_helper.Layered):
    """Only the setting up comes from there."""

    def test_the_cut_out_and_its_edge(self):
        store = MaskStore(FOLDER / "export")
        masks = Masks(tuple(round(n * FRAME, 6) for n in range(20)), tuple(store.add(truth(n)) for n in range(20)),
                      "1" + "0" * 19)
        one = clip(roto=Roto(masks)).with_move("mask_grow", (Key(0, 0.0, "hold"), Key(0.4, -20.0, "hold")))
        project, _ = Project(width=W, height=H, rate=float(RATE)).add_layer(one)

        def with_masks(*args, **values):
            return RenderRequest(*args, **values, masks=store)
        with mock.patch.object(export_helper, "RenderRequest", with_masks):
            frames = frames_of(self.export(project), W, H).astype(int)
        self.assertEqual(len(frames), COUNT)
        for number in (0, 7, 11):
            seen = (frames[number].max(-1) > 30).astype(np.uint8) * 255
            self.assertGreater(alike(seen, truth(number)), 0.95, number)
        small = (frames[15].max(-1) > 30).sum() / (truth(15) > 0).sum()
        self.assertAlmostEqual(small, 0.36, delta=0.05)
        self.assertGreater((frames[25].max(-1) > 30).mean(), 0.95, "no mask there: the whole picture")


for _name in [name for name in dir(export_helper.Layered) if name.startswith("test_")]:
    setattr(Exports, _name, None)


class Window(unittest.TestCase):
    open_window, close, layer, grab = (getattr(helper.Window, name) for name in ("open_window", "close", "layer", "grab"))
    tearDown = helper.Window.tearDown

    @classmethod
    def setUpClass(cls):
        theme.apply()
        cls.clip = moving()

    def setUp(self):
        self.settings = Settings()
        self.open_window()
        self.w = self.window
        self.tool = self.w.roto
        self.said = []
        self.tool.notice.connect(self.said.append)
        self.w.add_files([self.clip], 0.0)
        until(lambda: self.doc.project.layers, "adding")
        until(self.w.player.ready, "the picture")

    @property
    def masks(self) -> Masks:
        roto = self.doc.project.layers[0].roto
        return roto.masks if roto else Masks()

    def mask(self, number: int) -> np.ndarray:
        return self.w.masks.load(self.masks.ids[self.masks.here(number * FRAME, FRAME)])

    def paint(self, start, end, modifiers=Qt.NoModifier):
        area = self.w.video
        before = self.masks
        drag(area._overlay, area.to_screen(*start), area.to_screen(*end), modifiers)
        until(lambda: not self.tool.thinking, "the AI", 40)
        return self.masks != before

    def go(self, number: int):
        self.w.player.show_frame(number * FRAME)
        until(self.w.player.ready, "the picture")

    def track(self, *ways):
        self.tool.follow(*ways)
        until(lambda: not self.tool.job, "tracking", 60)

    def test_select_track_correct_freeze(self):
        press(self.w, "Alt+W")
        self.assertTrue(self.tool.active)
        self.tool.set(size=24.0)
        self.go(10)
        x, y = ball(10)
        self.assertTrue(self.paint((x - 20, y), (x + 20, y)))
        self.assertGreater(alike(self.mask(10), truth(10)), 0.93)
        self.assertEqual(self.masks.marks, BY_HAND)
        steps = len(self.doc._undo)
        self.track(1, -1)
        self.assertEqual(len(self.masks.times), COUNT)
        self.assertEqual(len(self.doc._undo), steps + 1, "one step")
        self.assertGreater(min(alike(self.mask(n), truth(n)) for n in range(COUNT)), 0.92)
        self.assertAlmostEqual(self.w.player.position, 10 * FRAME, delta=0.002)
        # What is seen: only the ball, once the brush is off.
        self.tool.set_active(False)
        self.go(20)
        shown = self.grab().astype(int)
        size = shown.shape[1] / W
        x, y = ball(20)
        self.assertGreater(shown[round(y * size), round(x * size), 0], 200)
        self.assertLess(shown[10, 10].max(), 8)
        # Touching up one frame leaves the others alone.
        before = self.masks
        self.tool.set_active(True)
        self.tool.set(touch_up=True, size=40.0)
        self.assertTrue(self.paint((40, 40), (100, 40)))
        self.assertEqual(self.mask(20)[40, 70], 255)
        self.assertEqual(self.masks.marks[20], TOUCHED)
        self.assertEqual(sum(a != b for a, b in zip(before.ids, self.masks.ids)), 1)
        self.paint((40, 40), (100, 40), Qt.AltModifier)
        self.assertEqual(self.mask(20)[40, 70], 0)
        press(self.w, "Ctrl+Z")
        press(self.w, "Ctrl+Z")
        self.assertEqual(self.masks, before)
        # Frozen: nothing changes it.
        self.tool.freeze(True)
        self.assertFalse(self.tool.active)
        self.tool.set_active(True)
        self.assertFalse(self.tool.active)
        self.tool.delete()
        self.assertEqual(self.masks, before)
        until(lambda: not self.tool.worker.loaded, "freeing the memory")
        self.tool.freeze(False)
        self.tool.delete()
        self.assertIsNone(self.doc.project.layers[0].roto)
        press(self.w, "Ctrl+Z")
        self.assertEqual(self.masks, before)

    def test_stopping_keeps_what_is_there(self):
        self.tool.set_active(True)
        x, y = ball(0)
        self.paint((x - 20, y), (x + 20, y))
        self.tool.follow(1)
        until(lambda: self.tool.job.masks.times, "the first frames", 30)
        self.assertFalse(self.paint((x, y), (x + 9, y)), "no painting meanwhile")
        self.tool.stop()
        until(lambda: not self.tool.job, "stopping")
        self.assertGreater(len(self.masks.times), 1)
        self.assertLess(len(self.masks.times), COUNT)

    def test_what_is_selected_is_always_visible(self):
        """With the cut-out off, and with another clip in front."""
        self.tool.set_active(True)
        x, y = ball(0)
        self.paint((x - 20, y), (x + 20, y))
        self.tool.change_roto("off", on=False)
        one = self.doc.project.layers[0]
        self.doc.duplicate_selected()
        self.doc.select([one.id])
        self.tool.set_active(True)
        self.assertEqual(self.tool.layer.id, one.id)

        def pink() -> int:
            shown = self.grab().astype(int)
            return ((shown[..., 0] > 200) & (shown[..., 1] < 90) & (shown[..., 2] > 170)).sum()
        self.assertGreater(pink(), 100)
        self.tool.set_active(False)
        self.assertEqual(pink(), 0)
        self.tool.set_active(True)
        self.paint((x - 10, y), (x + 10, y))
        self.assertTrue(self.tool.roto.on, "painting turns it on again")

    def test_picture_and_mask_stay_together(self):
        """Also while a soft edge is still being worked out, and when playing."""
        store = self.w.masks
        masks = Masks(tuple(round(n * FRAME, 6) for n in range(COUNT)), tuple(store.add(truth(n)) for n in range(COUNT)),
                      BY_HAND + FOLLOWED * (COUNT - 1))
        self.doc.change_layers("x", lambda old: old.change(roto=Roto(masks), mask_feather=18.0, mask_steady=8.0),
                               layers=[self.doc.project.layers[0]])
        player, seen = self.w.player, []
        real = player.items

        def watched():
            items = real()
            for item in items:
                if item.mask is not None:
                    middle = cv2.moments(item.mask)
                    seen.append((item.picture.time, middle["m10"] / middle["m00"] * W / item.mask.shape[1]))
            return items
        with mock.patch.object(player, "items", watched):
            self.go(0)
            player.play()
            until(lambda: player.paused, "the end", 10)
        self.assertGreater(len({time for time, _ in seen}), COUNT * 0.7)
        for time, across in seen:
            self.assertAlmostEqual(across, ball(round(time * RATE))[0], delta=2.5, msg=time)

    def test_edges_are_finished_ahead(self):
        """The whole clip, without playing it; kept on the disk as well."""
        store, tool = self.w.masks, self.tool
        masks = Masks(tuple(round(n * FRAME, 6) for n in range(COUNT)), tuple(store.add(truth(n)) for n in range(COUNT)),
                      BY_HAND + FOLLOWED * (COUNT - 1))
        one = self.doc.project.layers[0]
        self.doc.change_layers("x", lambda old: old.change(roto=Roto(masks), mask_feather=6.0, mask_steady=20.0), layers=[one])
        until(lambda: self.w.cache_bar.ranges == [(0.0, COUNT * FRAME)], "the green bar")
        one = self.doc.project.layers[0]
        for number in range(COUNT):
            self.assertTrue(tool.shown.ready(one, masks.times[number]), number)
        # Another start of the app reads them instead of making them.
        other = ShownMasks(store, cache=self.w.cache)
        with mock.patch.object(other, "_make", side_effect=AssertionError("made again")):
            other.finish(one, masks.times[7])
        np.testing.assert_array_equal(other.get(one, masks.times[7])[1], tool.shown.get(one, masks.times[7])[1])
        other.close()
        self.doc.change_layers("x", lambda old: old.change(mask_feather=9.0), layers=[one])
        self.assertEqual(self.w.cache_bar.ranges, [], "nothing of the new setting is ready yet")
        until(lambda: self.w.cache_bar.ranges == [(0.0, COUNT * FRAME)], "the green bar again")

    def test_memory_for_edges_is_limited(self):
        shown = ShownMasks(self.w.masks)
        masks = Masks(tuple(round(n * FRAME, 6) for n in range(COUNT)),
                      tuple(self.w.masks.add(truth(n)) for n in range(COUNT)), FOLLOWED * COUNT)
        one = clip(roto=Roto(masks), mask_feather=4.0)
        with mock.patch("app.roto.shown._KEEP", 10 * W * H):
            for feather in (4.0, 5.0):
                shown.new_round()
                for time in masks.times:
                    shown.finish(one.change(mask_feather=feather), time)
                self.assertEqual(len(shown._done), 10)
                self.assertEqual(shown._room, 10 * W * H)
                self.assertEqual({wish.finish.feather for wish in shown._done}, {feather})
            shown._work(shown._wish(one, masks.times[20], True), "")  # what is needed now always gets in
            self.assertTrue(shown.ready(one, masks.times[20]))
        shown.close()

    def test_paints_on_the_clip_that_is_seen(self):
        one = self.doc.project.layers[0]
        self.doc.duplicate_selected()
        other = next(layer for layer in self.doc.project.layers if layer.id != one.id)
        self.doc.change_layers("x", lambda old: old.change(start=one.end), layers=[other])
        self.doc.select([one.id])
        self.tool.set_active(True)
        self.go(COUNT + 10)
        x, y = ball(10)
        self.paint((x - 20, y), (x + 20, y))
        self.assertEqual(self.tool.layer.id, other.id)
        self.assertEqual(len(self.layer(other.id).roto.masks.times), 1)
        self.assertIsNone(self.layer(one.id).roto)

    def test_right_click_menu_twice(self):
        self.doc.select([self.doc.project.layers[0].id])
        for _ in range(2):
            menu = QMenu()
            self.w._fill_clip_menu(menu, None)
            self.assertIn("Effects", [action.text().replace("&", "") for action in menu.actions()])
            menu.deleteLater()
            del menu
            wait(30)
        self.assertTrue(self.w._effects_menu.actions())

    def test_brush_size_and_escape(self):
        self.tool.set_active(True)
        self.tool.set(size=40.0)
        area = self.w.video
        drag(area._overlay, area.to_screen(200, 100), area.to_screen(260, 100), Qt.ControlModifier)
        self.assertAlmostEqual(self.tool.size, 100, delta=3)
        self.assertIsNone(self.doc.project.layers[0].roto)
        self.assertTrue(area.cancel_placing())
        self.assertFalse(self.tool.active)

    def test_hints_when_something_is_missing(self):
        self.tool.set_active(True)
        self.assertFalse(self.paint((100, 100), (120, 100), Qt.AltModifier))
        self.assertIn("nothing to take out", self.said[-1])
        self.tool.follow(1)
        self.assertIn("Paint over the subject first", self.said[-1])
        self.doc.select([])
        self.assertFalse(self.tool.active)
        self.tool.set_active(True)
        self.assertIn("Select a video", self.said[-1])

    def test_panel_keyframes(self):
        self.w.masks.add(truth(0))
        one = self.doc.project.layers[0]
        masks = Masks((0.0,), (self.w.masks.add(truth(0)),), BY_HAND)
        self.doc.change_layers("x", lambda old: old.change(roto=Roto(masks)), layers=[one])
        panel = self.w.roto_controls
        panel.animated["mask_grow"].watch.click()
        self.go(15)
        panel._boxes["mask_grow"].setValue(12)
        one = self.doc.project.layers[0]
        self.assertEqual([key.value for key in one.move_keys("mask_grow")], [0, 12])
        self.assertIn(("move", "mask_grow"), [channel.id for channel in channels(one)])

    def test_project_keeps_its_masks(self):
        name = self.w.masks.add(truth(3))
        self.doc.change_layers("x", lambda old: old.change(roto=Roto(Masks((0.0,), (name,), BY_HAND))),
                               layers=[self.doc.project.layers[0]])
        folder = tempfile.mkdtemp(dir=FOLDER)
        path = f"{folder}/cut.vfxproj"
        files = self.w.files
        self.assertTrue(files._write(path))
        self.assertTrue(any(folder_of(path).rglob(f"{name}.png")))
        shutil.rmtree(FOLDER / "LOCALAPPDATA" / "Roto", ignore_errors=True)
        self.w.masks._recent.clear()
        with mock.patch.object(QMessageBox, "warning") as warning:
            files.open(path)
            self.assertFalse(warning.called)
            np.testing.assert_array_equal(self.w.masks.load(name), truth(3))
            shutil.rmtree(folder_of(path))
            self.w.masks._recent.clear()
            files.open(path)
            self.assertIn("missing", warning.call_args[0][2])
        self.grab()  # still shows the picture


def tearDownModule():
    clean_up()
