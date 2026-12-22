"""Cells, Mosaic, Edge Glow, what happens at cuts, presets and moving text."""
import dataclasses
import unittest

from tests.editor import FOLDER, clean_up, counter, frames_of, press, until, wait

import moderngl
import numpy as np
from PySide6.QtGui import QAction

from app.cache.store import DiskCache
from app.effects.draw import values_at
from app.effects.library import KINDS
from app.effects.presets import PRESETS, matching, presets_of
from app.effects.twitch import kick
from app.engine.compositor import Compositor, Item
from app.engine.decoder import Picture
from app.engine.sound import Sounds
from app.engine.stills import Stills, draw_text, text_size
from app.engine.text_motion import Moment, moment_of
from app.export.formats import format_by_key
from app.export.render import RenderJob, RenderRequest
from app.player.media import read_info
from app.project.clips import adapt_project, layer_from, text_layer
from app.project.files import ProjectError, load_project, save_project
from app.project.model import TEXT_MOVES, TEXT_ORDERS, TEXT_PIECES, Project, TextStyle
from app.project.motion import pose_of
from app.settings.store import Settings
from app.ui.main_window import MainWindow
from tests.test_effects import H, VIDEO, W, effect, scene

FRAME = 1 / 30


def tearDownModule():
    clean_up()


