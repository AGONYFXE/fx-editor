"""Decoding, sound and playback, without the window."""
import time
import unittest
from itertools import pairwise

from tests.editor import FOLDER, clean_up, counter, ffmpeg, loudness, number_in, picture_file, song, until, wait

import numpy as np

from app.cache.store import DiskCache
from app.engine.decoder import LayerSource, Picture, Segment, VideoReader
from app.engine.player import Player
from app.engine.sound import RATE, Sounds, mix
from app.player.media import read_info
from app.project.clips import adapt_project, layer_from
from app.project.model import Project
from app.timeline.speed import Keyframe, SpeedCurve
from app.interpolation.preview import FlowClip, FlowPreview, PreviewSettings


def brightness(picture: Picture) -> np.ndarray:
    data, row, rows = picture.planes[0]
    plane = np.frombuffer(bytes(data), np.uint8).reshape(rows, row)
    if picture.kind == "rgba":
        return plane[:, :picture.width * 4].reshape(rows, picture.width, 4)[..., :3]
    return plane[:, :picture.width]


def whole(path: str) -> LayerSource:
    return LayerSource(lambda _: Segment(path, 0.0, 0.0, float("inf")))


def project_of(*entries) -> Project:
    project = Project()
    for path, start, values in reversed(entries):
        info = read_info(path)
        project = adapt_project(project, info)
        project, _ = project.add_layer(layer_from(info, project, start).change(**values))
    return project


class Decoding(unittest.TestCase):
    FORMATS = {"mkv": ["-c:v", "libx265", "-x265-params", "log-level=error"], "mov": ["-c:v", "prores_ks"],
               "avi": ["-c:v", "mpeg4", "-q:v", "2"], "webm": ["-c:v", "libvpx-vp9", "-b:v", "3M", "-cpu-used", "8"],
               "wmv": ["-c:v", "wmv2", "-q:v", "2"], "flv": ["-c:v", "flv1", "-q:v", "2"],
               "ts": ["-c:v", "libx264"], "gif": []}

    def check(self, source: LayerSource, places) -> None:
        for number in places:
            self.assertEqual(number_in(brightness(source.wait(number / 30 + 0.001))), number)

    def test_every_format_shows_the_exact_frame(self):
        original = counter("base.mp4", frames=75, sound=False)
        for ending, options in self.FORMATS.items():
            with self.subTest(ending):
                path = str(FOLDER / f"format.{ending}")
                ffmpeg("-i", original, "-r", "25" if ending == "gif" else "30", *options, path)
                info = read_info(path)
                self.assertEqual((info.width, info.height), (640, 360))
                self.assertAlmostEqual(info.duration, 2.5, delta=0.1)
                if ending == "gif":
                    continue
                source = whole(path)
                self.check(source, (40, 41, 42, 3, 70, 0, 39))
                source.close()

    def test_jumping_around_a_file_with_few_keyframes(self):
        path = str(FOLDER / "sparse.mp4")
        ffmpeg("-i", counter("a.mp4"), "-an", "-c:v", "libx264", "-g", "1000", "-sc_threshold", "0", path)
        source = whole(path)
        self.check(source, (170, 10, 90, 89, 88, 87, 80, 179, 0, 100))
        source.close()

    def test_graphics_card_and_processor_agree(self):
        path = str(FOLDER / "large.mp4")
        ffmpeg("-i", counter("a.mp4", sound=True), "-an", "-t", "2", "-vf", "scale=1920:1080:flags=neighbor", "-c:v",
               "libx264", "-preset", "ultrafast", path)
        for hardware in (True, False):
            reader = VideoReader(path, hardware)
            self.assertEqual(reader.hardware, hardware)
            reader.seek(1.0)
            picture = reader.read()
            while picture.time < 1.0 - 0.001:
                picture = reader.read()
            self.assertEqual(number_in(brightness(picture)), 30)
            reader.close()

    def test_turned_ten_bit_and_wide_pixels(self):
        turned, wide = str(FOLDER / "turned.mp4"), str(FOLDER / "wide.mkv")
        ffmpeg("-display_rotation", "90", "-i", counter("a.mp4"), "-t", "1", "-c", "copy", turned)
        ffmpeg("-i", counter("a.mp4"), "-t", "1", "-vf", "setsar=2/1", "-c:v", "libx265", "-pix_fmt", "yuv420p10le",
               "-x265-params", "log-level=error", wide)
        self.assertEqual((read_info(turned).width, read_info(turned).height), (360, 640))
        self.assertEqual((read_info(wide).width, read_info(wide).height), (1280, 360))
        reader = VideoReader(turned)
        self.assertEqual(reader.read().turn % 2, 1)
        reader.close()
        source = whole(wide)
        self.check(source, (12, 5))
        source.close()

    def test_what_is_not_a_video(self):
        self.assertEqual(read_info(song()).kind, "audio")
        self.assertEqual(read_info(picture_file()).kind, "image")
        with_cover = str(FOLDER / "cover.mp3")
        ffmpeg("-i", song(), "-i", picture_file(), "-map", "0", "-map", "1", "-c:a", "copy", "-c:v", "png",
               "-disposition:v", "attached_pic", with_cover)
        self.assertEqual(read_info(with_cover).kind, "audio")


