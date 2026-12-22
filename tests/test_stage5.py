"""Stage 5 checks: optical flow rules, exports, then the window. Needs a Vulkan graphics card.

Run:  .venv\\Scripts\\python.exe -m unittest tests.test_stage5
"""
import json
import locale
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

TEMP = tempfile.TemporaryDirectory(prefix="vp_test_", ignore_cleanup_errors=True)
DATA = Path(TEMP.name)
os.environ["VIDEOPLAYER_DATA"] = str(DATA / "data")

from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from app.cache.store import DiskCache, source_key
from app.common.dependencies import find_ffmpeg_tool
from app.export.command import ExportRequest
from app.export.formats import FORMATS, format_by_key
from app.export.job import ExportJob
from app.export.source import read_source
from app.interpolation.gpus import Gpus, parse_list
from app.interpolation.plan import FlowOptions, frame_count
from app.interpolation.worker import SourceFrame, choose

FFMPEG = str(find_ffmpeg_tool("ffmpeg"))
FFPROBE = str(find_ffmpeg_tool("ffprobe"))
FRAME = 1 / 30


def make(name, *args):
    path = DATA / name
    subprocess.run([FFMPEG, "-loglevel", "error", "-y", *args, str(path)], check=True, timeout=60)
    return str(path)


def frames(path, columns=64, rows=36):
    """Small grey copies of every frame."""
    raw = subprocess.run([FFMPEG, "-loglevel", "error", "-i", path, "-map", "0:v:0", "-fps_mode", "passthrough",
                          "-vf", f"scale={columns}:{rows}:flags=area,format=gray", "-f", "rawvideo", "-"],
                         capture_output=True, check=True, timeout=60).stdout
    size = columns * rows
    return [raw[i:i + size] for i in range(0, len(raw), size)]


def brightness(path):
    return [sum(frame) / len(frame) for frame in frames(path)]


