"""Tracking, stabilizing and following, on footage whose movement is known."""
import math
import unittest
from unittest import mock

from tests.editor import (
    FOLDER, clean_up, click, counter, drag, ffmpeg, frames_of, picture_file, press, until, wait)

import cv2
import numpy as np
from PySide6.QtCore import QByteArray, QMimeData, QPointF, Qt
from PySide6.QtGui import QDropEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMessageBox, QWidget

from app.export.formats import format_by_key
from app.export.render import RenderJob, RenderRequest, plain_layer
from app.player.media import read_info
from app.project.clips import adapt_project, layer_from
from app.project.document import Document
from app.project.files import ProjectError, load_project, save_project, to_text
from app.project.model import Follow, Layer, Project, Steady, Target, Track
from app.project.motion import cover_zoom, may_follow, place_of, pose_of
from app.project.ties import attach
from app.settings.store import Settings
from app.tracking.job import TrackJob
from app.ui.main_window import MainWindow
from app.ui.theme import theme

W, H, FRAMES = 640, 360, 90
POINTS = ((-120.0, -60.0), (130.0, 50.0), (20.0, 90.0))  # marks, seen from the middle of the picture


def camera(number: int, turning: bool) -> tuple[complex, complex]:
    """Size and rotation, and the shift."""
    t = number / 30
    shift = complex(22 * math.sin(t * 2.1) + 6 * math.sin(t * 23), 16 * math.cos(t * 1.7) + 6 * math.sin(t * 19 + 1))
    if not turning:
        return 1 + 0j, shift
    angle = math.radians(5 * math.sin(t * 1.9) + 1.5 * math.sin(t * 17))
    return math.exp(0.08 * math.sin(t * 1.3)) * complex(math.cos(angle), math.sin(angle)), shift


def truth(number: int, point: tuple[float, float], turning: bool) -> complex:
    form, shift = camera(number, turning)
    return form * complex(*point) + shift


def shaky(turning: bool = False) -> str:
    path = FOLDER / f"shaky{turning:d}.mp4"
    if path.exists():
        return str(path)
    noise = np.random.default_rng(5)
    scene = cv2.GaussianBlur(noise.integers(0, 256, (900, 1400, 3), np.uint8), (0, 0), 4)
    scene = cv2.normalize(scene, None, 60, 170, cv2.NORM_MINMAX)
    for x, y in POINTS:
        x, y = round(700 + x), round(450 + y)
        cv2.rectangle(scene, (x - 9, y - 9), (x, y), (250, 250, 250), -1)
        cv2.rectangle(scene, (x, y), (x + 9, y + 9), (250, 250, 250), -1)
        cv2.rectangle(scene, (x, y - 9), (x + 9, y), (5, 5, 5), -1)
        cv2.rectangle(scene, (x - 9, y), (x, y + 9), (5, 5, 5), -1)
    data = bytearray()
    for number in range(FRAMES):
        form, shift = camera(number, turning)
        away = complex(W / 2 - 0.5, H / 2 - 0.5) + shift - form * complex(700, 450)
        matrix = np.array([[form.real, -form.imag, away.real], [form.imag, form.real, away.imag]])
        data += cv2.warpAffine(scene, matrix, (W, H)).tobytes()
    ffmpeg("-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}", "-r", 30, "-i", "pipe:0", "-c:v", "libx264",
           "-crf", "14", "-g", "40", "-pix_fmt", "yuv420p", "-vf", "scale=out_color_matrix=bt709", "-colorspace",
           "bt709", path, data=bytes(data))
    return str(path)


def target(number: int, point, turning: bool = False, frame: int = 0, whole: bool = False) -> Target:
    """Placed in one frame, or with the true places everywhere."""
    frames = range(FRAMES) if whole else [frame]
    places = [truth(n, point, turning) for n in frames]
    return Target(number, Track(tuple(n / 30 for n in frames), tuple(p.real for p in places),
                                tuple(p.imag for p in places)), 12, 36)


def project_of(path: str, **values) -> Project:
    info = read_info(path)
    project = adapt_project(Project(), info)
    return project.add_layer(layer_from(info, project, 0.0).change(**values))[0]


