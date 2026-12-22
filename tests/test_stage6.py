"""Stage 6 checks: speed maths and sound, exports, then the window. Needs a Vulkan graphics card.

Run:  .venv\\Scripts\\python.exe -m unittest tests.test_stage6
"""
import json
import locale
import math
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

import numpy as np

TEMP = tempfile.TemporaryDirectory(prefix="vp_test_", ignore_cleanup_errors=True)
DATA = Path(TEMP.name)
os.environ["VIDEOPLAYER_DATA"] = str(DATA / "data")

from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from app.common.dependencies import find_ffmpeg_tool
from app.export.command import ExportRequest
from app.export.formats import FORMATS, format_by_key
from app.export.job import ExportJob
from app.export.source import read_source
from app.interpolation.plan import FlowOptions
from app.interpolation.preview import plan_pieces
from app.interpolation.sound import stretch
from app.timeline.speed import Keyframe, Remap, SpeedCurve

FFMPEG = str(find_ffmpeg_tool("ffmpeg"))
FFPROBE = str(find_ffmpeg_tool("ffprobe"))
FRAME = 1 / 30
RATE = 48000
RAMP = SpeedCurve(1.0, (Keyframe(0.5, 1.0), Keyframe(1.2, 0.3, False), Keyframe(2.0, 2.0)))


def make(name, *args):
    path = DATA / name
    subprocess.run([FFMPEG, "-loglevel", "error", "-y", *args, str(path)], check=True, timeout=60)
    return str(path)


def probe(path):
    return json.loads(subprocess.run(
        [FFPROBE, "-v", "error", "-count_packets", "-show_streams", "-of", "json", path],
        capture_output=True, check=True, timeout=30).stdout)["streams"]


def rows(path):
    """The middle row of every frame, 640 wide."""
    raw = subprocess.run([FFMPEG, "-loglevel", "error", "-i", path, "-map", "0:v:0", "-fps_mode", "passthrough",
                          "-vf", "scale=640:360,format=gray,crop=640:2:0:180", "-f", "rawvideo", "-"],
                         capture_output=True, check=True, timeout=60).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, 2, 640)[:, 0].astype(float)


def bars(path):
    """Centre of the bright bar in every frame, in pixels."""
    light = np.maximum(rows(path) - 70, 0)
    return (light * np.arange(640)).sum(1) / np.maximum(light.sum(1), 1)


def sound(path):
    raw = subprocess.run([FFMPEG, "-loglevel", "error", "-i", path, "-map", "0:a:0", "-af",
                          "aresample=async=1:first_pts=0", "-ac", "1", "-ar", str(RATE), "-f", "s16le", "-"],
                         capture_output=True, check=True, timeout=60).stdout
    return np.frombuffer(raw, np.int16).astype(float)


def pitch(samples):
    size = 1 << 17
    return np.abs(np.fft.rfft(samples * np.hanning(len(samples)), size)).argmax() * RATE / size


def wait(condition, what, seconds=40):
    end = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > end:
            raise AssertionError(f"Timed out: {what}")
        QTest.qWait(10)


