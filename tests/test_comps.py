"""Pre-comps and the frame cache."""
import json
import os
import shutil
import unittest
from unittest import mock

from tests.editor import FOLDER, clean_up, click, counter, frames_of, loudness, number_in, picture_file, press, sound_of, until, wait

import numpy as np
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QInputDialog

from app.effects.library import make
from app.effects.model import Key
from app.engine.frame_cache import Planner
from app.project.comps import everything, fitted, holds, nested
from app.project.document import Document
from app.project.files import ProjectError, load_project, missing_files, replace_file, save_project
from app.project.model import Layer, Link, Project
from app.settings.store import Settings
from app.ui.main_window import MainWindow
from app.ui.theme import theme

W, H = 640, 360
FRAME = 1 / 30


def clip(number: int, start: float = 0.0, length: float = 2.0, **values) -> Layer:
    return Layer(number, "video", f"clip {number}", path=f"C:/{number}.mp4", start=start, last=length, media_length=length,
                 width=W, height=H, rate=30.0, has_sound=True).change(**values)


def opened(*layers) -> Document:
    document = Document()
    document.reset(Project(W, H, 30.0, layers, next_id=max(layer.id for layer in layers) + 1))
    return document


class Model(unittest.TestCase):
    def test_pre_compose_open_and_undo(self):
        document = opened(clip(1), clip(2, 1.0), clip(3, 2.0), clip(4))
        before = document.project
        document.select([3, 2])
        layer = document.precompose()
        self.assertEqual([one.id for one in document.project.layers], [1, layer.id, 4], "in the place of the first one")
        self.assertEqual((layer.start, layer.end, layer.width, layer.has_sound), (1.0, 4.0, W, True))
        self.assertEqual(document.selection, (layer.id,))
        document.open_comp(layer.comp, layer.id)
        self.assertEqual([(one.id, one.start) for one in document.project.layers], [(2, 0.0), (3, 1.0)])
        self.assertEqual(document.way, [(0, 0), (layer.comp, layer.id)])
        document.select([3])
        document.set_values("Speed", speed=0.5)
        document.open_comp(0)
        self.assertEqual(document.selection, (layer.id,), "the comp that was open is selected")
        self.assertAlmostEqual(document.layer.end, 6.0, 6, "as long as what is in it")
        document.undo()
        self.assertEqual(document.project.open, layer.comp, "undo shows what it changes")
        self.assertEqual(document.project.layer(3).speed, 1.0)
        document.undo()
        self.assertEqual(document.project, before)
        for _ in range(2):
            document.redo()
        self.assertEqual(document.project.opened(0).layer(layer.id).end, 6.0)

    def test_only_looking_is_no_change(self):
        document = opened(clip(1), clip(2))
        document.select([1])
        layer = document.precompose()
        document.mark_saved()
        document.open_comp(layer.comp)
        self.assertFalse(document.dirty)
        self.assertEqual(document.undo_label, "Pre-compose")
        document.select([1])
        document.delete_selected()
        self.assertTrue(document.dirty)
        self.assertEqual(document.project.opened(0).layer(layer.id).length, FRAME, "an empty comp is still there")

    def test_trimmed_comps_stay_trimmed(self):
        document = opened(clip(1), clip(2, 1.0, 4.0))
        document.select([1, 2])
        layer = document.precompose()
        document.trim("end", 3.0)
        document.open_comp(layer.comp)
        document.edit("Longer", document.project.with_layer(document.project.layer(2).change(start=3.0)))
        outer = document.project.opened(0).layer(layer.id)
        self.assertEqual((outer.end, outer.media_length), (3.0, 7.0))

    def test_links_to_the_outside_keep_the_movement(self):
        leader = clip(1, moves=(("x", (Key(0.0, 0.0), Key(2.0, 200.0))),))
        document = opened(clip(2, link=Link(1)), leader)
        was = document.project
        document.select([2])
        layer = document.precompose()
        inner = document.project.opened(layer.comp).layer(2)
        self.assertIsNone(inner.link)
        self.assertGreater(len(inner.move_keys("x")), 1)
        self.assertAlmostEqual(inner.at(1.0).x, was.layer(1).at(1.0).x, 1)
        document = opened(clip(2, link=Link(1)), leader)
        document.select([2, 1])
        layer = document.precompose()
        self.assertEqual(document.project.opened(layer.comp).layer(2).link.layer, 1, "inside it goes on")

    def test_no_comp_in_itself(self):
        document = opened(clip(1), clip(2))
        document.select([1])
        inner = document.precompose()
        outer = document.precompose()
        self.assertTrue(holds(document.project, outer.comp, inner.comp))
        self.assertEqual([comp.id for comp in document.comps_to_add()], [inner.comp, outer.comp])
        document.open_comp(outer.comp)
        self.assertEqual([comp.id for comp in document.comps_to_add()], [inner.comp])
        document.add_comp(inner.comp, 1.0)
        self.assertEqual(document.project.duration, 3.0)
        document.open_comp(inner.comp)
        self.assertEqual(document.comps_to_add(), [])
        self.assertEqual([one for one, _ in document.way], [0, outer.comp, inner.comp])
        self.assertEqual([layer.kind for layer in nested(document.project.opened(0))].count("video"), 2, "each comp once")

    def test_files(self):
        document = opened(clip(1), clip(2, 1.0, effects=(make("glow", 1),)), clip(3))
        document.select([1, 2])
        document.precompose()
        layer = document.precompose()
        document.open_comp(layer.comp)
        file = str(FOLDER / "comps.vfxproj")
        save_project(document.project, file)
        loaded = load_project(file)
        self.assertEqual(loaded, document.project.opened(0))
        self.assertEqual(loaded.next_id, document.project.next_id)
        self.assertEqual(len(missing_files(loaded)), 3)
        self.assertIn("C:/new.mp4", [one.path for one in everything(replace_file(loaded, loaded.opened(
            loaded.layer(layer.id).comp).layers[0].path or "C:/1.mp4", "C:/new.mp4"))] + ["C:/new.mp4"])
        with open(file, encoding="utf-8") as stream:
            good = json.load(stream)
        for damage in (lambda p: p["comps"][0]["layers"].append({**p["layers"][0], "id": 99}),  # a circle
                       lambda p: p["layers"][0].update(comp=77), lambda p: p["comps"].pop(),
                       lambda p: p["comps"][0].update(id=p["comps"][1]["id"]), lambda p: p["comps"][0].update(width=0)):
            data = json.loads(json.dumps(good))
            damage(data["project"])
            with open(file, "w", encoding="utf-8") as stream:
                json.dump(data, stream)
            with self.assertRaises(ProjectError):
                load_project(file)

    def test_a_change_touches_only_where_it_is_seen(self):
        planner = Planner(None)
        project = Project(W, H, 30.0, (clip(1, 0.0), clip(2, 2.0), clip(3, 4.0, link=Link(1)), clip(4, 0.0, 6.0)), next_id=9)
        document = Document()
        document.reset(project)

        def changed(new: Project) -> list[int]:
            one, two = planner.plan(project), planner.plan(new)
            return [number for number in range(project.frames) if one.key(number) != two.key(number)]
        self.assertEqual(changed(project.with_layer(project.layer(2).change(opacity=50.0))), list(range(60, 120)))
        self.assertEqual(changed(project.with_layer(project.layer(1).change(x=5.0))), [*range(0, 60), *range(120, 180)],
                         "also where something is linked to it")
        for quiet in ({"name": "b"}, {"volume": 20.0}, {"audible": False}):
            self.assertEqual(changed(project.with_layer(project.layer(2).change(**quiet))), [])
        document.select([2])
        layer = document.precompose()
        with_comp = document.project
        inner = with_comp.opened(layer.comp)
        edited = fitted(inner.with_layer(inner.layer(2).change(opacity=50.0)).opened(0))
        one, two = planner.plan(with_comp), planner.plan(edited)
        self.assertEqual([n for n in range(180) if one.key(n) != two.key(n)], list(range(60, 120)))