class Drawn(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.context = moderngl.create_context(standalone=True, require=330)
        cls.compositor = Compositor(cls.context)
        cls.picture = scene()

    @classmethod
    def tearDownClass(cls):
        cls.compositor.release()
        cls.context.release()

    def draw(self, *effects, seconds=0.5, layer=VIDEO, mask=None, below=None, size=(W, H), picture=None):
        project = Project(W, H)
        items = []
        if below is not None:
            data = np.full((H, W, 4), below, np.uint8)
            items.append(Item(VIDEO.change(id=8), Picture(0.0, "rgba", ((data.tobytes(), W * 4, H),), W, H),
                              pose_of(project, VIDEO, 0), 0.0))
        layer = layer.change(effects=effects)
        items.append(Item(layer, picture or self.picture, pose_of(project, layer, seconds), seconds, mask))
        self.compositor.compose(size, (W, H), items)
        data = bytearray(size[0] * size[1] * 4)
        self.compositor.read_into(data)
        return np.frombuffer(data, np.uint8).reshape(size[1], size[0], 4)[..., :3].astype(float)

    def test_presets_are_valid_and_visible(self):
        self.assertEqual(len({preset.name for preset in PRESETS}), len(PRESETS))
        self.assertFalse({preset.name for preset in PRESETS} & {kind.name for kind in KINDS.values()} - {"Contour Lines"})
        mask = np.zeros((H, W), np.uint8)
        mask[40:, 100:200] = 255
        both = np.full((H, W, 4), 255, np.uint8)  # what keys look for
        both[:, :150, :3] = 0
        both = Picture(0.0, "rgba", ((both.tobytes(), W * 4, H),), W, H)
        for preset in PRESETS:
            with self.subTest(preset=preset.name):
                picture = both if preset.name in ("Remove Black", "Remove White") else None
                below = 200 if picture or preset.kind == "shadow" else 20  # a shadow needs light
                plain = self.draw(mask=mask, below=below, seconds=0.0, picture=picture)
                made = preset.made(5)
                self.assertEqual([one.id for one in made], list(range(5, 5 + len(made))))
                for one in made:
                    for key, value in one.values:
                        param = KINDS[one.kind].param(key)
                        self.assertTrue(all(param.accepts(number) for number in (
                            [each.value for each in value] if isinstance(value, tuple) else [value])), (one.kind, key))
                seen = self.draw(*made, mask=mask, below=below, seconds=0.0, picture=picture)
                if made[0].kind != "tile" or made[0].at("tile_w", 0.0) < 100:  # the others show around the clip
                    self.assertGreater(abs(seen - plain).mean(), 0.5)
                if preset.kind and preset.group != "Looks":
                    self.assertEqual(matching(made[preset.place]), preset)
        self.assertGreaterEqual(min(len(presets_of(kind)) for kind in ("cells", "mosaic")), 10)

    def test_mosaic_tiles_have_one_color(self):
        seen = self.draw(effect("mosaic", size=20))
        for y, x in ((3, 2), (4, 11), (7, 6)):
            tile = seen[y * 20 + H // 2 % 20 + 2:][:16, x * 20 + 2:][:, :16]
            self.assertLess(tile.std((0, 1)).max(), 1.0)
        # ... which is about that of the picture there
        plain = self.draw()
        self.assertLess(abs(seen.mean((0, 1)) - plain.mean((0, 1))).max(), 4)

    def test_every_kind_of_tile_covers_everything(self):
        """No holes or seams: tiles of one color make one even picture."""
        data = np.full((H, W, 4), (90, 140, 200, 255), np.uint8)
        even = Picture(0.0, "rgba", ((data.tobytes(), W * 4, H),), W, H)
        for kind, styles in (("mosaic", KINDS["mosaic"].param("style").options),
                             ("cells", KINDS["cells"].param("style").options[:3])):
            for style, _ in styles:
                if style == "dots":
                    continue
                values = {"relief": 0, "vary": 0, "width": 0} if kind == "cells" else {}
                for size in ((W, H), (W // 2, H // 2)):
                    with self.subTest(kind=kind, style=style, size=size):
                        seen = self.draw(effect(kind, style=style, size=37, angle=23, **values), picture=even, size=size)
                        self.assertLess(abs(seen - (90, 140, 200)).max(), 2.5)

    def test_preview_and_export_agree(self):
        for kind, values in (("cells", {"size": 70, "width": 8, "rough": 0}), ("mosaic", {"size": 40, "gap": 6, "style": "hex"}),
                             ("lines", {"spacing": 30}), ("contours", {"width": 6, "count": 6, "size": 150, "smooth": 10}),
                             ("halo", {"radius": 30})):
            mask = np.zeros((H, W), np.uint8)
            mask[40:, 100:200] = 255
            with self.subTest(kind=kind):
                large = self.draw(effect(kind, **values), mask=mask if kind == "halo" else None, size=(W * 2, H * 2))
                small = self.draw(effect(kind, **values), mask=mask if kind == "halo" else None)
                shrunk = large.reshape(H, 2, W, 2, 3).mean((1, 3))
                self.assertLess(abs(shrunk - small).mean(), 4)

    def test_edge_glow(self):
        mask = np.zeros((H, W), np.uint8)
        mask[60:, 120:200] = 255  # goes on below the picture
        plain = self.draw(mask=mask, below=10)
        seen = self.draw(effect("halo", radius=30, line=0, angle=270), mask=mask, below=10)
        left, right = seen[110, 112], seen[110, 207]
        self.assertGreater(left.min(), 60, "white on the left")
        self.assertGreater(right[0] - right[1], 60, "red on the right")
        np.testing.assert_allclose(seen[80:170, 130:190], plain[80:170, 130:190], atol=1.5)
        self.assertLess(abs(seen[178, 20] - plain[178, 20]).max(), 2, "nothing far away")
        np.testing.assert_allclose(seen[176, 112], seen[130, 112], atol=12)  # no corner where the picture ends
        inside = self.draw(effect("halo", radius=30, line=0, where="in"), mask=mask, below=10)
        np.testing.assert_allclose(inside[110, 100], plain[110, 100], atol=1.5)
        self.assertGreater(abs(inside[110, 122] - plain[110, 122]).max(), 20)

    def test_whip_only_at_the_cuts(self):
        one, plain = VIDEO.change(start=2.0, last=1.0), self.draw()
        whip = effect("whip", distance=200, length=170, end_length=100)

        def away(seconds, **values):
            return abs(self.draw(whip.change(values=effect("whip", **{"distance": 200, **values}).values),
                                 layer=one, seconds=seconds) - plain).mean()
        self.assertGreater(away(2.0), 8)
        self.assertLess(away(2.5), 0.3)
        self.assertGreater(away(3.0 - FRAME), 8)
        self.assertLess(away(2.0, at_start=False), 0.3)
        self.assertLess(away(3.0 - FRAME, at_end=False), 0.3)
        self.assertGreater(self.draw(whip, layer=one, seconds=2.0).min(), 5, "no black borders")

    def test_flash(self):
        one = VIDEO.change(start=1.0, last=2.0)
        flash = effect("flash", length=33, fade=0, what="invert")
        np.testing.assert_allclose(self.draw(flash, layer=one, seconds=1.0), 255 - self.draw(), atol=1.5)
        np.testing.assert_allclose(self.draw(flash, layer=one, seconds=1.0 + FRAME), self.draw(), atol=1)
        beat = effect("flash", length=100, at_start=False, every=0.5)
        bright = [self.draw(beat, layer=one, seconds=1 + n * FRAME).mean() > 200 for n in range(1, 46)]
        self.assertEqual([n for n, on in enumerate(bright, 1) if on and not bright[n - 2]], [15, 30, 45])

    def test_split_keeps_the_old_borders_only(self):
        word = text_layer(Project(), 0.0)
        word = word.change(text=dataclasses.replace(word.text, appear="fade", vanish="up"))
        for layer in (VIDEO.change(effects=(effect("whip"), effect("flash", 2, at_end=True)), last=4.0), word):
            left, right = layer.split(2.0, 9)
            for part, begins, ends in ((left, True, False), (right, False, True)):
                for one in part.effects:
                    self.assertEqual((one.raw("at_start"), one.raw("at_end")), (begins, ends))
                if part.text:
                    self.assertEqual((bool(part.text.appear), bool(part.text.vanish)), (begins, ends))


class MovingText(unittest.TestCase):
    STYLE = TextStyle(text="WAVE To fi\nyes é", size=80.0, spacing=6.0, outline=2.0)

    @staticmethod
    def pixels(image) -> np.ndarray:
        data = np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.bytesPerLine() // 4, 4)
        return data[:, :image.width()].astype(int)

    def at(self, moment=None, detail=1.0, **values) -> np.ndarray:
        return self.pixels(draw_text(dataclasses.replace(self.STYLE, **values), detail, moment))

    def test_all_ways_begin_empty_and_end_complete(self):
        for how, _ in TEXT_MOVES[1:]:
            for piece, _ in TEXT_PIECES:
                for side in ("appear", "vanish"):
                    with self.subTest(how=how, piece=piece, side=side):
                        values = {side: how, "piece": piece}
                        times = [Moment(t, 99) if side == "appear" else Moment(99, t) for t in (-0.01, 0.55, 0.99999)]
                        first, half, last = (self.at(time, **values) for time in times)
                        whole = self.at(**values)
                        self.assertEqual(first.max(), 0)
                        if (how, side) != ("type", "vanish"):  # there the first piece goes right away
                            self.assertLess(abs(last - whole).max(), 25)  # parts of a pixel
                        self.assertTrue(0 < half[..., 3].sum() < whole[..., 3].sum() * 1.3)

    def test_order(self):
        half = {order: self.at(Moment(0.5, 99), appear="type", order=order, text="abcdefgh")[..., 3].sum(0)
                for order, _ in TEXT_ORDERS}
        middle = len(half["forward"]) // 2
        self.assertEqual(half["forward"][middle + 80:].sum(), 0)
        self.assertEqual(half["backward"][:middle - 80].sum(), 0)
        self.assertEqual(half["middle"][:60].sum() + half["middle"][-60:].sum(), 0)
        self.assertGreater(half["middle"][middle - 40:middle + 40].sum(), 0)

    def test_other_scripts_stay_whole(self):
        for text in ("مرحبا بك", "नमस्ते दुनिया", "👍🏽 ok", "", "   "):
            with self.subTest(text=text):
                end, whole = (self.at(time, appear="fade", text=text) for time in (Moment(0.99999, 99), None))
                self.assertLess(abs(end - whole).max(), 12)

    def test_only_while_it_moves(self):
        layer = text_layer(Project(), 2.0).change(last=4.0)
        layer = layer.change(text=dataclasses.replace(layer.text, appear="fade", vanish="blur", vanish_s=0.5))
        self.assertEqual([moment_of(layer, t) is not None for t in (2.0, 2.9, 3.1, 5.4, 5.6)], [True, True, False, False, True])
        self.assertIsNone(moment_of(layer, None))
        stills = Stills()
        still = stills.get(layer, 3.5)
        self.assertIs(stills.get(layer, 4.0), still)
        moving = stills.get(layer, 2.5)
        self.assertIs(stills.get(layer, 2.5), moving)
        self.assertEqual((moving.width, moving.height), (still.width, still.height))
        self.assertIs(stills.get(layer, 3.5), still)
        stills.keep_only([])
        self.assertEqual((stills._texts, stills._moving), ({}, {}))

    def test_room_for_movement(self):
        plain = text_size(self.STYLE)
        self.assertEqual(text_size(dataclasses.replace(self.STYLE, appear="fade")), plain)
        self.assertGreater(text_size(dataclasses.replace(self.STYLE, appear="up"))[1], plain[1] + 60)

    def test_files(self):
        word = text_layer(Project(), 0.0)
        word = word.change(id=1, text=dataclasses.replace(word.text, appear="spin", vanish="up", piece="word", order="random"))
        file = str(FOLDER / "text.vfxproj")
        save_project(Project(layers=(word,), next_id=2), file)
        self.assertEqual(load_project(file).layers[0], word)
        with open(file, encoding="utf-8") as stream:
            data = stream.read()
        for old, new in (('"spin"', '"nonsense"'), ('"random"', '"x"'), ('"overlap": 60.0', '"overlap": 900.0')):
            self.assertIn(old, data)
            with open(file, "w", encoding="utf-8") as stream:
                stream.write(data.replace(old, new))
            with self.assertRaises(ProjectError):
                load_project(file)


class Exported(unittest.TestCase):
    def test_text_and_whip_in_an_export(self):
        path = counter("cut.mp4", 60)
        info = read_info(path)
        project = adapt_project(Project(), info)
        clip = layer_from(info, project, 0.0).change(last=1.0, effects=(effect("flash", length=33, fade=0),))
        word = text_layer(project, 0.0)
        style = dataclasses.replace(word.text, text="HHHH", appear="type", size=90.0)
        word = word.change(text=style, width=text_size(style)[0], height=text_size(style)[1], last=1.0)
        project, _ = project.add_layer(clip)
        project, _ = project.add_layer(word)
        output = str(FOLDER / "moving.mp4")
        sounds, done = Sounds(DiskCache()), []
        job = RenderJob(RenderRequest(project, sounds, output, format_by_key("mp4_h264"), 0, None, 0.25), ["libx264"])
        job.finished.connect(lambda _: done.append(True))
        job.failed.connect(done.append)
        job.start()
        until(lambda: done, "the export", 40)
        sounds.close()
        self.assertEqual(done, [True])
        frames = frames_of(output, 640, 360).astype(float)
        self.assertEqual(len(frames), 30)
        self.assertGreater(frames[0][20:340, 4:].mean(), 235, "the flash")
        ink = [(frame[140:220, 150:490].min(-1) > 200).sum() for frame in frames[2:]]
        self.assertLess(ink[0], ink[12])
        self.assertLess(ink[12], ink[-1])


class Window(unittest.TestCase):
    def setUp(self):
        self.window = MainWindow(Settings())
        self.window.controls.mute_button.setChecked(True)
        self.window.show()
        self.doc, self.effects = self.window.document, self.window.effect_controls
        until(lambda: self.window.video.canvas.drawn > 0, "the window")
        info = read_info(counter("window.mp4", 90))
        project = adapt_project(Project(), info)
        for start in (0.0, 1.0):
            project, _ = project.add_layer(layer_from(info, project, start).change(first=start, last=start + 1.0))
        self.doc.edit("x", project, (1,))
        wait(60)

    def tearDown(self):
        self.window.files.forget_copy()
        self.doc.mark_saved()
        self.window.close()
        self.window.deleteLater()
        wait(20)

    def menu_action(self, text):
        found = [action for action in self.window.findChildren(QAction) if action.text() == text]
        self.assertTrue(found, text)
        return found[0]

    def test_presets(self):
        self.menu_action("Dark Teal").trigger()
        self.assertEqual([one.kind for one in self.doc.layer.effects], [kind for kind, _ in PRESETS[0].effects])
        press(self.window, "Ctrl+Z")
        self.assertEqual(self.doc.layer.effects, (), "one step")
        self.effects.add("mosaic")
        box = self.effects.cards[0].preset
        self.assertEqual(box.currentText(), "")
        self.assertEqual(box.count(), len(presets_of("mosaic")))
        index = box.findText("Low Poly")
        box.setCurrentIndex(index)
        box.activated.emit(index)
        self.assertEqual(self.doc.layer.effects[0].raw("style"), "triangles")
        self.assertEqual(box.currentText(), "Low Poly")
        self.effects.cards[0].rows["size"].box.setValue(33)
        self.assertEqual(box.currentIndex(), -1, "own settings now")
        press(self.window, "Ctrl+Z")
        self.assertEqual(box.currentText(), "Low Poly")
        self.effects.add("blur")
        self.assertIsNone(self.effects.cards[1].preset)
        self.assertEqual(self.window.video.canvas.problem, "")

    def test_after_effects_twitches(self):
        """Five presets that bring other effects along and begin at the playhead."""
        self.window.player.show_frame(0.2)
        self.effects.add("blur")
        self.effects.add("twitch")
        box = self.effects.cards[1].preset
        names = [box.itemText(i) for i in range(box.count())]
        self.assertEqual(names[:5], [f"AGONY Twitch {n}" for n in range(1, 6)])
        names = [*names[:5], "Slam", "Data Crash"]

        def choose(name):
            card = next(card for card, one in zip(self.effects.cards, self.doc.layer.effects) if one.kind == "twitch")
            index = card.preset.findText(name)
            card.preset.activated.emit(index)
            card = next(card for card, one in zip(self.effects.cards, self.doc.layer.effects) if one.kind == "twitch")
            self.assertEqual(card.preset.currentText(), name)
            return self.doc.layer.effects
        for name in (*names, names[0]):
            preset = next(one for one in PRESETS if one.name == name)
            effects = choose(name)
            self.assertEqual([one.kind for one in effects], ["blur", *(kind for kind, _ in preset.effects)], "the last one is gone")
            self.assertEqual(len({one.id for one in effects}), len(effects))
            twitch = next(one for one in effects if one.kind == "twitch")
            self.assertAlmostEqual(twitch.keys("amount")[0].time, self.doc.layer.source_at(self.window.player.position), 5)
            begin = self.window.player.position
            hit = [dict(values_at(self.doc.layer, begin + i / 60))["twitch"] for i in range(3)]
            since = begin - self.doc.layer.time_of(0.0)
            self.assertGreater(max(kick(v, (since + i / 60) * v["speed"] + v["evolution"] / 360, "slide") for i, v in enumerate(hit)), 0.5, name)
        # what was changed by hand stays
        self.doc.change_layers("x", lambda layer: layer.change(effects=tuple(
            one.with_value("speed", 3.0) if one.kind == "shake" else one for one in layer.effects)))
        self.assertIn(3.0, [one.raw("speed") for one in choose(names[4]) if one.kind == "shake"])
        self.assertEqual(self.window.video.canvas.problem, "")
        save_project(self.doc.project, str(FOLDER / "twitch.vfxproj"))
        again = load_project(str(FOLDER / "twitch.vfxproj")).layer(self.doc.layer.id).effects
        self.assertEqual(again, self.doc.layer.effects)

    def test_whip_at_the_cut(self):
        self.window.player.show_frame(0.8)
        self.menu_action("&Whip at the Nearest Cut").trigger()
        one, two = self.doc.project.layer(1), self.doc.project.layer(2)
        self.assertEqual([(e.raw("at_start"), e.raw("at_end")) for e in one.effects + two.effects], [(False, True), (True, False)])
        self.menu_action("&Whip at the Nearest Cut").trigger()
        self.assertEqual(len(self.doc.project.layer(1).effects), 1, "not twice")
        press(self.window, "Ctrl+Z")
        self.assertEqual(self.doc.project.layer(1).effects + self.doc.project.layer(2).effects, ())
        self.doc.change_layers("x", lambda layer: layer.change(start=5.0), layers=[self.doc.project.layer(2)])
        self.effects.whip_at_cut()
        self.assertIn("no cut", self.window.statusBar().currentMessage())

    def test_text_animation(self):
        self.window.player.show_frame(0.0)
        self.window.add_text()
        inspector, middle = self.window.inspector, (self.doc.layer.x, self.doc.layer.y)
        self.assertTrue(inspector.motion.isVisible())
        self.assertFalse(inspector.motion_boxes["piece"].isEnabled())
        box = inspector.motion_boxes["appear"]
        index = box.findData("up")
        box.setCurrentIndex(index)
        box.activated.emit(index)
        style = self.doc.layer.text
        self.assertEqual(style.appear, "up")
        self.assertEqual((self.doc.layer.width, self.doc.layer.height), text_size(style))
        self.assertEqual((self.doc.layer.x, self.doc.layer.y), middle)
        self.assertTrue(inspector.motion_boxes["piece"].isEnabled())
        self.assertFalse(inspector._style_boxes["vanish_s"].isEnabled())
        inspector._style_boxes["appear_s"].setValue(0.5)
        self.assertEqual(self.doc.layer.text.appear_s, 0.5)
        pictures = []
        for seconds in (0.1, 0.3, 0.9):
            self.window.player.show_frame(seconds)
            pictures.append(next(item.picture for item in self.window.player.items() if item.layer.kind == "text"))
        ink = [np.frombuffer(p.planes[0][0], np.uint8)[3::4].astype(int).sum() for p in pictures]
        self.assertTrue(0 < ink[0] < ink[1] < ink[2], ink)
        self.doc.select((1,))
        self.assertFalse(inspector.motion.isVisible())


if __name__ == "__main__":
    unittest.main()