class Rules(unittest.TestCase):
    def test_constant_speed(self):
        source, output = SpeedCurve(0.25).table(2, 4)
        self.assertEqual((source[0], source[-1], output[0]), (2, 4, 0))
        self.assertAlmostEqual(output[-1], 8)
        self.assertAlmostEqual(SpeedCurve(4).output_length(0, 10), 2.5)

    def test_whole_number_speeds(self):
        curve = SpeedCurve(1, (Keyframe(0, 1), Keyframe(1, 4)))
        self.assertTrue(0.25 < curve.output_length(0, 1) < 1)

    def test_straight_ramp_matches_the_formula(self):
        curve = SpeedCurve(1.0, (Keyframe(1, 1.0, False), Keyframe(3, 0.25, False)))
        self.assertAlmostEqual(curve.output_length(0, 5), 1 + 2 * math.log(4) / 0.75 + 2 / 0.25, places=6)
        self.assertAlmostEqual(curve.speed_at(2), 0.625)

    def test_trimming_takes_a_part_of_the_same_curve(self):
        whole = RAMP.output_length(0, 3)
        self.assertAlmostEqual(RAMP.output_length(0, 0.9) + RAMP.output_length(0.9, 3), whole, places=6)

    def test_keyframes_stay_in_order(self):
        curve, index = RAMP.with_key(Keyframe(9, 99), 1, FRAME)
        self.assertEqual(index, 1)
        self.assertAlmostEqual(curve.keys[1].time, 2.0 - FRAME)
        self.assertEqual(curve.keys[1].speed, 10)
        curve, index = RAMP.with_key(Keyframe(1.0, 0.5))
        self.assertEqual((index, len(curve.keys)), (1, 4))
        single = SpeedCurve(1.0, (Keyframe(1, 0.5),))
        self.assertEqual(single.without_key(0), SpeedCurve(0.5))

    def test_preview_pieces(self):
        normal = plan_pieces(SpeedCurve(), 120, 0, 5, 5)
        self.assertEqual([tuple(p) for p in normal], [(0, 2, 120), (2, 2, 120), (4, 1, 120)])
        slow = plan_pieces(SpeedCurve(0.25), 120, 1.2, 1.9, 5)
        self.assertEqual([tuple(p) for p in slow], [(1.0, 0.5, 480), (1.5, 0.5, 480)])
        ramp = plan_pieces(RAMP, 60, 0, 4, 4)
        self.assertEqual(ramp[-1].rate, 30)
        for left, right in zip(ramp, ramp[1:]):
            self.assertAlmostEqual(left.start + left.length, right.start)
        self.assertGreater(max(p.rate for p in ramp), 150)

    def stretched(self, samples, curve, start, end, mute_below=0.0):
        blocks = []
        source, output = curve.table(start, end)
        stretch(np.stack([samples, samples], 1).astype(np.int16), RATE, source, output, mute_below, blocks.append)
        result = np.concatenate(blocks)
        self.assertEqual(len(result), round(output[-1] * RATE))
        return result[:, 0].astype(float), source, output

    def test_sound_keeps_its_pitch_and_level(self):
        tone = 9000 * np.sin(2 * np.pi * 440 * np.arange(3 * RATE) / RATE)
        result, _source, output = self.stretched(tone, RAMP, 0, 3)
        for second in np.arange(0.1, output[-1] - 0.3, 0.3):
            part = result[int(second * RATE):][:int(0.2 * RATE)]
            self.assertAlmostEqual(pitch(part), 440, delta=3)
            self.assertAlmostEqual(np.abs(part).max(), 9000, delta=300)

    def test_sound_at_normal_speed_is_untouched(self):
        noise = np.random.default_rng(1).normal(0, 4000, 2 * RATE)
        curve = SpeedCurve(1.0, (Keyframe(1.5, 1.0), Keyframe(1.9, 0.5)))
        result, _source, _output = self.stretched(noise, curve, 0, 2)
        self.assertLess(np.abs(result[:RATE] - noise[:RATE].astype(np.int16)).max(), 2)

    def test_sound_stays_in_sync(self):
        clicks = np.zeros(3 * RATE)
        moments = (0.2, 0.8, 1.2, 1.7, 2.5)
        for moment in moments:
            clicks[int(moment * RATE):][:60] = 25000
        result, source, output = self.stretched(clicks, RAMP, 0, 3)
        for moment in moments:
            expected = np.interp(moment, source, output)
            first = int((expected - 0.1) * RATE)
            found = (first + np.abs(result[first:first + int(0.2 * RATE)]).argmax()) / RATE
            self.assertAlmostEqual(found, expected, delta=0.03)

    def test_slow_parts_are_muted(self):
        tone = 9000 * np.sin(2 * np.pi * 440 * np.arange(3 * RATE) / RATE)
        result, source, output = self.stretched(tone, RAMP, 0, 3, mute_below=0.5)
        middle = int(np.interp(1.2, source, output) * RATE)
        self.assertEqual(np.abs(result[middle - 2000:middle + 2000]).max(), 0)
        self.assertGreater(np.abs(result[:RATE // 4]).max(), 8000)


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        locale.setlocale(locale.LC_NUMERIC, "C")
        if not hasattr(Base, "clip"):
            # A bright bar moving 6 pixels a frame, with a 440 Hz tone.
            Base.clip = make(
                "moving é 日本.mp4", "-f", "lavfi", "-i", "color=0x303030:s=640x360:r=30:d=3",
                "-f", "lavfi", "-i", "color=white:s=60x360:r=30:d=3", "-f", "lavfi", "-i", "sine=d=3:r=48000",
                "-filter_complex", "[0][1]overlay=x=n*6:y=0,noise=c0s=6:c0f=p,format=yuv420p[v]",
                "-map", "[v]", "-map", "2:a", "-c:v", "libx264", "-crf", "12", "-c:a", "aac", "-b:a", "192k")
            Base.original = bars(Base.clip)
            # White pictures and clicks at the same moments.
            flash = "+".join(f"between(t,{t}-0.001,{t}+0.065)" for t in (0.3, 0.8, 1.5, 2.2))
            Base.flashes = make(
                "flashes.mkv", "-f", "lavfi", "-i", f"color=black:s=640x360:r=30:d=3,"
                f"drawbox=color=white:t=fill:enable='{flash}',format=yuv420p",
                "-f", "lavfi", "-i", f"aevalsrc='0.8*sin(2*PI*1000*t)*({flash})':s=48000:d=3",
                "-c:v", "libx264", "-crf", "12", "-c:a", "pcm_s16le")

    def bar_at(self, moment):
        """Where the bar is at a moment of the original, also between frames."""
        return np.interp(moment, np.arange(len(self.original)) * FRAME, self.original)


class Exports(Base):
    def run_job(self, output, curve, key="mp4_h264", source=None, start=0.0, end=3.0, flow=None, blend=False,
                mute_below=0.25, encoder="libx264", before=None):
        info = read_source(source or self.clip)
        request = ExportRequest(info, str(DATA / output), format_by_key(key), 0, False, start, end, 3.0, FRAME,
                                flow=FlowOptions(**flow) if flow else None, remap=Remap(curve, blend, mute_below))
        job = ExportJob(request, [encoder])
        result = {"progress": [], "fell_back": False, "length": request.length}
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

    def check_moments(self, path, curve, start, end, rate, delta, snap=False):
        source, output = curve.table(start, end)
        made = bars(path)
        self.assertEqual(len(made), math.ceil(output[-1] * rate - 0.01))
        moments = np.interp(np.arange(len(made)) / rate, output, source)
        if snap:
            moments = np.floor(moments / FRAME + 0.021) * FRAME
        moments = np.minimum(moments, 3 - FRAME)
        errors = np.abs(made - self.bar_at(moments))
        self.assertLess(errors.max(), delta, f"frame {errors.argmax()} of {len(made)}")

    def test_ramp_with_optical_flow_shows_the_exact_moments(self):
        result = self.run_job("ramp.mp4", RAMP, flow={"rate": 60})
        self.assertIn("done", result, result.get("error"))
        self.assertFalse(result["fell_back"])
        self.check_moments(result["done"], RAMP, 0, 3, 60, 1.5)
        video, audio = probe(result["done"])
        self.assertAlmostEqual(float(video["duration"]), result["length"], delta=0.02)
        self.assertAlmostEqual(float(audio["duration"]), result["length"], delta=0.05)

    def test_trimmed_ramp(self):
        result = self.run_job("trimmed.mp4", RAMP, start=0.8, end=1.8, flow={"rate": 60})
        self.check_moments(result["done"], RAMP, 0.8, 1.8, 60, 1.5)

    def test_slow_motion_repeats_frames(self):
        result = self.run_job("repeat.mp4", SpeedCurve(0.5))
        self.check_moments(result["done"], SpeedCurve(0.5), 0, 3, 30, 0.5, snap=True)

    def test_ramp_repeats_frames(self):
        result = self.run_job("repeat_ramp.mp4", RAMP)
        self.check_moments(result["done"], RAMP, 0, 3, 30, 0.5, snap=True)

    def test_fast(self):
        for speed in (1.5, 4.0):
            result = self.run_job("fast.mp4", SpeedCurve(speed))
            self.check_moments(result["done"], SpeedCurve(speed), 0, 3, 30, 0.5, snap=True)

    def test_slow_motion_blends_frames(self):
        result = self.run_job("blend.mp4", SpeedCurve(0.5), blend=True)
        self.check_moments(result["done"], SpeedCurve(0.5), 0, 3, 30, 1.0)
        made = rows(result["done"])
        mixed = ((made > 90) & (made < 200)).sum(1)  # grey edges exist only in mixed frames
        self.assertGreater(mixed[21:160:2].min(), 6)
        self.assertLess(mixed[20:160:2].max(), 6)

    def test_sound_matches_picture(self):
        for name, curve in (("ramp", RAMP), ("slow", SpeedCurve(0.5)), ("fast", SpeedCurve(1.5))):
            with self.subTest(name):
                result = self.run_job(f"sync_{name}.mkv", curve, key="mkv", source=self.flashes, flow={"rate": 60})
                light = rows(result["done"]).mean(1) > 128
                flashes = np.flatnonzero(light[1:] & ~light[:-1]) + 1
                loud = np.convolve(np.abs(sound(result["done"])), np.ones(240) / 240, "same") > 3000
                beeps = np.flatnonzero(loud[1:] & ~loud[:-1]) / RATE
                beeps = beeps[np.diff(beeps, prepend=-1) > 0.2]
                self.assertEqual(len(flashes), 4)
                self.assertEqual(len(beeps), 4)
                for picture, beep in zip(flashes / 60, beeps):
                    self.assertAlmostEqual(picture, beep, delta=0.035)

    def test_pitch_and_mute(self):
        result = self.run_job("pitch.mp4", SpeedCurve(0.5))
        samples = sound(result["done"])
        self.assertAlmostEqual(len(samples) / RATE, 6, delta=0.05)
        self.assertAlmostEqual(pitch(samples[RATE:3 * RATE]), 440, delta=3)
        result = self.run_job("muted.mp4", SpeedCurve(0.2), end=1.0)
        self.assertLess(np.abs(sound(result["done"])).max(), 5)
        result = self.run_job("not_muted.mp4", SpeedCurve(0.2), end=1.0, mute_below=0.0)
        self.assertGreater(np.abs(sound(result["done"])).max(), 1000)

    def test_every_format(self):
        for kind in FORMATS:
            with self.subTest(kind.key):
                encoder = {"h264": "libx264", "hevc": "libx265", "av1": "libsvtav1", "vp9": "libvpx-vp9",
                           "gif": "gif"}[kind.codec]
                result = self.run_job(f"all_{kind.key}{kind.extension}", RAMP, kind.key, start=0.5, end=1.0,
                                      encoder=encoder)
                self.assertIn("done", result, result.get("error"))
                streams = probe(result["done"])
                gif = kind.codec == "gif"
                self.assertEqual(int(streams[0]["nb_read_packets"]),
                                 math.ceil(result["length"] * (15 if gif else 30) - 0.01))
                self.assertEqual(len(streams), 1 if gif else 2)

    def test_video_without_sound(self):
        silent = make("silent.mp4", "-i", self.clip, "-an", "-c", "copy")
        result = self.run_job("silent_out.mp4", RAMP, source=silent)
        self.assertEqual(len(probe(result["done"])), 1)

    def test_broken_ai_blends_instead(self):
        result = self.run_job("no_ai.mp4", RAMP, flow={"rate": 60, "model": "no-such-model"})
        self.assertIn("done", result, result.get("error"))
        self.assertTrue(result["fell_back"])
        self.check_moments(result["done"], RAMP, 0, 3, 60, 1.5)

    def test_cancel(self):
        def stop(job, result):
            wait(lambda: result["progress"], "first progress")
            job.cancel()
        result = self.run_job("cancelled.mp4", SpeedCurve(0.05), flow={"rate": 240}, before=stop)
        self.assertIn("cancelled", result)
        self.assertEqual([p.name for p in DATA.glob("cancelled*")], [])


if __name__ == "__main__":
    unittest.main()
