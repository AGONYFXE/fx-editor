"""Stage 4 checks: the export engine, then the window.

Run:  .venv\\Scripts\\python.exe -m unittest tests.test_stage4
"""
import json
import locale
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

TEMP = tempfile.TemporaryDirectory(prefix="vp_test_", ignore_cleanup_errors=True)
DATA = Path(TEMP.name)
os.environ["VIDEOPLAYER_DATA"] = str(DATA / "data")

from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from app.common.dependencies import find_ffmpeg_tool
from app.export.command import ExportRequest
from app.export.encoders import Encoders
from app.export.formats import FORMATS, format_by_key
from app.export.job import ExportJob, partial_path
from app.export.source import keyframe_before, read_source

FFMPEG = str(find_ffmpeg_tool("ffmpeg"))
FFPROBE = str(find_ffmpeg_tool("ffprobe"))
FRAME = 1 / 30


def make(name, *args):
    path = DATA / name
    subprocess.run([FFMPEG, "-loglevel", "error", "-y", *args, str(path)], check=True, timeout=60)
    return str(path)


def brightness(path):
    """Average brightness of every frame; the test clip gets steadily brighter."""
    raw = subprocess.run([FFMPEG, "-loglevel", "error", "-i", path, "-map", "0:v:0", "-fps_mode", "passthrough",
                          "-vf", "scale=32:18:flags=area,format=gray", "-f", "rawvideo", "-"],
                         capture_output=True, check=True, timeout=60).stdout
    size = 32 * 18
    return [sum(raw[i:i + size]) / size for i in range(0, len(raw), size)]


def probe(path):
    return json.loads(subprocess.run(
        [FFPROBE, "-v", "error", "-show_streams", "-show_format", "-of", "json", path],
        capture_output=True, check=True, timeout=30).stdout)


def wait(condition, what, seconds=40):
    end = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > end:
            raise AssertionError(f"Timed out: {what}")
        QTest.qWait(10)


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        locale.setlocale(locale.LC_NUMERIC, "C")
        if not hasattr(Base, "clip"):
            # A keyframe every 2 s, and brightness that rises about one step per frame.
            Base.clip = make(
                "it's a clip é 日本.mp4", "-f", "lavfi", "-i",
                "color=black:s=640x360:r=30:d=8,format=gray,geq=lum='16+219*T/8',format=yuv420p",
                "-f", "lavfi", "-i", "sine=d=8:r=48000", "-c:v", "libx264", "-crf", "10", "-g", "60",
                "-keyint_min", "60", "-sc_threshold", "0", "-c:a", "aac")
            Base.original = brightness(Base.clip)
            Base.encoders = Encoders()
            Base.encoders._check()


