"""Exports of projects with layers, checked frame by frame."""
import dataclasses
import os
import threading
import unittest

from tests.editor import (
    FOLDER, clean_up, counter, frames_of, loudness, number_in, picture_file, song, sound_of, until)

from app.cache.store import DiskCache
from app.engine.sound import Sounds
from app.export.formats import FORMATS, SOFTWARE, format_by_key
from app.effects.model import Key
from app.export.render import RenderJob, RenderRequest, plain_layer
from app.interpolation.plan import FlowOptions
from app.player.media import read_info
from app.project.clips import adapt_project, adjustment_layer, layer_from, text_layer
from app.project.model import Project

W, H = 640, 360


def build(*entries, base: Project | None = None) -> Project:
    """entries: (path, start, values), the first one in front."""
    project = base or Project()
    for path, start, values in reversed(entries):
        info = read_info(path)
        project = adapt_project(project, info)
        project, _ = project.add_layer(layer_from(info, project, start).change(**values))
    return project


class Layered(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sounds = Sounds(DiskCache())
        cls.a = counter("a.mp4", color=(60, 60, 60))
        cls.b = counter("b.mp4", color=(20, 90, 160), tone=1200)

    @classmethod
    def tearDownClass(cls):
        cls.sounds.close()

    def export(self, project: Project, kind: str = "mp4_h264", encoders=None, flow=None, quality: int = 0,
               expect: str = "finished") -> str:
        form = format_by_key(kind)
        output = str(FOLDER / f"out_{self.id().split('.')[-1]}{form.extension}")
        request = RenderRequest(project, self.sounds, output, form, quality, flow, 0.25)
        job = RenderJob(request, encoders or [SOFTWARE[form.codec]])
        results = []
        self.progress = []
        self.fell_back = []
        job.progress.connect(lambda done, left: self.progress.append(done))
        job.flow_fell_back.connect(lambda: self.fell_back.append(True))
        for name in ("finished", "failed", "cancelled"):
            getattr(job, name).connect(lambda *text, name=name: results.append((name, *text)))
        self.job = job
        job.start()
        until(lambda: results, "the export", 90)
        self.assertEqual(results[0][0], expect, results)
        self.assertFalse(os.path.exists(output.replace(form.extension, f".partial{form.extension}")))
        return output

    def test_two_videos_on_top_of_each_other(self):
        """One small in the corner, over the other, started and cut at other times."""
        project = build((self.b, 1.0, dict(first=2.0, last=4.0, scale_x=50.0, scale_y=50.0, x=160.0, y=90.0)),
                        (self.a, 0.0, {}))
        frames = frames_of(self.export(project), W, H)
        self.assertEqual(len(frames), 180)
        for number in (0, 29, 30, 31, 60, 88, 89, 90, 179):
            self.assertEqual(number_in(frames[number]), number, "the lower one")
            corner = frames[number][H // 2:, W // 2:]
            if 30 <= number < 90:
                self.assertEqual(number_in(corner), number + 30, "the upper one")
            else:
                self.assertLess(abs(corner[-20:, :].astype(int) - 60).max(), 8)
        self.assertEqual(self.progress, sorted(self.progress))
        self.assertAlmostEqual(self.progress[-1], 1, 2)

    def test_split_and_moved_halves(self):
        project = build((self.a, 0.0, {}))
        left, right = project.layers[0].split(2.0, 9)
        project = project.change(layers=(right.change(start=3.0), left), next_id=10)
        frames = frames_of(self.export(project), W, H)
        self.assertEqual(len(frames), 210)
        self.assertEqual([number_in(f) for f in frames[:60]], list(range(60)))
        self.assertLess(frames[60:90].max(), 6, "nothing in between")
        self.assertEqual([number_in(f) for f in frames[90:]], list(range(60, 180)))

    def test_sound_of_all_layers(self):
        project = build((song(), 2.0, dict(volume=50.0)), (self.b, 0.0, dict(audible=False)), (self.a, 0.0, dict(last=3.0)))
        sound = sound_of(self.export(project))
        self.assertAlmostEqual(len(sound) / 48000, 6, delta=0.06)
        low, high = loudness(sound, 440, 0.2, 1.8), loudness(sound, 440, 3.3, 5.8)
        self.assertGreater(low, 0.08)
        self.assertLess(high, 0.002)
        self.assertLess(loudness(sound, 880, 0.2, 1.8), 0.002)
        self.assertAlmostEqual(loudness(sound, 880, 2.2, 2.8) / low, 0.5, delta=0.08)
        self.assertGreater(loudness(sound, 880, 4, 5.8), 0.03)
        self.assertLess(loudness(sound, 1200, 0.2, 5.8), 0.002, "muted layers stay silent")

    def test_keyframes_and_an_adjustment_layer(self):
        """Things that move, a sound that fades out and a blend mode over a part of the time."""
        fade = (("x", (Key(0, 0.0), Key(1, 100.0, "hold"))), ("opacity", (Key(3, 100.0), Key(4, 0.0))),
                ("volume", (Key(0, 100.0), Key(2, 0.0))))
        project = build((self.a, 0.0, dict(moves=fade, last=5.0)))
        self.assertIsNone(plain_layer(project))
        project, _ = project.add_layer(adjustment_layer(project).change(start=2.0, last=0.5, blend="multiply"))
        output = self.export(project)
        frames, sound = frames_of(output, W, H).astype(int), sound_of(output)
        row = frames[:, H * 3 // 4, :, 0]  # below the boxes
        self.assertLess(row[0, 2:10].min(), 75)
        self.assertGreater(row[0, 2:10].min(), 45)
        self.assertLess(row[45, 2:95].max(), 8, "moved 100 to the right")
        self.assertGreater(row[45, 106:112].min(), 45)
        for number, level in ((58, 60), (62, 14), (73, 14), (76, 60), (105, 30), (125, 0)):
            self.assertAlmostEqual(row[number, 106:112].mean(), level, delta=6, msg=str(number))
        start = loudness(sound, 440, 0.0, 0.2)
        self.assertAlmostEqual(loudness(sound, 440, 0.9, 1.1) / start, 0.53, delta=0.08)
        self.assertLess(loudness(sound, 440, 2.1, 4.5), 0.002)

    def test_speed_and_pitch(self):
        project = build((self.b, 0.0, dict(last=1.0, opacity=0.0, audible=False)), (self.a, 0.0, dict(speed=0.5, last=2.0)))
        output = self.export(project)
        frames, sound = frames_of(output, W, H), sound_of(output)
        self.assertEqual([number_in(f) for f in frames], [n // 2 for n in range(120)])
        self.assertGreater(loudness(sound, 440, 0.5, 3.5), 0.08, "the same pitch")

    def test_pictures_text_and_crop(self):
        project = build((picture_file(), 1.0, dict(last=1.0, x=-100.0)), (self.a, 0.0, dict(last=3.0, crop_bottom=50.0)))
        words = text_layer(project, 0)
        words = words.change(text=dataclasses.replace(words.text, text="█████", color="#00ff00"), y=120.0, last=3.0)
        project, _ = project.add_layer(words)
        frames = frames_of(self.export(project), W, H).astype(int)
        spot = (H // 2, W // 2 - 100)
        self.assertLess(abs(frames[45][spot] - (224, 64, 96)).max(), 12)
        self.assertLess(frames[75][H // 2 + 5, 20].max(), 8, "cropped away")
        green = frames[10][H // 2 + 120, W // 2]
        self.assertGreater(green[1], 200)
        self.assertLess(max(green[0], green[2]), 60)

    def test_masks_and_liquify(self):
        from app.effects.library import make
        from app.effects.shapes import Mesh, box, new_mesh
        mesh = new_mesh(640, 360)
        mesh[..., 1] = -0.5  # the boxes at the top are seen in the middle
        project = build((self.a, 0.0, {}))
        layer = project.layers[0]
        effects = (make("mask", 1).with_value("path", box(0.5, 1.0)), make("liquify", 2).with_value("mesh", Mesh.of(mesh)))
        picture = frames_of(self.export(project.change(layers=(layer.change(effects=effects),))), 640, 360)[10]
        self.assertLess(picture[:, :150].max(), 12)
        self.assertGreater(picture[330, 320].min(), 40)
        self.assertGreater(abs(picture[220, 170:470].astype(int) - 60).max(), 30)

    def test_blend_modes(self):
        for blend, wanted in (("multiply", (5, 21, 38)), ("add", (80, 150, 220)), ("difference", (40, 30, 100)),
                              ("normal", (20, 90, 160))):
            project = build((self.b, 0.0, dict(last=0.2, blend=blend)), (self.a, 0.0, dict(last=0.2)))
            shown = frames_of(self.export(project), W, H)[3][300, 300].astype(int)
            self.assertLess(abs(shown - wanted).max(), 6, (blend, shown))

    def test_every_format(self):
        project = build((picture_file(), 0.0, dict(last=1.0)), (self.a, 0.0, dict(last=1.0)))
        for form in FORMATS:
            with self.subTest(form.label):
                output = self.export(project, form.key, quality=1)
                info = read_info(output)
                if form.codec == "gif":
                    self.assertEqual((info.width, info.height), (480, 270))
                    self.assertEqual(len(frames_of(output, 480, 270)), 15)
                    continue
                self.assertEqual((info.width, info.height, round(info.rate)), (W, H, 30))
                self.assertEqual(len(frames_of(output, W, H)), 30)
                self.assertTrue(info.audio)

    def test_optical_flow_in_one_layer(self):
        """60 fps from a 30 fps clip, with the other layer left as it is."""
        c = counter("c.mp4", frames=60, size=(320, 240), sound=False)
        project = build((c, 0.5, dict(last=1.0, flow=True, scale_x=50.0, scale_y=50.0)), (self.a, 0.0, dict(last=2.0)))
        project = project.change(rate=60.0)
        frames = frames_of(self.export(project, flow=FlowOptions(60)), W, H)
        self.assertEqual(len(frames), 120)
        self.assertEqual([number_in(f) for f in frames], [n // 2 for n in range(120)])
        small = frames[30:90, H // 2 - 60:H // 2 + 60, W // 2 - 80:W // 2 + 80]
        self.assertEqual([number_in(f) for f in small[::2]], list(range(30)))
        self.assertFalse(self.fell_back)

    def test_broken_ai_blends_instead(self):
        project = build((self.a, 0.0, dict(last=0.5, flow=True)), (self.b, 0.0, dict(last=0.5))).change(rate=60.0)
        output = self.export(project, flow=FlowOptions(60, model="missing"))
        self.assertTrue(self.fell_back)
        self.assertEqual(len(frames_of(output, W, H)), 30)

    def test_graphics_card_encoder(self):
        project = build((picture_file(), 0.0, dict(last=0.5)), (self.a, 0.0, dict(last=0.5)))
        frames = frames_of(self.export(project, encoders=["h264_amf", "libx264"]), W, H)
        self.assertEqual([number_in(f) for f in frames], list(range(15)))

    def test_cancel(self):
        project = build((picture_file(), 0.0, dict(last=6.0)), (self.a, 0.0, {}))
        threading.Timer(0.6, lambda: self.job.cancel()).start()
        output = self.export(project.change(width=2560, height=1440), expect="cancelled")
        self.assertFalse(os.path.exists(output))

    def test_missing_file_is_reported(self):
        project = build((picture_file(), 0.0, dict(last=0.5)), (self.a, 0.0, dict(last=0.5)))
        gone = project.layers[1].change(path=str(FOLDER / "gone.mp4"), has_sound=False)
        self.export(project.with_layer(gone), expect="failed")


def tearDownModule():
    clean_up()


if __name__ == "__main__":
    unittest.main()