def bar_position(frame, columns=64, rows=36):
    """Centre of the bright bar, in the middle row."""
    row = [max(0, value - 60) for value in frame[rows // 2 * columns:(rows // 2 + 1) * columns]]
    return sum(i * value for i, value in enumerate(row)) / sum(row)


def probe(path):
    return json.loads(subprocess.run(
        [FFPROBE, "-v", "error", "-count_packets", "-show_streams", "-of", "json", path],
        capture_output=True, check=True, timeout=30).stdout)["streams"]


def wait(condition, what, seconds=40):
    end = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > end:
            raise AssertionError(f"Timed out: {what}")
        QTest.qWait(10)


def leftovers():
    return [str(path) for path in DATA.rglob("*.partial*")]


class Rules(unittest.TestCase):
    def test_which_frame_is_shown(self):
        a, b = SourceFrame(0, 1.0, False), SourceFrame(1, 1.04, False)
        self.assertEqual(choose(a, b, 1.0), (a, None))
        self.assertEqual(choose(a, b, 1.0399), (b, None))
        self.assertAlmostEqual(choose(a, b, 1.01)[1], 0.25)
        self.assertEqual(choose(None, a, 0.5), (a, None))
        self.assertEqual(choose(b, None, 9), (b, None))
        cut = SourceFrame(2, 1.04, True)
        self.assertEqual(choose(a, cut, 1.03), (a, None), "never blend across a cut")
        self.assertEqual(choose(a, SourceFrame(3, 3.0, False), 2.0), (a, None), "long still moment")

    def test_frame_count(self):
        self.assertEqual(frame_count(0, 2, 120), 240)
        self.assertEqual(frame_count(1.0, 1.1, 60), 6)
        self.assertEqual(frame_count(0, 0.001, 30), 1)

    def test_graphics_card_list(self):
        listing = ("[0 AMD Radeon RX 9070 XT]  queueC=1[8]\n[0 AMD Radeon RX 9070 XT]  bugsbn1=0\n"
                   "[1 AMD Radeon(TM) Graphics]  queueC=1[4]\n")
        names = parse_list(listing)
        self.assertEqual(names, {0: "AMD Radeon RX 9070 XT", 1: "AMD Radeon(TM) Graphics"})
        gpus = Gpus()
        gpus.names = {0: names[1], 1: names[0]}
        self.assertEqual(gpus.choose(""), 1, "prefers the separate card")
        self.assertEqual(gpus.choose(names[1]), 0)
        self.assertEqual(gpus.choose("card that was removed"), 1)

    def test_cache_forgets_the_oldest_and_notices_changes(self):
        cache = DiskCache(DATA / "small cache", max_bytes=2500)
        paths = []
        for number in range(3):
            path = cache.path_for("a.mp4", ["file", number], ".mp4")
            cache.partial(path).write_bytes(b"x" * 1000)
            if number == 2:
                os.utime(paths[0], (1, 1))
                os.utime(paths[1], (2, 2))
            cache.keep(cache.partial(path), path)
            paths.append(path)
        self.assertEqual([path.exists() for path in paths], [False, True, True])
        file = DATA / "changing.bin"
        file.write_bytes(b"1")
        before = source_key(str(file))
        file.write_bytes(b"22")
        self.assertNotEqual(before, source_key(str(file)))


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        locale.setlocale(locale.LC_NUMERIC, "C")
        if not hasattr(Base, "clip"):
            # A bright bar moving 8 pixels a frame, with sound.
            Base.clip = make(
                "moving é 日本.mp4", "-f", "lavfi", "-i", "color=0x303030:s=640x360:r=30:d=4",
                "-f", "lavfi", "-i", "color=white:s=60x360:r=30:d=4", "-f", "lavfi", "-i", "sine=d=4:r=48000",
                "-filter_complex", "[0][1]overlay=x='mod(n*8,560)':y=0,noise=c0s=6:c0f=p,format=yuv420p[v]",
                "-map", "[v]", "-map", "2:a", "-c:v", "libx264", "-crf", "12", "-c:a", "aac")
            # Dark for one second, then bright.
            Base.cut = make(
                "cut.mp4", "-f", "lavfi", "-i", "color=0x202020:s=640x360:r=30:d=1",
                "-f", "lavfi", "-i", "color=0xd0d0d0:s=640x360:r=30:d=1",
                "-filter_complex", "concat=n=2,format=yuv420p", "-c:v", "libx264", "-crf", "12")


class Exports(Base):
    def run_job(self, key, output, source=None, start=0.0, end=4.0, duration=4.0, encoder="libx264", before=None,
                **flow):
        kind = format_by_key(key)
        info = read_source(source or self.clip)
        request = ExportRequest(info, str(DATA / output), kind, 1, False, start, end, duration, FRAME,
                                flow=FlowOptions(**{"rate": 60, **flow}))
        job = ExportJob(request, [encoder])
        result = {"progress": [], "fell_back": False}
        job.progress.connect(lambda done, left: result["progress"].append(done))
        job.flow_fell_back.connect(lambda: result.update(fell_back=True))
        job.finished.connect(lambda path: result.update(done=path))
        job.failed.connect(lambda text: result.update(error=text))
        job.cancelled.connect(lambda: result.update(cancelled=True))
        job.start()
        if before:
            before(job, result)
        wait(lambda: result.keys() & {"done", "error", "cancelled"}, "export ends", 60)
        return result

    def test_new_frames_show_motion_in_between(self):
        result = self.run_job("mp4_h264", "between.mp4", start=0.5, end=1.5)
        self.assertIn("done", result)
        self.assertFalse(result["fell_back"])
        video, audio = probe(result["done"])
        self.assertEqual(int(video["nb_read_packets"]), 60)
        self.assertEqual(video["avg_frame_rate"], "60/1")
        self.assertAlmostEqual(float(audio["duration"]), 1.0, delta=0.05)
        original = [bar_position(frame) for frame in frames(self.clip)]
        made = [bar_position(frame) for frame in frames(result["done"])]
        for number, position in enumerate(made[:-1]):
            first = 15 + number // 2
            expected = original[first] if number % 2 == 0 else (original[first] + original[first + 1]) / 2
            self.assertAlmostEqual(position, expected, delta=0.25, msg=f"frame {number}")
        self.assertEqual(result["progress"], sorted(result["progress"]))
        self.assertAlmostEqual(result["progress"][-1], 1.0)

    def test_repeated_frames_do_not_stutter(self):
        # 30 frames a second, but the picture only changes 15 times: like a slow game in a recording.
        slow = make("repeats.mp4", "-i", self.clip, "-t", "2", "-vf", "fps=15,fps=30", "-an", "-c:v", "libx264",
                    "-crf", "12")
        source = [bar_position(frame) for frame in frames(slow)]
        steps = [b - a for a, b in zip(source[4:40], source[5:40])]
        self.assertLess(min(steps), 0.1, "the test clip does stutter")
        for rate in (30, 60):
            result = self.run_job("mp4_h264", f"smooth{rate}.mp4", source=slow, end=2.0, duration=2.0, rate=rate)
            made = [bar_position(frame) for frame in frames(result["done"])][rate // 6:rate * 4 // 3]
            steps = [b - a for a, b in zip(made, made[1:])]
            even = 24 / rate  # the bar moves 24 of the 64 columns a second
            self.assertGreater(min(steps), even * 0.5)
            self.assertLess(max(steps), even * 1.5)

    def test_a_real_pause_stays_still(self):
        # Still for one second, then moving.
        paused = make("paused.mp4", "-i", self.clip, "-t", "2", "-vf", "tpad=start_mode=clone:start_duration=1", "-an",
                      "-c:v", "libx264", "-crf", "12")
        result = self.run_job("mp4_h264", "paused_out.mp4", source=paused, end=2.0, duration=2.0)
        made = [bar_position(frame) for frame in frames(result["done"])]
        self.assertLess(max(made[:58]) - min(made[:58]), 0.2)
        self.assertGreater(made[100] - made[58], 10)

    def test_every_model_at_awkward_sizes(self):
        # Sizes where the models need different padding. Wrong padding gives speckled pictures.
        picture = DATA / "pattern.png"
        make("pattern.png", "-f", "lavfi", "-i", "mandelbrot=s=1000x300:start_scale=0.3", "-frames:v", "1")
        for rate, name in ((30, "pan30.mp4"), (60, "pan60.mp4")):
            make(name, "-loop", "1", "-framerate", str(rate), "-i", str(picture), "-t", "0.5", "-vf",
                 f"crop=500:300:n*{480 // rate}:0,format=yuv420p", "-c:v", "libx264", "-crf", "8")
        truth = frames(str(DATA / "pan60.mp4"), 500, 300)
        for model in ("rife-v4.25-lite", "rife-v4.25", "rife-v4.25-heavy"):
            with self.subTest(model):
                result = self.run_job("mp4_h264", f"{model}.mp4", source=str(DATA / "pan30.mp4"), end=0.5,
                                      duration=0.5, model=model)
                made = frames(result["done"], 500, 300)
                errors = [sum((a - b) ** 2 for a, b in zip(made[i], truth[i])) / len(truth[i]) for i in (5, 11, 17)]
                self.assertLess(max(errors), 60, "the new frames do not match the real ones")

    def test_a_cut_stays_hard(self):
        result = self.run_job("mp4_h264", "cut_out.mp4", source=self.cut, end=2.0, duration=2.0)
        levels = brightness(result["done"])
        self.assertEqual(len(levels), 120)
        dark, bright = levels[0], levels[-1]
        self.assertFalse([v for v in levels if dark + 8 < v < bright - 8], "no mixed frames")
        self.assertEqual(sum(v < (dark + bright) / 2 for v in levels), 60)

    def test_colours_stay_the_same(self):
        for matrix in ("bt709", "smpte170m"):
            with self.subTest(matrix):
                source = make(f"colour_{matrix}.mp4", "-f", "lavfi", "-i", "smptebars=s=640x360:r=30:d=0.5", "-vf",
                              f"scale=out_color_matrix={matrix}:out_range=tv,format=yuv420p,setparams=colorspace={matrix}",
                              "-c:v", "libx264", "-crf", "8")
                output = self.run_job("mp4_h264", f"colour_out_{matrix}.mp4", source=source, end=0.5, duration=0.5)["done"]
                self.assertEqual(probe(output)[0].get("color_space"), matrix)
                raw = [subprocess.run([FFMPEG, "-loglevel", "error", "-i", path, "-frames:v", "1", "-vf",
                                       "scale=64:36:flags=area,format=yuv444p", "-f", "rawvideo", "-"],
                                      capture_output=True, check=True).stdout for path in (source, output)]
                differences = sorted(abs(a - b) for a, b in zip(*raw))
                self.assertLess(differences[int(len(differences) * 0.99)], 4)

    def test_every_format(self):
        for kind in FORMATS:
            with self.subTest(kind.key):
                encoder = {"h264": "libx264", "hevc": "libx265", "av1": "libsvtav1", "vp9": "libvpx-vp9",
                           "gif": "gif"}[kind.codec]
                result = self.run_job(kind.key, f"flow_{kind.key}{kind.extension}", end=0.5, encoder=encoder)
                self.assertIn("done", result, result.get("error"))
                streams = probe(result["done"])
                gif = kind.codec == "gif"
                self.assertEqual(int(streams[0]["nb_read_packets"]), 15 if gif else 30)
                self.assertEqual(len(streams), 1 if gif else 2)

    def test_turned_and_odd_sized_video(self):
        flat = make("flat.mp4", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=0.5", "-c:v", "libx264")
        turned = make("turned.mp4", "-display_rotation", "90", "-i", flat, "-c", "copy")
        odd = make("odd.mkv", "-f", "lavfi", "-i", "testsrc2=s=321x241:r=30:d=0.5", "-pix_fmt", "yuv444p",
                   "-c:v", "libx264")
        for source, size in ((turned, (360, 640)), (odd, (320, 240))):
            result = self.run_job("mp4_h264", "size.mp4", source=source, end=0.5, duration=0.5)
            self.assertIn("done", result, result.get("error"))
            video = probe(result["done"])[0]
            self.assertEqual((video["width"], video["height"]), size)

    def test_heavy_model(self):
        result = self.run_job("mp4_h264", "heavy.mp4", end=0.3, model="rife-v4.25-heavy")
        self.assertIn("done", result)
        self.assertFalse(result["fell_back"])

    def test_without_rife(self):
        result = self.run_job("mp4_h264", "cpu.mp4", start=0.5, end=1.0, use_rife=False)
        original = [bar_position(frame) for frame in frames(self.clip)]
        made = [bar_position(frame) for frame in frames(result["done"])]
        self.assertEqual(len(made), 30)
        for number in range(0, 28, 2):
            self.assertAlmostEqual(made[number], original[15 + number // 2], delta=0.4, msg=f"frame {number}")

    def test_broken_rife_falls_back(self):
        result = self.run_job("mp4_h264", "fell_back.mp4", end=0.5, model="no-such-model")
        self.assertIn("done", result, result.get("error"))
        self.assertTrue(result["fell_back"])
        self.assertEqual(int(probe(result["done"])[0]["nb_read_packets"]), 30)

    def test_broken_encoder_is_reported(self):
        result = self.run_job("mp4_h264", "bad_encoder.mp4", end=0.5, encoder="libx265_missing")
        self.assertIn("error", result)
        self.assertFalse(result["fell_back"])

    def test_cancel_leaves_nothing(self):
        def stop(job, result):
            wait(lambda: result["progress"], "first progress")
            job.cancel()
        result = self.run_job("mp4_h264", "cancelled.mp4", rate=240, before=stop)
        self.assertIn("cancelled", result)
        self.assertFalse((DATA / "cancelled.mp4").exists())
        self.assertEqual([p for p in leftovers() if "cancelled" in p], [])


if __name__ == "__main__":
    unittest.main()