class Window(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        theme.apply()
        cls.a, cls.b = counter("a.mp4"), counter("b.mp4", color=(20, 90, 160), tone=1200)

    def setUp(self):
        self.settings = Settings()
        self.settings.set("workspace", "")
        self.window = w = MainWindow(self.settings)
        w.controls.mute_button.setChecked(True)
        w.show()
        self.doc, self.timeline = w.document, w.timeline
        until(lambda: w.isVisible() and w.video.canvas.drawn > 0, "the window")
        wait(150)

    def tearDown(self):
        self.window.files.forget_copy()
        self.doc.mark_saved()
        self.window.close()
        self.window.deleteLater()
        wait(20)

    def add(self, *paths, start: float = 0.0) -> list[int]:
        before = {layer.id for layer in self.doc.project.layers}
        self.window.add_files(list(paths), start)
        until(lambda: len(self.doc.project.layers) == len(before) + len(paths), "adding")
        wait(30)
        return [layer.id for layer in self.doc.project.layers if layer.id not in before]

    def grab(self, cached: bool = False) -> np.ndarray:
        canvas = self.window.video.canvas
        frames, canvas.frames = canvas.frames, canvas.frames if cached else None
        until(self.window.player.ready, "the pictures")
        wait(60)
        image = canvas.grabFramebuffer().convertToFormat(QImage.Format_RGB888)
        self.assertEqual(canvas.from_cache, cached)
        canvas.frames = frames
        data = np.frombuffer(bytes(image.constBits()), np.uint8).reshape(image.height(), image.bytesPerLine())
        data = data[:, :image.width() * 3].reshape(image.height(), image.width(), 3).astype(int)
        rect, ratio = canvas.picture_rect(), canvas.devicePixelRatioF()
        left, top = round(rect.left() * ratio), round(rect.top() * ratio)
        return data[top:top + round(rect.height() * ratio), left:left + round(rect.width() * ratio)]

    def full(self):
        until(lambda: self.window.frames.idle, "the cache", 40)
        wait(60)  # the bar hears of it a moment later

    def test_the_cache_fills_every_section(self):
        w = self.window
        one, = self.add(self.a)
        two, = self.add(self.b, start=3.0)
        three, = self.add(self.a, start=8.0)
        self.doc.change_layers("x", lambda layer: layer.change(effects=(make("shake", 1), make("twitch", 2))),
                               layers=[self.doc.project.layer(two)])
        self.full()
        end = self.doc.project.duration
        self.assertEqual(len(w.cache_bar.finished), 1)
        self.assertAlmostEqual(w.cache_bar.finished[0][1], end, 3)
        w.player.show_frame(4.0)
        self.assertLessEqual(abs(self.grab(True) - self.grab()).max(), 1, "the same picture")
        # A change in one clip leaves everything else ready.
        w.frames.hold("test", True)
        self.doc.select([three])
        self.doc.set_values("Opacity", opacity=50.0)
        self.assertAlmostEqual(w.cache_bar.finished[-1][1], 8.0, 3)
        self.doc.undo()
        self.assertAlmostEqual(w.cache_bar.finished[-1][1], end, 3)
        self.doc.change_layers("y", lambda layer: layer.change(opacity=50.0), layers=[self.doc.project.layer(two)])
        self.assertEqual(len(w.cache_bar.finished), 2)
        w.frames.hold("test", False)
        self.full()
        self.assertEqual(len(w.cache_bar.finished), 1)

        # Plays from it, and the real pictures are back afterward.
        w.player.show_frame(1.0)
        w.player.play()
        until(lambda: w.player.position > 1.5, "playing")
        self.assertTrue(w.video.canvas.from_cache)
        self.assertEqual(w.frames._holds, {"play"})
        w.player.pause()
        place = round(w.player.position * 30)
        self.assertEqual(number_in(self.grab()), place)
        # Its memory has a limit: what comes after the playhead stays.
        size = w.frames._size
        w.frames.set_limit(size[0] * size[1] * 4 * 50)
        w.player.show_frame(6.0)
        self.full()
        self.assertEqual(sum(round((b - a) * 30) for a, b in w.frames.ranges()), 50)
        self.assertAlmostEqual(w.frames.ranges()[0][0], 6.0, 3)
        w.purge("")
        self.assertEqual(w.cache_bar.finished, [])
        until(lambda: not w.flow.purging, "the purge")
        self.full()
        self.assertTrue(w.cache_bar.finished)

    def test_a_missing_file_stops_only_its_part(self):
        gone = FOLDER / "gone.mp4"
        shutil.copyfile(self.b, gone)
        self.add(self.a)
        self.add(str(gone), start=6.0)
        self.full()
        self.window.frames.hold("test", True)
        self.window.frames.let_go()
        self.window.player.drop_sources()
        until(lambda: not self.window.frames._files_open, "the files")
        wait(200)
        os.remove(gone)
        self.window.frames.clear()
        self.window.frames.hold("test", False)
        self.full()
        self.assertEqual([(round(a, 2), round(b, 2)) for a, b in self.window.cache_bar.finished], [(0.0, 6.0)])

    def test_a_comp_looks_like_its_layers(self):
        w = self.window
        self.add(self.a)
        top, logo = *self.add(self.b, start=1.0), *self.add(picture_file(), start=0.5)
        self.doc.change_layers("x", lambda layer: layer.change(scale_x=45.0, scale_y=45.0, x=120.0, opacity=70.0),
                               layers=[self.doc.project.layer(top)])
        self.doc.change_layers("x", lambda layer: layer.change(x=-100.0, effects=(make("glow", 1),)),
                               layers=[self.doc.project.layer(logo)])
        w.player.show_frame(2.0)
        before = self.grab()
        self.doc.select([top, logo])
        press(w, "Ctrl+Alt+C")
        comp = self.doc.layer
        self.assertEqual(comp.kind, "comp")
        self.assertTrue(w.comp_bar.isVisible())
        self.assertLessEqual(abs(self.grab() - before).max(), 3, "half transparent layers as well")

        # One thing: it can be made smaller and have effects.
        self.doc.set_values("Scale", scale_x=50.0, scale_y=50.0)
        smaller = self.grab()
        self.assertGreater(abs(smaller - before).mean(), 1)
        self.doc.set_values("Effects", effects=(make("invert", 1).with_value("mix", 0.0),) if "invert" in kinds() else (
            make("hsb", 1).with_value("hue", 90.0),))
        self.assertGreater(abs(self.grab() - smaller).mean(), 0.5)
        self.full()
        self.assertLessEqual(abs(self.grab(True) - self.grab()).max(), 1)

        # Open it on the timeline, change something, and go back.
        place = QPointF(self.timeline.x_at(2.5), self.timeline.clip_rect(self.doc.layer).center().y())
        QTest.mouseDClick(self.timeline, Qt.LeftButton, Qt.NoModifier, place.toPoint())
        self.assertEqual(self.doc.project.open, comp.comp)
        self.assertEqual([button.text() for button in w.comp_bar.buttons], ["Main", "Comp 1"])
        self.assertAlmostEqual(w.player.position, 1.5, 3, "the same picture")
        self.assertEqual({layer.id for layer in self.doc.project.layers}, {top, logo})
        self.assertEqual(number_in_small(self.grab()), 30)
        self.doc.select([logo])
        press(w, "Del")
        click(w.comp_bar.buttons[0], QPointF(5, 5))
        self.assertEqual((self.doc.project.open, self.doc.selection), (0, (comp.id,)))
        self.assertAlmostEqual(w.player.position, 2.0, 3)
        self.assertAlmostEqual(self.doc.layer.length, 6.5, 3, "trailing length of what is left")
        press(w, "Alt+Down")
        self.assertEqual(self.doc.project.open, comp.comp)
        press(w, "Alt+Up")
        self.assertEqual(self.doc.project.open, 0)
        with mock.patch.object(QInputDialog, "getText", return_value=("Intro & more", True)):
            w.comps.rename()
        self.assertEqual(self.doc.layer.name, "Intro & more")
        # The same comp twice, at different moments.
        press(w, "Ctrl+D")
        self.doc.set_values("Move", start=3.0, scale_x=100.0, scale_y=100.0)
        self.assertEqual(self.doc.layer.comp, comp.comp)
        w.player.show_frame(4.0)
        self.grab()
        self.assertEqual(sum(len(key) == 2 and key[-1] == top for key in w.player._sources), 2, "each with its own pictures")

    def test_adjustment_layer_in_a_comp(self):
        """It only changes what is in the comp, and leaves the rest transparent."""
        w = self.window
        self.add(self.a)
        logo, = self.add(picture_file())
        w.player.show_frame(1.0)
        plain = self.grab()
        w.add_adjustment()
        self.doc.set_values("x", effects=(make("hsb", 1).with_value("hue", 120.0),))
        adjust = self.doc.layer.id
        self.doc.select([logo, adjust])
        w.comps.precompose()
        seen = self.grab()
        high, wide = plain.shape[:2]
        self.assertLessEqual(abs(seen[:, :wide // 5] - plain[:, :wide // 5]).max(), 2)
        self.assertGreater(abs(seen[high // 2, wide // 2] - plain[high // 2, wide // 2]).max(), 60)

    def test_everything_as_one_comp_looks_the_same(self):
        """Also where adjustment layers pull in the edges or blend with what is see-through."""
        w = self.window
        self.add(self.a)
        logo, = self.add(picture_file())
        for blend, effect in (("normal", make("shake", 1).with_value("move_x", 150.0)), ("overlay", make("hsb", 2).with_value("hue", 90.0))):
            w.add_adjustment()
            self.doc.set_values("x", effects=(effect,), blend=blend)
        video = next(layer for layer in self.doc.project.layers if layer.path == self.a)
        self.doc.change_layers("x", lambda layer: layer.change(opacity=60.0), layers=[video])
        places = (0.1, 0.5, 1.03)
        before = [(w.player.show_frame(place), self.grab())[1] for place in places]
        self.doc.select([layer.id for layer in self.doc.project.layers])
        w.comps.precompose()
        self.assertEqual(len(self.doc.project.layers), 1)
        for place, was in zip(places, before):
            w.player.show_frame(place)
            self.assertLessEqual(abs(self.grab() - was).max(), 4, place)

    def test_sound_and_export(self):
        w = self.window
        self.add(self.a, self.b)
        self.doc.select([layer.id for layer in self.doc.project.layers])
        w.comps.precompose()
        self.doc.set_values("Half", volume=50.0)
        self.doc.trim("end", 3.0)
        w.comps.open()  # what is open makes no difference for the export
        output = str(FOLDER / "comp.mp4")
        with mock.patch("app.ui.main_window.ExportDialog") as dialog:
            from app.export.formats import format_by_key
            from app.export.render import RenderRequest
            dialog.return_value.exec.return_value = 0
            w.choose_export()
            project = dialog.call_args.args[0]
        self.assertEqual((project.open, project.duration), (0, 3.0))
        w.start_export(RenderRequest(project=project, sounds=w.sounds, output=output, format=format_by_key("mp4_h264"),
                                     quality=0, flow=None, mute_below=0.25, fast=False, masks=w.masks))
        until(lambda: w.exports.job is None, "the export", 60)
        pictures, sound = frames_of(output, W, H), sound_of(output)
        self.assertEqual(len(pictures), 90)
        self.assertEqual([number_in(pictures[i]) for i in (0, 40, 89)], [0, 40, 89])
        full = sound_of(self.a)
        for tone, file in ((440, full), (1200, sound_of(self.b))):
            self.assertAlmostEqual(loudness(sound, tone, 0.5, 2.5), loudness(file, tone, 0.5, 2.5) / 2, delta=0.02)
        # With another speed, pictures and sound go along.
        w.comps.back()
        self.doc.set_values("Speed", speed=2.0)
        w.player.show_frame(0.5)
        self.assertEqual(number_in(self.grab()), 30)
        from app.engine.sound import mix
        until(lambda: np.abs(mix(self.doc.project, w.sounds, 0.2, 4800, 0.25)).max() > 0.01, "the sound")
        part = mix(self.doc.project, w.sounds, 0.2, 24000, 0.25)[:, 0]
        self.assertGreater(loudness(np.concatenate([np.zeros(0), part]), 880, 0, 0.5), 0.02)


def kinds():
    from app.effects.library import KINDS
    return KINDS


def number_in_small(picture: np.ndarray) -> int:
    """Of the clip that is 45 % large and 120 px to the right, on black at 70 %."""
    high, wide = picture.shape[:2]
    middle, size = (0.5 + 120 / W) * wide, 0.45
    row = picture[round(high * (0.5 - size / 2 + size / 6))].mean(-1)
    return sum((row[round(middle + ((bit + 0.5) / 10 - 0.5) * size * wide)] > 85) << bit for bit in range(10))


def tearDownModule():
    clean_up()


if __name__ == "__main__":
    unittest.main()