def still(frames: np.ndarray, point: tuple[float, float]) -> np.ndarray:
    """Where a mark is in each frame, as complex numbers: found apart from the app's own tracker."""
    result = []
    mark = np.full((19, 19), 250, np.uint8)
    mark[:9, 10:] = mark[10:, :9] = 5
    for frame in frames:
        gray = cv2.cvtColor(np.ascontiguousarray(frame), cv2.COLOR_RGB2GRAY)
        left, top = round(W / 2 + point[0] - 45), round(H / 2 + point[1] - 45)
        table = cv2.matchTemplate(gray[top:top + 90, left:left + 90], mark, cv2.TM_CCOEFF_NORMED)
        _, _, _, (x, y) = cv2.minMaxLoc(table)
        (x, y), = cv2.cornerSubPix(gray, np.array([[[x + left + 9.0, y + top + 9.0]]], np.float32), (4, 4), (-1, -1),
                                   (3, 40, 0.001))[0]
        result.append(complex(x, y))
    return np.array(result)


class Tracks(unittest.TestCase):
    def follow(self, path: str, targets, seconds: float = 0.0, ways=(1,), **values) -> TrackJob:
        layer = project_of(path).layers[0].change(targets=tuple(targets), **values)
        job = TrackJob(layer, list(targets), seconds, ways)
        job.start()
        job.join(30)
        self.assertEqual(job.problem, "")
        return job

    def check(self, job: TrackJob, number: int, point, turning: bool, limit: float = 0.5) -> None:
        track = job.found[number]
        away = [abs(complex(x, y) - truth(round(time * 30), point, turning)) for time, x, y in
                zip(track.times, track.x, track.y)]
        self.assertLess(np.mean(away), limit / 2)
        self.assertLess(max(away), limit)

    def test_shaking_turning_and_growing(self):
        for turning in (False, True):
            job = self.follow(shaky(turning), [target(i, p, turning) for i, p in enumerate(POINTS, 1)])
            for number, point in enumerate(POINTS, 1):
                self.assertEqual(len(job.found[number].times), FRAMES)
                self.check(job, number, point, turning)

    def test_both_ways_from_the_middle(self):
        job = self.follow(shaky(), [target(1, POINTS[0], frame=50)], 50 / 30, (1, -1))
        times = np.array(job.found[1].times)
        self.assertEqual([round(t * 30) for t in times], list(range(FRAMES)))
        self.check(job, 1, POINTS[0], False)

    def test_only_the_part_in_use(self):
        job = self.follow(shaky(), [target(1, POINTS[0], frame=40)], 10 / 30, (1, -1), first=1.0, last=2.0)
        self.assertEqual([round(t * 30) for t in job.found[1].times], list(range(30, 61)))

    def test_lost_when_it_is_covered(self):
        path = str(FOLDER / "covered.mp4")
        ffmpeg("-i", shaky(), "-vf", "drawbox=0:0:640:360:gray:fill:enable='gte(t,1.49)'", "-c:v", "libx264", path)
        job = self.follow(path, [target(1, POINTS[0])])
        self.assertAlmostEqual(job.lost[1], 1.5, delta=0.02)
        self.assertEqual(len(job.found[1].times), 45)

    def test_plain_areas_are_reported(self):
        job = self.follow(counter("plain.mp4", frames=10), [Target(1, Track((0.0,), (0.0,), (100.0,)), 12, 30)])
        self.assertEqual(job.plain, {1})

    def test_stopping_keeps_what_was_found(self):
        layer = project_of(shaky()).layers[0]
        job = TrackJob(layer, [target(1, POINTS[0])], 0.0, (1,))
        job.stop()
        job.start()
        job.join()
        self.assertEqual(job.problem, "")

    def test_a_turned_phone_video(self):
        path = str(FOLDER / "phone.mp4")
        ffmpeg("-display_rotation", "90", "-i", shaky(), "-c", "copy", path)
        layer = project_of(path).layers[0]
        self.assertEqual((layer.width, layer.height), (H, W))
        first = truth(0, POINTS[0], False) * -1j  # a quarter turn to the left
        job = TrackJob(layer, [Target(1, Track((0.0,), (first.real,), (first.imag,)), 12, 36)], 0.0, (1,))
        job.start()
        job.join(20)
        track = job.found[1]
        for number in (30, 60, 89):
            place = truth(number, POINTS[0], False) * -1j
            self.assertLess(abs(complex(track.x[number], track.y[number]) - place), 0.6)