class Sound(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sounds = Sounds(DiskCache())

    @classmethod
    def tearDownClass(cls):
        cls.sounds.close()

    def mixed(self, project: Project, mute_below: float = 0.25) -> np.ndarray:
        self.sounds.complete(project, mute_below, lambda: False)
        return mix(project, self.sounds, 0, round(project.duration * RATE), mute_below).mean(1)

    def test_layers_are_added_at_their_places(self):
        project = project_of((song(), 1.0, dict(volume=50.0)), (counter("a.mp4"), 0.0, {}))
        sound = self.mixed(project)
        self.assertLess(loudness(sound, 880, 0.1, 0.9), 0.001)
        self.assertAlmostEqual(loudness(sound, 880, 1.5, 4.5) / loudness(sound, 440, 1.5, 4.5), 0.5, delta=0.1)

    def test_slow_parts_are_silent_and_the_pitch_stays(self):
        keys = (Keyframe(0.0, 1.0), Keyframe(2.0, 1.0), Keyframe(2.05, 0.1), Keyframe(3.0, 0.1))
        project = project_of((counter("a.mp4"), 0.0, dict(ramp=True, keys=keys, last=3.0)))
        sound = self.mixed(project)
        self.assertGreater(loudness(sound, 440, 0.3, 1.8), 0.08)
        self.assertLess(abs(sound[int(3 * RATE):int(8 * RATE)]).max(), 0.002)
        slow = project_of((counter("a.mp4"), 0.0, dict(speed=0.5)))
        sound = self.mixed(slow)
        self.assertGreater(loudness(sound, 440, 1, 10), 0.05)
        self.assertLess(loudness(sound, 220, 1, 10), 0.01)

    def test_split_halves_join_without_a_click(self):
        project = project_of((counter("a.mp4"), 0.0, {}))
        left, right = project.layers[0].split(2.0, 7)
        whole_sound = self.mixed(project)
        halves = self.mixed(project.change(layers=(left, right)))
        around = slice(int(1.9 * RATE), int(2.1 * RATE))
        self.assertLess(abs(np.diff(halves[around])).max(), abs(np.diff(whole_sound[around])).max() * 1.6)


class Playing(unittest.TestCase):
    def setUp(self):
        self.sounds = Sounds(DiskCache())
        self.player = Player(self.sounds)
        self.player.set_muted(True)

    def tearDown(self):
        self.player.close()
        self.sounds.close()

    def number(self, index: int = 0) -> int:
        until(self.player.ready, "the pictures")
        return number_in(brightness(self.player.items()[index].picture))

    def test_three_layers_stay_in_step_with_the_clock(self):
        player = self.player
        player.set_project(project_of((counter("a.mp4"), 0.5, {}), (counter("b.mp4", color=(20, 90, 160)), 0.0, dict(speed=0.5)),
                                      (counter("a.mp4"), 0.0, {})))
        player.show_frame(0.0)
        until(player.ready, "the start")
        seen = []

        def look(seconds):
            seen.append((time.perf_counter(), seconds, player.ready()))
        player.position_changed.connect(look)
        player.play()
        wait(3500)
        player.pause()
        seen = [entry for entry in seen if entry[1] > 0.3][:-1]
        times, places = [entry[0] for entry in seen], [entry[1] for entry in seen]
        self.assertGreater(sum(entry[2] for entry in seen) / len(seen), 0.97, "pictures were late")
        self.assertLess(max(b - a for a, b in pairwise(places)), 0.11)
        drift = (places[-1] - places[0]) - (times[-1] - times[0])
        self.assertLess(abs(drift), 0.05)
        here = round(player.position * 30)
        self.assertEqual([self.number(0), self.number(1), self.number(2)], [here, here // 2, here - 15])

    def test_gap_and_end(self):
        player = self.player
        player.set_project(project_of((counter("a.mp4"), 2.0, dict(last=1.0)), (counter("a.mp4"), 0.0, dict(last=1.0))))
        player.show_frame(1.5)
        self.assertEqual(player.items(), [])
        player.show_frame(100)
        self.assertAlmostEqual(player.position, 3 - 1 / 30, 4)
        self.assertEqual(self.number(), 29)
        player.seek(2.8)
        player.play()
        until(lambda: player.paused, "the end", 3)
        self.assertAlmostEqual(player.position, 3 - 1 / 30, 4)

    def test_a_missing_file_does_not_stop_the_rest(self):
        player = self.player
        project = project_of((counter("a.mp4"), 0.0, dict(last=1.0)), (counter("a.mp4"), 0.0, dict(last=1.0)))
        player.set_project(project.with_layer(project.layers[0].change(path=str(FOLDER / "gone.mp4"))))
        player.show_frame(0.5)
        until(player.ready, "the other one")
        wait(100)
        self.assertEqual(number_in(brightness(player.items()[0].picture)), 15)


class FlowPreviewPieces(unittest.TestCase):
    def test_pieces_replace_only_their_part(self):
        preview = FlowPreview(DiskCache())
        try:
            clip = counter("flow2.mp4", frames=90, size=(320, 240), sound=False)
            first = FlowClip(1, clip, 3.0, 60, SpeedCurve(1.0), 0.5, 2.5)
            preview.configure(PreviewSettings(0, 1), [first])
            until(lambda: preview.ready_fraction() >= 1, "the pieces", 40)
            self.assertEqual(preview.ready_ranges(1), [(0.5, 2.5)])
            self.assertNotEqual(preview.segment_at(1, clip, 1.0).path, clip)
            self.assertEqual(preview.segment_at(2, clip, 1.0).path, clip, "another clip without Optical Flow")
            source = LayerSource(lambda seconds: preview.segment_at(1, clip, seconds))
            for place in range(30, 150):
                picture = source.wait(place / 60 + 0.001)
                self.assertAlmostEqual(picture.time, place / 60, delta=0.004)
            source.close()
            # A split half with the same footage needs no new work.
            again = FlowClip(5, clip, 3.0, 60, SpeedCurve(1.0), 1.0, 2.0, 4.0)
            preview.configure(PreviewSettings(0, 1), [first, again])
            until(lambda: preview.ready_fraction() >= 1, "known pieces", 2)
        finally:
            preview.close()


def tearDownModule():
    clean_up()


if __name__ == "__main__":
    unittest.main()