class Engine(Base):
    def request(self, key, output, fast=False, start=0.0, end=8.0, quality=1, source=None):
        info = read_source(source or self.clip)
        return ExportRequest(info, str(DATA / output), format_by_key(key), quality, fast, start, end, 8.0, FRAME,
                             keyframe_before(info, start) if fast else 0.0)

    def run_job(self, request, encoders=None):
        job = ExportJob(request, encoders or (["copy"] if request.fast else self.encoders.choices(request.format.codec)))
        result = {"progress": [], "encoders": []}
        job.progress.connect(lambda done, left: result["progress"].append(done))
        job.encoder_changed.connect(lambda name, fallback: result["encoders"].append((name, fallback)))
        job.finished.connect(lambda path: result.update(done=path))
        job.failed.connect(lambda text: result.update(error=text))
        job.cancelled.connect(lambda: result.update(cancelled=True))
        job.start()
        wait(lambda: result.keys() & {"done", "error", "cancelled"}, "export ends")
        return result

    def test_every_format_trims_to_the_exact_frames(self):
        first, last = 75, 134  # frames kept: 2.5 s up to 4.5 s
        for kind in FORMATS:
            if kind.key == "gif":
                continue
            with self.subTest(kind.key):
                request = self.request(kind.key, f"out_{kind.key}{kind.extension}", start=2.5, end=4.5)
                result = self.run_job(request)
                self.assertEqual(result.get("done"), request.output, result)
                info = probe(request.output)
                video = next(s for s in info["streams"] if s["codec_type"] == "video")
                audio = next(s for s in info["streams"] if s["codec_type"] == "audio")
                self.assertEqual(video["codec_name"], kind.codec)
                self.assertEqual((video["width"], video["height"]), (640, 360))
                self.assertIn(audio["codec_name"], ("aac", "mp3", "opus"))
                self.assertAlmostEqual(float(info["format"]["duration"]), 2, delta=0.08)
                frames = brightness(request.output)
                self.assertEqual(len(frames), 60)
                self.assertAlmostEqual(frames[0], self.original[first], delta=0.7)
                self.assertAlmostEqual(frames[-1], self.original[last], delta=0.7)
                self.assertFalse(os.path.exists(partial_path(request.output)))

    def test_times_between_frames_match_the_player(self):
        for start, end in ((2.51, 4.5), (2.5, 4.51), (2.51, 4.51)):
            for key in ("mp4_h264", "mkv"):
                with self.subTest(f"{start} {end} {key}"):
                    first, last = 76 if start == 2.51 else 75, 134 if end == 4.5 else 135
                    request = self.request(key, "between" + format_by_key(key).extension, start=start, end=end)
                    self.assertIn("done", self.run_job(request))
                    self.assertEqual(len(brightness(request.output)), last - first + 1)
                    self.assertLess(float(probe(request.output)["streams"][0]["start_time"]), 0.005)

    def test_uneven_frame_timing_is_kept(self):
        source = make("uneven.mp4", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=4", "-vf",
                      "select='not(between(mod(n,10),3,6))'", "-fps_mode", "vfr", "-c:v", "libx264")
        frames = len(brightness(source))
        request = self.request("mp4_h264", "uneven_out.mp4", source=source, end=4)
        request = request.__class__(**{**request.__dict__, "duration": 4.0})
        self.assertIn("done", self.run_job(request))
        self.assertEqual(len(brightness(request.output)), frames)
        self.assertAlmostEqual(float(probe(request.output)["format"]["duration"]), 4, delta=0.1)

    def test_software_encoders_work_too(self):
        for key, encoder in (("mp4_h264", "libx264"), ("mp4_hevc", "libx265"), ("mp4_av1", "libsvtav1")):
            with self.subTest(encoder):
                request = self.request(key, f"soft_{key}.mp4", start=1, end=2)
                self.assertIn("done", self.run_job(request, [encoder]))
                self.assertEqual(len(brightness(request.output)), 30)

    def test_whole_video_keeps_every_frame(self):
        request = self.request("mkv", "whole.mkv")
        result = self.run_job(request)
        self.assertEqual(len(brightness(request.output)), len(self.original))
        self.assertGreater(max(result["progress"]), 0.9)
        self.assertEqual(result["progress"], sorted(result["progress"]))

    def test_gif(self):
        request = self.request("gif", "out.gif", start=2, end=4)
        self.assertIn("done", self.run_job(request))
        stream = probe(request.output)["streams"][0]
        self.assertEqual((stream["width"], stream["height"]), (480, 270))
        self.assertAlmostEqual(len(brightness(request.output)), 30, delta=1)

    def test_fast_trim_starts_at_the_keyframe_we_announce(self):
        for start, keyframe in ((2.5, 2.0), (4.0, 4.0), (1.0, 0.0)):
            with self.subTest(start):
                request = self.request("mp4_h264", "fast.mp4", fast=True, start=start, end=6)
                self.assertAlmostEqual(request.fast_start, keyframe, delta=0.001)
                self.assertIn("done", self.run_job(request))
                frames = brightness(request.output)
                self.assertAlmostEqual(frames[0], self.original[round(keyframe * 30)], delta=0.2)
                self.assertAlmostEqual(len(frames), (6 - keyframe) * 30, delta=3)
                info = probe(request.output)
                self.assertEqual(len(info["streams"]), 2)
                self.assertAlmostEqual(float(info["format"]["duration"]), 6 - keyframe, delta=0.15)
                for stream in info["streams"]:  # sound and picture begin together
                    self.assertLess(float(stream["start_time"]), 0.05)

    def test_falls_back_when_the_graphics_card_fails(self):
        request = self.request("mp4_h264", "fallback.mp4", start=1, end=2)
        with mock.patch.dict("app.export.formats._LEVELS", {"h264_amf": (999, 999, 999)}):
            result = self.run_job(request, ["h264_amf", "libx264"])
        self.assertIn("done", result)
        self.assertEqual(result["encoders"], [("h264_amf", False), ("libx264", True)])

    def test_cancel_leaves_nothing_behind(self):
        request = self.request("webm", "cancelled.webm", quality=0)
        job = ExportJob(request, ["libvpx-vp9"])
        ended = []
        job.cancelled.connect(lambda: ended.append("cancelled"))
        job.finished.connect(lambda path: ended.append("finished"))
        job.start()
        wait(lambda: os.path.exists(partial_path(request.output)), "export starts")
        job.cancel()
        wait(lambda: ended, "cancel", 5)
        self.assertEqual(ended, ["cancelled"])
        self.assertEqual([p.name for p in DATA.glob("cancelled*")], [])

    def test_failed_export_keeps_the_old_file(self):
        broken = DATA / "broken.mp4"
        broken.write_bytes(b"nonsense" * 1000)
        request = self.request("mkv", "keep.mkv")
        Path(request.output).write_text("old")
        source = request.source.__class__(**{**request.source.__dict__, "path": str(broken)})
        result = self.run_job(request.__class__(**{**request.__dict__, "source": source}))
        self.assertIn("error", result)
        self.assertEqual(Path(request.output).read_text(), "old")
        self.assertFalse(os.path.exists(partial_path(request.output)))

    def test_odd_sizes_ten_bit_surround_and_silent(self):
        odd = make("odd.mkv", "-f", "lavfi", "-i", "testsrc2=s=321x241:r=30:d=1", "-pix_fmt", "yuv444p",
                   "-c:v", "libx264")
        ten = make("ten.mov", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=1", "-f", "lavfi", "-i",
                   "anullsrc=cl=5.1:d=1", "-c:v", "prores_ks", "-pix_fmt", "yuv422p10le", "-c:a", "pcm_s16le")
        for source, key, pixels, audio in (
                (odd, "mp4_h264", "yuv420p", 0), (ten, "mp4_hevc", "yuv420p10le", 6), (ten, "mp4_h264", "yuv420p", 6),
                (ten, "webm", "yuv420p", 2), (ten, "avi", "yuv420p", 2), (ten, "mp4_av1", "yuv420p10le", 6)):
            with self.subTest(f"{Path(source).name} to {key}"):
                request = self.request(key, "special" + format_by_key(key).extension, source=source, end=1)
                request = request.__class__(**{**request.__dict__, "duration": 1.0})
                result = self.run_job(request)
                self.assertIn("done", result)
                self.assertEqual(len(result["encoders"]), 1, "no fallback should be needed")
                streams = probe(request.output)["streams"]
                self.assertEqual(streams[0]["pix_fmt"], pixels)
                self.assertEqual(sum(s.get("channels", 0) for s in streams), audio)

    def test_which_sources_can_be_copied(self):
        info = read_source(self.clip)
        self.assertEqual([f.key for f in FORMATS if f.can_copy(info)], ["mp4_h264"])


if __name__ == "__main__":
    unittest.main()