class Maths(unittest.TestCase):
    def clip(self, count: int, turning: bool, **steady) -> tuple[Project, Layer]:
        targets = tuple(target(i, p, turning, whole=True) for i, p in enumerate(POINTS[:count], 1))
        project = project_of(shaky(turning), targets=targets, steady=Steady(**steady))
        return project, project.layers[0]

    def seen(self, project: Project, layer: Layer, number: int, point, turning: bool) -> complex:
        place = truth(number, point, turning)
        x, y, _ = pose_of(project, layer, number / 30).picture @ (place.real, place.imag, 1)
        return complex(x, y)

    def test_hold_still(self):
        project, layer = self.clip(1, False, mode="lock", fill=False)
        places = [self.seen(project, layer, n, POINTS[0], False) for n in range(FRAMES)]
        self.assertLess(np.ptp(np.real(places)) + np.ptp(np.imag(places)), 1e-6)
        project, layer = self.clip(3, True, mode="lock", scale=True, fill=False)
        for point in POINTS:
            places = [self.seen(project, layer, n, point, True) for n in range(FRAMES)]
            self.assertLess(np.ptp(np.real(places)) + np.ptp(np.imag(places)), 1e-6)

    def test_parts_can_be_left_out(self):
        project, layer = self.clip(2, True, mode="lock", rotation=False, scale=False, fill=False)
        for number in (0, 20, 70):
            matrix = pose_of(project, layer, number / 30).picture
            np.testing.assert_allclose(matrix[:2, :2], np.eye(2), atol=1e-9)

    def test_smooth_keeps_the_slow_movement(self):
        project, layer = self.clip(1, False, mode="smooth", smooth=0.5, fill=False)
        places = np.array([self.seen(project, layer, n, POINTS[0], False) for n in range(FRAMES)])
        before = np.array([truth(n, POINTS[0], False) for n in range(FRAMES)])
        self.assertLess(abs(np.diff(places, 2)).mean(), abs(np.diff(before, 2)).mean() * 0.15)
        self.assertGreater(np.ptp(places.real), 20, "the slow swing stays")

    def test_no_edges(self):
        for count, turning, mode in ((1, False, "lock"), (3, True, "lock"), (3, True, "smooth")):
            project, layer = self.clip(count, turning, mode=mode, scale=True)
            zoom = cover_zoom(layer.targets, layer.steady, W, H)
            self.assertTrue(1.0 < zoom < 1.6, zoom)
            closest = 1e9
            for number in range(FRAMES):
                back = np.linalg.inv(pose_of(project, layer, number / 30).picture)
                for corner in ((0, 0), (W, 0), (0, H), (W, H)):
                    x, y, _ = back @ (*corner, 1)
                    closest = min(closest, W / 2 - abs(x), H / 2 - abs(y))
            self.assertAlmostEqual(closest, 0, 6, "just enough")

    def test_smoothing_gives_way_to_a_quick_pan(self):
        """Calm parts are smoothed in full, and the zoom stays small."""
        times = np.arange(300) / 30
        shake = 5 * np.sin(times * 25)
        track = Track(tuple(times), tuple(shake + 900 / (1 + np.exp(-(times - 5) * 12))), tuple(shake))
        project, layer = self.clip(1, False)
        layer = layer.change(targets=(Target(1, track),), steady=Steady("smooth", 2.0), media_length=10.0, last=10.0)
        zoom = cover_zoom(layer.targets, layer.steady, W, H)
        self.assertTrue(1.0 < zoom <= 1.301, zoom)
        places = np.array([(pose_of(project, layer, t).picture @ (x, y, 1))[1] for t, x, y in
                           zip(track.times, track.x, track.y)]) / zoom
        self.assertLess(np.ptp(places[:75]), 1.0)
        self.assertLess(np.ptp(places[-75:]), 1.0)

    def test_frames_that_are_shown_longer(self):
        """In a faster project each frame stays a while, and so must its correction."""
        project, layer = self.clip(1, False, mode="lock", fill=False)
        project = project.change(rate=60.0)
        one, two, three = (pose_of(project, layer, n / 60).picture for n in (20, 21, 22))
        np.testing.assert_array_equal(one, two)
        self.assertGreater(abs(three - one).max(), 0.1)
        smooth = layer.change(flow=True)
        self.assertGreater(abs(pose_of(project, smooth, 21 / 60).picture - one).max(), 0.05)

    def test_following(self):
        project, clip = self.clip(2, True)
        project = project.with_layer(clip.change(x=40.0, scale_x=50.0, scale_y=50.0, rotation=20.0))
        info = read_info(picture_file())
        project, logo = project.add_layer(layer_from(info, project, 0.0).change(x=100.0, y=20.0))
        logo = attach(project, logo, Follow(clip.id, 1), 1.0)
        project = project.with_layer(logo)
        np.testing.assert_allclose(pose_of(project, logo, 1.0).frame[:2, 2], (W / 2 + 100, H / 2 + 20), atol=0.02)
        clip = project.layer(clip.id)
        offsets = []
        for number in (0, 30, 60):
            x, y, _ = pose_of(project, clip, number / 30).picture @ (*place_of(clip.targets[0], clip, number / 30), 1)
            offsets.append(pose_of(project, logo, number / 30).frame[:2, 2] - (x, y))
        np.testing.assert_allclose(offsets[0], offsets[2], atol=1e-6)
        # With turning, it is as if it were stuck to the clip.
        stuck = attach(project, logo, Follow(clip.id, 1, True, 1.0), 1.0)
        project = project.with_layer(stuck)

        def on_scene(number: int) -> complex:
            x, y, _ = np.linalg.inv(pose_of(project, clip, number / 30).picture) @ pose_of(
                project, stuck, number / 30).frame @ (30, -10, 1)
            form, shift = camera(number, True)
            return (complex(x, y) - shift) / form
        for number in (0, 45, 80):
            self.assertLess(abs(on_scene(number) - on_scene(30)), 0.05)
        free = attach(project, stuck, None, 2.0)
        np.testing.assert_allclose(pose_of(project.with_layer(free), free, 2.0).frame,
                                   pose_of(project, stuck, 2.0).frame, atol=0.05)

    def test_no_circles(self):
        project, clip = self.clip(1, False)
        project, other = project.add_layer(clip.change(follow=Follow(clip.id, 1)))
        self.assertFalse(may_follow(project, clip, other))
        self.assertFalse(may_follow(project, clip, clip))
        self.assertTrue(may_follow(project, other, clip))
        project = project.with_layer(project.layer(clip.id).change(follow=Follow(other.id, 1)))  # from a strange file
        pose_of(project, other, 1.0)

    def test_deleting_the_clip_leaves_the_follower_in_place(self):
        project, clip = self.clip(1, False)
        project, logo = project.add_layer(layer_from(read_info(picture_file()), project, 0.0))
        project = project.with_layer(attach(project, logo, Follow(clip.id, 1), 0.0))
        document = Document()
        document.now = lambda: 1.0
        document.reset(project)
        before = pose_of(project, project.layer(logo.id), 1.0).frame
        document.select([clip.id])
        document.delete_selected()
        self.assertIsNone(document.project.layer(logo.id).follow)
        np.testing.assert_allclose(pose_of(document.project, document.project.layer(logo.id), 1.0).frame, before, atol=0.02)
        document.undo()
        self.assertEqual(document.project, project)

    def test_files(self):
        project, clip = self.clip(2, True, mode="smooth", smooth=2.5, scale=True)
        project, logo = project.add_layer(layer_from(read_info(picture_file()), project, 0.0))
        project = project.with_layer(logo.change(follow=Follow(clip.id, 2, True, 0.5)))
        path = str(FOLDER / "tracked.vfxproj")
        save_project(project, path)
        loaded = load_project(path)
        again = loaded.layer(clip.id)
        self.assertEqual((again.steady, loaded.layer(logo.id).follow), (clip.steady, Follow(clip.id, 2, True, 0.5)))
        np.testing.assert_allclose(again.targets[1].track.arrays, clip.targets[1].track.arrays, atol=0.001)
        save_project(loaded, path)
        self.assertEqual(load_project(path), loaded)
        text = to_text(project, path)
        self.assertLess(text.count("\n"), 300)
        for old, new in (('"mode": "smooth"', '"mode": "x"'), ('"half": 12', '"half": -1'), ('"times": "0.0', '"times": "nan 0.0')):
            self.assertIn(old, text)
            (FOLDER / "bad.vfxproj").write_text(text.replace(old, new), "utf-8")
            with self.assertRaises(ProjectError):
                load_project(str(FOLDER / "bad.vfxproj"))


