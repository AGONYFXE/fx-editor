"""Fewer frames per second in an export than in the project, for phones."""
import unittest
from unittest import mock

from tests.editor import FOLDER, clean_up, counter, frames_of, number_in, sound_of, until

from app.cache.store import DiskCache
from app.engine.motion_blur import Shutter
from app.engine.sound import Sounds
from app.export.render import Frames, RenderJob, RenderRequest
from app.export.command import ExportRequest
from app.interpolation.plan import FlowOptions
from app.player.media import read_info
from app.project.clips import adapt_project, layer_from
from app.project.model import Project
from app.settings.store import Settings
from app.ui.export_dialog import ExportDialog

W, H = 640, 360


class Encoders:
    driver_needed = ""
    """Instead of asking the graphics card."""
    checked = True
    ready = mock.Mock()

    def choices(self, codec):
        return ["libx264"]


class Rate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sounds = Sounds(DiskCache())
        cls.path = counter("fast.mp4", 240, 120)

    @classmethod
    def tearDownClass(cls):
        cls.sounds.close()

    def project(self, rate: float = 120.0, **values) -> Project:
        info = read_info(self.path)
        project = adapt_project(Project(), info)
        return project.add_layer(layer_from(info, project, 0.0).change(**values))[0].change(rate=rate)

    def dialog(self, project: Project, settings: Settings) -> ExportDialog:
        dialog = ExportDialog(project, self.sounds, Encoders(), settings, FlowOptions(60), "x", str(FOLDER))
        self.addCleanup(dialog.deleteLater)
        until(lambda: dialog.save_button.isEnabled(), "the dialog")
        return dialog

    def run_job(self, request) -> str:
        results, job = [], RenderJob(request, ["libx264"])
        for name in ("finished", "failed", "cancelled"):
            getattr(job, name).connect(lambda *text, name=name: results.append((name, *text)))
        job.start()
        until(lambda: results, "the export", 60)
        self.assertEqual(results[0][0], "finished", results)
        return request.output

    def test_dialog(self):
        settings = Settings()
        dialog = self.dialog(self.project(opacity=90.0), settings)
        self.assertEqual([dialog.rate_box.itemData(i) for i in range(dialog.rate_box.count())], [0, 60, 30])
        self.assertEqual(dialog.rate_box.currentData(), 60)
        dialog.accept_output(str(FOLDER / "one.mp4"))
        self.assertEqual((dialog.request.most, dialog.request.rate), (60, 60))
        dialog = self.dialog(self.project(opacity=90.0), settings)
        dialog.rate_box.setCurrentIndex(0)
        self.assertIn("slow motion", dialog.mode_label.text())
        dialog.accept_output(str(FOLDER / "one.mp4"))
        self.assertEqual(dialog.request.rate, 120)
        self.assertEqual(self.dialog(self.project(opacity=90.0), settings).rate_box.currentData(), 0, "remembered")
        dialog = self.dialog(self.project(30.0, opacity=90.0), Settings())
        self.assertEqual((dialog.rate_box.count(), dialog.rate_box.currentData()), (1, 0))

    def test_one_untouched_video(self):
        dialog = self.dialog(self.project(), Settings())
        dialog._choose_method(True)
        self.assertFalse(dialog.rate_box.isEnabled())
        self.assertIn("slow motion", dialog.mode_label.text())
        dialog.accept_output(str(FOLDER / "two.mp4"))
        self.assertIsInstance(dialog.request, ExportRequest)
        self.assertTrue(dialog.request.fast, "a copy stays a copy")
        dialog._choose_method(False)
        dialog.accept_output(str(FOLDER / "two.mp4"))
        self.assertEqual(dialog.request.rate, 60)
        self.check(self.run_job(dialog.request))

    def check(self, output: str):
        frames = frames_of(output, W, H)
        self.assertEqual(len(frames), 120)
        for number in (0, 1, 2, 59, 118, 119):
            self.assertEqual(number_in(frames[number]), number * 2)
        self.assertAlmostEqual(len(sound_of(output)) / 48000, 2.0, delta=0.05)

    def test_same_speed_length_and_longer_blur(self):
        from app.export.formats import format_by_key
        seen = []

        def frames(*args, **values):
            seen.append(values["shutter"])
            return Frames(*args, **values)
        for most, angle in ((60, 720), (0, 360)):
            request = RenderRequest(self.project(opacity=99.0), self.sounds, str(FOLDER / f"three{most}.mp4"), format_by_key("mp4_h264"),
                                    0, None, 0.25, most=most)
            with mock.patch("app.export.render.Frames", frames):
                output = self.run_job(request)
            self.assertEqual(seen[-1], Shutter(True, angle, -angle / 2), "as long as a frame lasts")
            if most:
                self.check(output)
            else:
                self.assertEqual(len(frames_of(output, W, H)), 240)


def tearDownModule():
    clean_up()


if __name__ == "__main__":
    unittest.main()