class Exports(unittest.TestCase):
    def render(self, project: Project, name: str) -> np.ndarray:
        from app.cache.store import DiskCache
        from app.engine.sound import Sounds
        sounds = Sounds(DiskCache())
        output, result = str(FOLDER / name), {}
        job = RenderJob(RenderRequest(project, sounds, output, format_by_key("mp4_h264"), 0, None, 0.25), ["libx264"])
        job.finished.connect(lambda path: result.update(done=path))
        job.failed.connect(lambda text: result.update(error=text))
        job.start()
        until(lambda: result, "the export", 60)
        sounds.close()
        self.assertIn("done", result, result)
        return frames_of(output, W, H)

    def test_it_really_stands_still(self):
        path = shaky(True)
        targets = [target(i, p, True) for i, p in enumerate(POINTS[:2], 1)]
        project = project_of(path, targets=tuple(targets))
        job = TrackJob(project.layers[0], targets, 0.0, (1,))
        job.start()
        job.join(30)
        tracked = tuple(Target(t.id, job.found[t.id], t.half, t.search) for t in targets)
        layer = project.layers[0].change(targets=tracked, steady=Steady("lock", scale=True, fill=False))
        self.assertIsNotNone(plain_layer(project))
        project = project.with_layer(layer)
        self.assertIsNone(plain_layer(project), "it can't be copied as it is")
        frames = self.render(project, "still.mp4")
        self.assertEqual(len(frames), FRAMES)
        for point in (POINTS[0], POINTS[2]):  # the last one was not tracked
            places = still(frames, point)
            self.assertLess(abs(places - places.mean()).mean(), 0.3)
            self.assertLess(abs(places - places.mean()).max(), 1.2)
        # Filled: no black anywhere at the edges
        filled = self.render(project.with_layer(layer.change(steady=Steady("lock", scale=True))), "filled.mp4")
        edges = np.concatenate([filled[:, 1].reshape(-1, 3), filled[:, -2].reshape(-1, 3), filled[:, :, 1].reshape(-1, 3),
                                filled[:, :, -2].reshape(-1, 3)]).max(-1)
        self.assertGreater(edges.min(), 25)


class Window(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        theme.apply()

    def setUp(self):
        self.window = w = MainWindow(Settings())
        w.controls.mute_button.setChecked(True)
        w.show()
        self.doc, self.video, self.tracking, self.controls = w.document, w.video, w.tracking, w.tracking_controls
        until(lambda: w.video.canvas.drawn > 0, "the window")
        self.clip = self.add(shaky(True))
        wait(150)

    def tearDown(self):
        self.window.files.forget_copy()
        self.doc.mark_saved()
        self.window.close()
        self.window.deleteLater()
        wait(20)

    def add(self, path: str) -> int:
        count = len(self.doc.project.layers)
        self.window.add_files([path], 0.0)
        until(lambda: len(self.doc.project.layers) > count, "adding")
        return self.doc.layer.id

    @property
    def layer(self) -> Layer:
        return self.doc.project.layer(self.clip)

    def on_screen(self, place: complex) -> QPointF:
        return self.video.to_screen(W / 2 + place.real, H / 2 + place.imag)

    def drop(self, point, number: int = 0):
        press(self.window, "T")
        self.assertTrue(self.tracking.placing)
        click(self.video._overlay, self.on_screen(truth(number, point, True)))
        self.assertFalse(self.tracking.placing)

    def track(self, button=None):
        (button or self.controls.track_button).click()
        self.assertIsNotNone(self.tracking.job)
        until(lambda: self.tracking.job is None, "tracking")

    def pick(self, box, data):
        index = [box.itemData(i) for i in range(box.count())].index(data)
        box.setCurrentIndex(index)
        box.activated.emit(index)

    def test_from_the_first_click_to_a_still_picture(self):
        w = self.window
        self.assertFalse(self.controls.steady_box.isEnabled())
        w.player.show_frame(1.0)
        for point in POINTS[:2]:
            self.drop(point, 30)
        self.assertEqual(len(self.layer.targets), 2)
        place = truth(30, POINTS[0], True)
        self.assertLess(abs(complex(self.layer.targets[0].track.x[0], self.layer.targets[0].track.y[0]) - place), 1.5)
        self.track()
        self.assertEqual([len(t.track.times) for t in self.layer.targets], [FRAMES, FRAMES])
        self.assertAlmostEqual(w.player.position, 1.0, 3, "back where it began")
        self.assertIn("Tracked", w.statusBar().currentMessage())
        # The box stays on the mark in every frame.
        w.player.show_frame(2.5)
        offset = complex(self.layer.targets[0].track.x[30], self.layer.targets[0].track.y[30]) - place
        middle = self.video.target_boxes(self.layer, self.layer.targets[0])[0]
        away = middle - self.on_screen(truth(75, POINTS[0], True) + offset)
        self.assertLess(away.manhattanLength(), 4)
        self.pick(self.controls.steady_box, "lock")
        self.controls.scale_check.click()
        self.assertEqual(self.layer.steady, Steady("lock", scale=True))
        places = []
        for number in (0, 25, 50, 75, 89):
            w.player.show_frame(number / 30)
            point = self.video.target_boxes(self.layer, self.layer.targets[0])[0]
            places.append(complex(point.x(), point.y()))
        self.assertLess(abs(np.array(places) - places[0]).max(), 1.5)
        self.assertRegex(self.controls.fill_check.text(), r"1\d\d %")
        self.pick(self.controls.steady_box, "smooth")
        self.assertTrue(self.controls.smooth_box.isVisible())
        self.controls.smooth_box.setValue(3)
        self.assertEqual(self.layer.steady.smooth, 3)
        for _ in range(5):
            press(w, "Ctrl+Z")
        self.assertEqual(self.layer.steady, Steady("lock", rotation=True) if self.layer.steady.mode else Steady())
        self.window.player.play()
        wait(400)
        self.window.player.pause()

    def test_dragging_a_target_from_the_button(self):
        data = QMimeData()
        data.setData("application/x-videoplayer-target", QByteArray(b"1"))
        place = self.on_screen(complex(50, 20))
        self.video._overlay.dropEvent(QDropEvent(place, Qt.CopyAction, data, Qt.LeftButton, Qt.NoModifier))
        track = self.layer.targets[0].track
        self.assertLess(abs(complex(track.x[0], track.y[0]) - complex(50, 20)), 1)

    def test_press_and_hold_finds_the_exact_place(self):
        press(self.window, "T")
        start = self.on_screen(complex(0, 0))
        drag(self.video._overlay, start, start + QPointF(40, 30), release=False)
        self.assertIsNotNone(self.video._lens)
        wait(30)
        drag(self.video._overlay, start, start)  # lets go
        self.assertIsNone(self.video._lens)
        self.assertEqual(len(self.layer.targets), 1)
        press(self.window, "Ctrl+Z")
        self.assertEqual(self.layer.targets, (), "one step")

    def test_moving_resizing_and_deleting_targets(self):
        self.drop((0, 0))
        overlay, unit = self.video._overlay, self.video.canvas.picture_rect().width() / W
        middle, inner, outer = self.video.target_boxes(self.layer, self.layer.targets[0])
        old = self.layer.targets[0]
        drag(overlay, outer.at(2), outer.at(2) + QPointF(20, 20) * unit)
        self.assertAlmostEqual(self.layer.targets[0].search, old.search + 20, delta=1.5)
        drag(overlay, inner.at(2), inner.at(2) + QPointF(6, 6) * unit)
        self.assertAlmostEqual(self.layer.targets[0].half, old.half + 6, delta=1.5)
        drag(overlay, middle, middle + QPointF(30, -20) * unit)
        self.assertAlmostEqual(self.layer.targets[0].track.x[0] - old.track.x[0], 30, delta=1)
        self.assertEqual((self.layer.x, self.layer.y), (0, 0), "the clip itself stays")
        self.assertEqual(self.tracking.selected, 1)
        other = QWidget()  # even with another window in front, the clip is safe
        other.show()
        other.activateWindow()
        until(lambda: not self.video._overlay.hasFocus(), "the other window")
        press(self.window, "Del")
        other.close()
        self.assertEqual((len(self.doc.project.layers), self.layer.targets), (1, ()))

    def test_correcting_one_place(self):
        self.drop(POINTS[0])
        self.track(self.controls.forward_button)
        before = self.layer.targets[0].track
        self.window.player.show_frame(1.0)
        middle = self.video.target_boxes(self.layer, self.layer.targets[0])[0]
        drag(self.video._overlay, middle, middle + QPointF(25, 0))
        after = self.layer.targets[0].track
        self.assertEqual(len(after.times), len(before.times))
        self.assertEqual([i for i in range(FRAMES) if after.x[i] != before.x[i]], [30])

    def test_new_targets_are_tracked_too(self):
        self.drop(POINTS[0])
        self.drop(POINTS[1])
        self.tracking.select(1)
        self.track()
        self.assertTrue(all(target.tracked for target in self.layer.targets))

    def test_stop_and_escape(self):
        press(self.window, "T")
        QTest.keyClick(self.video._overlay, Qt.Key_Escape)
        self.assertFalse(self.tracking.placing)
        self.drop(POINTS[0])
        self.controls.track_button.click()
        self.controls.track_button.click()
        until(lambda: self.tracking.job is None, "stopping")
        self.controls.track_button.click()
        self.doc.delete_selected()
        until(lambda: self.tracking.job is None, "stopping without the clip")
        self.assertEqual(self.doc.project.layers, ())

    def test_lost_target_tells_where(self):
        path = str(FOLDER / "covered2.mp4")
        ffmpeg("-i", shaky(True), "-vf", "drawbox=0:0:640:360:gray:fill:enable='gte(t,1.49)'", "-c:v", "libx264", path)
        self.clip = self.add(path)
        self.drop(POINTS[0])
        self.track()
        self.assertIn("lost at 00:00:01.500", self.window.statusBar().currentMessage())
        self.assertAlmostEqual(self.window.player.position, 1.5, 2)

    def test_text_follows_a_target(self):
        self.drop(POINTS[0])
        self.drop(POINTS[1])
        self.track()
        self.window.player.show_frame(0.0)
        self.window.add_text()
        text = self.doc.layer.id
        before = self.video.point_on(self.doc.layer, 0, 0)
        self.assertFalse(self.controls.track_button.isEnabled())
        self.pick(self.controls.follow_box, (self.clip, 1))
        self.assertLess((self.video.point_on(self.doc.layer, 0, 0) - before).manhattanLength(), 0.5, "it doesn't jump")
        self.window.player.show_frame(1.2)
        moved = self.video.point_on(self.doc.layer, 0, 0) - before
        unit = self.video.canvas.picture_rect().width() / W
        wanted = (truth(36, POINTS[0], True) - truth(0, POINTS[0], True)) * unit
        self.assertLess(abs(complex(moved.x(), moved.y()) - wanted), 2)
        self.controls.turn_check.click()
        self.assertTrue(self.doc.layer.follow.turn)
        # It can still be dragged, by the distance of the mouse.
        place = self.video.point_on(self.doc.layer, 0, 0)
        drag(self.video._overlay, place, place + QPointF(60, 40))
        away = self.video.point_on(self.doc.project.layer(text), 0, 0) - place
        self.assertLess((away - QPointF(60, 40)).manhattanLength(), 13)  # it may stick to the middle
        with mock.patch.object(QMessageBox, "exec", return_value=QMessageBox.Discard):
            self.doc.select([self.clip])
            self.doc.delete_selected()
        self.assertIsNone(self.doc.project.layer(text).follow)

    def test_export_button_stays_in_sight(self):
        self.drop(POINTS[0])
        button = self.window.controls.export_button
        self.assertFalse(button.visibleRegion().isEmpty())


def tearDownModule():
    clean_up()


if __name__ == "__main__":
    unittest.main()
