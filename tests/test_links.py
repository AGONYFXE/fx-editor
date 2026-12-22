"""Layers that take over the position, size and keyframes of another one."""
import dataclasses
import unittest

from tests.editor import FOLDER, clean_up, counter, frames_of, press, until, wait

import numpy as np
from PySide6.QtGui import QAction

from app.cache.store import DiskCache
from app.effects.model import Key
from app.engine.sound import Sounds
from app.export.formats import format_by_key
from app.export.render import RenderJob, RenderRequest, in_use, plain_layer
from app.player.media import read_info
from app.project.channels import channels
from app.project.clips import adapt_project, layer_from, text_layer
from app.project.document import Document
from app.project.files import ProjectError, load_project, save_project
from app.project.links import chain_of, may_link
from app.project.model import Follow, Layer, Link, Project, Target, Track
from app.project.motion import may_follow, pose_of, shown
from app.project.ties import change_link, kept, link_to, same_place, unlinked
from app.settings.store import Settings
from app.timeline.speed import Keyframe
from app.ui.main_window import MainWindow

MOVES = (("x", (Key(1.0, 0.0), Key(3.0, 400.0, "ease", (0.3, 0.0, 0.5, 1.2)))), ("scale_x", (Key(1.0, 50.0), Key(3.0, 100.0))),
         ("scale_y", (Key(1.0, 50.0), Key(3.0, 100.0))), ("rotation", (Key(1.5, 0.0), Key(2.5, 90.0))))


def tearDownModule():
    clean_up()


def clip(number, **values):
    return Layer(**{"id": number, "kind": "video", "name": f"{number}.mp4", "path": f"C:/{number}.mp4", "last": 6.0,
                    "media_length": 10.0, "rate": 30.0, "width": 1920, "height": 1080, **values})


def project_of(*layers):
    return Project(layers=layers, next_id=max(layer.id for layer in layers) + 1)


LEADER = clip(1, start=1.0, moves=MOVES, y=33.0)


class Links(unittest.TestCase):
    def same_place(self, project, one, two, times, atol=1e-6):
        for seconds in times:
            poses = [pose_of(project, project.layer(i), seconds).frame for i in (one, two)]
            np.testing.assert_allclose(poses[0], poses[1], atol=atol, err_msg=str(seconds))

    def linked(self, follower, leader=LEADER, **values):
        project = project_of(leader, follower)
        follower = follower.change(link=dataclasses.replace(link_to(project, follower, leader, 2.0).link, rest=(), **values))
        return project.with_layer(follower), follower

    def test_same_place_at_every_moment(self):
        # Also with another speed, another beginning and keyframes of its own
        for follower in (clip(2), clip(2, start=2.0, first=3.0, speed=0.5), clip(2, moves=MOVES[:1], x=77.0)):
            project, _ = self.linked(follower)
            self.same_place(project, 1, 2, np.linspace(2, 6, 41))
        changed = project.with_layer(LEADER.change(y=-200.0))  # it is live
        self.same_place(changed, 1, 2, (2.0, 3.3))

    def test_other_file_sizes(self):
        project, small = self.linked(clip(2, width=1280, height=720))
        now = shown(project, small, 4.0)
        self.assertAlmostEqual(now.scale_x, shown(project, LEADER, 4.0).scale_x * 1.5)
        project, small = self.linked(clip(2, width=1280, height=720), fit=False)
        self.assertAlmostEqual(shown(project, small, 4.0).scale_x, shown(project, LEADER, 4.0).scale_x)
        project, word = self.linked(text_layer(Project(), 1.0).change(id=2))
        self.assertFalse(word.link.fit)

    def test_only_the_chosen_parts(self):
        project, two = self.linked(clip(2, x=5.0, opacity=40.0, crop_left=10.0), place=False, crop=True, turn=False)
        now = shown(project, two, 4.0)
        self.assertEqual((now.x, now.opacity, now.crop_left, now.rotation), (5.0, 40.0, 0.0, 0.0))
        self.assertEqual(set(two.linked_names), {"scale_x", "scale_y", "crop_left", "crop_right", "crop_top", "crop_bottom"})

    def test_one_after_the_other(self):
        project, two = self.linked(clip(2, start=7.0))
        self.assertTrue(two.link.own_time)
        for seconds in np.linspace(0, 5.9, 20):
            np.testing.assert_allclose(pose_of(project, two, 7 + seconds).frame, pose_of(project, LEADER, 1 + seconds).frame, atol=1e-6)
        left, right = two.split(9.0, 3)
        for half, seconds in ((left, 8.0), (right, 9.5), (right, 12.0)):
            np.testing.assert_allclose(pose_of(project, half, seconds).frame, pose_of(project, two, seconds).frame, atol=1e-6)

    def test_chains_and_circles(self):
        project, two = self.linked(clip(2))
        three = clip(3, link=dataclasses.replace(two.link, layer=2))
        project, _ = project.change(next_id=3).add_layer(three)
        self.same_place(project, 1, 3, (2.0, 3.0, 4.0))
        one, three = project.layer(1), project.layer(3)
        self.assertFalse(may_link(project, one, three))
        self.assertFalse(may_link(project, one, one))
        self.assertFalse(may_follow(project, one, three))
        self.assertFalse(may_link(project, three, clip(9, kind="audio")))
        # A damaged file could have a circle anyway
        round_ = project.with_layer(one.change(link=Link(3)))
        self.assertTrue(np.isfinite(pose_of(round_, round_.layer(2), 3.0).frame).all())
        self.assertTrue(np.isfinite(pose_of(round_, kept(round_, round_.layer(2), 3.0), 3.0).frame).all())

    def test_a_leader_that_follows_a_target(self):
        target = Target(1, Track((0.0, 5.0, 10.0), (0.0, 300.0, 0.0), (0.0, -100.0, 50.0)))
        seen = clip(5, targets=(target,))
        leader = LEADER.change(follow=Follow(5, 1))
        project, _ = self.linked(clip(2))
        project = project.with_layer(leader).change(layers=(leader, project.layer(2), seen))
        self.same_place(project, 1, 2, np.linspace(2, 6, 9))
        self.assertFalse(may_follow(project, seen, project.layer(2)))
        free = project.with_layer(kept(project, project.layer(2), 3.0))
        self.same_place(free, 1, 2, np.linspace(2, 6, 9))

    def test_unlinking_moves_nothing(self):
        for follower, values in ((clip(2, start=2.0, first=3.0), {}), (clip(2, start=0.5, speed=2.0, width=1280, height=720), {}),
                                 (clip(2, start=7.0), {}), (clip(2), {"own_time": True}), (clip(2, start=1.0, first=0.2), {})):
            with self.subTest(start=follower.start, speed=follower.speed, **values):
                project, two = self.linked(follower, **values)
                free = kept(project, two, 3.0)
                self.assertIsNone(free.link)
                self.assertEqual({name for name, _ in free.moves}, {name for name, _ in MOVES})
                self.assertEqual(free.move_keys("x")[1].bend, MOVES[0][1][1].bend)
                for seconds in np.linspace(two.start, two.end - 0.01, 37):
                    np.testing.assert_allclose(pose_of(project, free, seconds).frame, pose_of(project, two, seconds).frame, atol=1e-5)
        # With speed ramps the keyframes themselves stay exact
        ramp = (Keyframe(0.0, 0.5), Keyframe(5.0, 2.0))
        project, two = self.linked(clip(2, start=1.0, ramp=True, keys=ramp), leader=LEADER.change(ramp=True, keys=ramp[::1]))
        free = kept(project, two, 3.0)
        for key in free.move_keys("x"):
            seconds = free.time_of(key.time)
            self.assertAlmostEqual(shown(project, free, seconds).x, shown(project, two, seconds).x, 3)

    def test_deleting_the_leader(self):
        project, two = self.linked(clip(2))
        document = Document()
        document.reset(project)
        before = [pose_of(project, two, t).frame for t in (2.0, 3.0, 4.5)]
        document.select((1,))
        document.delete_selected()
        left = document.project.layer(2)
        self.assertIsNone(left.link)
        for t, frame in zip((2.0, 3.0, 4.5), before):
            np.testing.assert_allclose(pose_of(document.project, left, t).frame, frame, atol=1e-6)
        document.undo()
        self.assertEqual(document.project.layer(2), two)

    def test_graph_and_export_know_it(self):
        project, two = self.linked(clip(2, moves=MOVES, opacity=0.0), opacity=True)
        self.assertEqual([one.id for one in channels(two)], [("speed",)])
        self.assertIn(two, in_use(project))
        plain = clip(1, width=1920, height=1080, last=10.0)
        self.assertIsNotNone(plain_layer(project_of(plain)))
        self.assertIsNone(plain_layer(project_of(plain.change(link=Link(2)), clip(2, visible=False))))

    def test_files(self):
        project, two = self.linked(clip(2, start=7.0), crop=True)
        file = FOLDER / "links.vfxproj"
        save_project(project, str(file))
        self.assertEqual(load_project(str(file)), project)
        text = file.read_text("utf-8")
        file.write_text(text.replace('"own_time": true', '"own_time": 3'), "utf-8")
        with self.assertRaises(ProjectError):
            load_project(str(file))
        # From before there were links
        save_project(project_of(LEADER), str(file))
        file.write_text(file.read_text("utf-8").replace('"link": null,', ""), "utf-8")
        self.assertEqual(load_project(str(file)).layers[0], LEADER)


class Free(unittest.TestCase):
    """Moving along, with a place and keyframes of its own."""

    def setUp(self):
        self.word = text_layer(Project(), 1.0).change(id=2, last=5.0, width=400, height=100, x=300.0, y=-150.0, scale_x=80.0, scale_y=80.0)
        self.project = project_of(LEADER, self.word)

    def frame(self, project, number, seconds):
        return pose_of(project, project.layer(number), seconds).frame

    def test_text_keeps_its_place_and_gets_the_zoom(self):
        linked = link_to(self.project, self.word, LEADER, 3.0)
        self.assertEqual([getattr(linked, n) for n in ("x", "y", "scale_x", "rotation")], [300.0, -150.0, 80.0, 0.0])
        self.assertEqual(linked.linked_names, ())
        project = self.project.with_layer(linked.change(x=350.0))  # dragged afterward
        np.testing.assert_allclose(self.frame(project, 2, 3.0)[:2, 2], (960 + 350, 540 - 150), atol=1e-6)
        seen = [np.linalg.inv(self.frame(project, 1, t)) @ self.frame(project, 2, t) for t in np.linspace(1.5, 5.5, 9)]
        for one in seen[1:]:  # as if it were glued to the clip
            np.testing.assert_allclose(one, seen[0], atol=1e-6)
        size = [np.hypot(*self.frame(project, 2, t)[:2, 0]) for t in (2.0, 4.0)]
        self.assertAlmostEqual(size[1] / size[0], 2.0)

    def test_without_position(self):
        linked = link_to(self.project, self.word, LEADER, 3.0)
        linked = change_link(self.project, linked, 3.0, place=False)
        project = self.project.with_layer(linked)
        for t in (2.0, 3.0, 4.0):
            np.testing.assert_allclose(self.frame(project, 2, t)[:2, 2], (1260, 390), atol=0.01)
        self.assertAlmostEqual(np.hypot(*self.frame(project, 2, 4.0)[:2, 0]) / np.hypot(*self.frame(project, 2, 2.0)[:2, 0]), 2.0)

    def test_own_keyframes_go_on_top(self):
        own = self.word.change(moves=(("x", (Key(0.0, 0.0), Key(4.0, 400.0))),))
        linked = link_to(self.project, own, LEADER, 3.0)
        self.assertEqual(linked.moves, own.moves)
        project = self.project.with_layer(linked)
        base = self.project.with_layer(link_to(self.project, own.change(moves=(), x=0.0), LEADER, 3.0))
        for t in (2.0, 3.0, 4.5):
            along = np.linalg.inv(self.frame(base, 2, t)) @ self.frame(project, 2, t)
            self.assertAlmostEqual(along[0, 2] * 0.8, own.at(t).x, 4)

    def test_every_change_leaves_it_where_it_is(self):
        chained = clip(3, width=1280, height=720, x=-200.0, rotation=15.0, scale_x=-40.0, scale_y=40.0)
        for seconds in (1.0, 2.7, 4.2):
            project = self.project.with_layer(link_to(self.project, self.word, LEADER, seconds)).change(layers=(
                LEADER, link_to(self.project, self.word, LEADER, seconds), chained))
            project = project.with_layer(link_to(project, chained, project.layer(2), seconds))
            np.testing.assert_allclose(self.frame(project, 3, seconds), pose_of(project, chained, seconds).frame, atol=0.01)
            for values in ({"size": False}, {"turn": False}, {"place": False}, {"free": False, "size": False}, {"own_time": True}):
                at = seconds + 0.6
                before = self.frame(project, 3, at)
                if values.get("free") is False:
                    continue
                changed = project.with_layer(change_link(project, project.layer(3), at, **values))
                np.testing.assert_allclose(self.frame(changed, 3, at), before, atol=0.1, err_msg=str(values))
            away = project.with_layer(unlinked(project, project.layer(3), seconds + 1))
            np.testing.assert_allclose(self.frame(away, 3, seconds + 1), self.frame(project, 3, seconds + 1), atol=0.1)

    def test_same_place_and_locking(self):
        small = clip(3, width=1280, height=720)
        project = self.project.change(layers=(*self.project.layers, small))
        linked = link_to(project, small, LEADER, 2.5)
        project = project.with_layer(same_place(project, linked, 2.5))
        for t in (2.0, 3.0, 4.0):
            got, want = self.frame(project, 3, t), self.frame(project, 1, t)
            np.testing.assert_allclose(got[:2, 2], want[:2, 2], atol=0.02)
            np.testing.assert_allclose(got[:2, :2], want[:2, :2] * 1.5, atol=1e-3)
        locked = project.with_layer(change_link(project, project.layer(3).change(x=999.0), 3.0, free=False))
        np.testing.assert_allclose(self.frame(locked, 3, 3.5), self.frame(project, 3, 3.5), atol=0.02)
        free = locked.with_layer(change_link(locked, locked.layer(3), 3.0, free=True))
        np.testing.assert_allclose(self.frame(free, 3, 3.5), self.frame(project, 3, 3.5), atol=0.1)

    def test_a_leader_that_begins_with_no_size(self):
        leader = LEADER.change(moves=(("scale_x", (Key(0.0, 0.0), Key(2.0, 100.0))), ("scale_y", (Key(0.0, 0.0), Key(2.0, 100.0)))))
        project = self.project.with_layer(leader)
        project = project.with_layer(link_to(project, self.word, leader, 1.0))
        self.assertTrue(np.isfinite(self.frame(project, 2, 2.0)).all())
        self.assertAlmostEqual(np.hypot(*self.frame(project, 2, 4.0)[:2, 0]), 0.8, 3)  # its own size when the leader has 100 %

    def test_keeping_the_movement(self):
        linked = link_to(self.project, self.word, LEADER, 3.0)
        third = clip(3, start=1.0, last=4.0, x=100.0)
        project = self.project.with_layer(linked).change(layers=(LEADER, linked, third))
        project = project.with_layer(link_to(project, third, linked, 2.0))
        free = kept(project, project.layer(3), 2.0)
        self.assertIsNone(free.link)
        self.assertLess(max(len(keys) for _, keys in free.moves), 60)
        for t in np.linspace(1.0, 4.9, 30):
            got, want = pose_of(project, free, t).frame, self.frame(project, 3, t)
            np.testing.assert_allclose(got[:2, 2], want[:2, 2], atol=0.3)
            np.testing.assert_allclose(got[:2, :2], want[:2, :2], atol=3e-3)
        # Deleting the one in the middle does the same
        document = Document()
        document.reset(project)
        document.select((2,))
        document.delete_selected()
        np.testing.assert_allclose(self.frame(document.project, 3, 4.0), self.frame(project, 3, 4.0), atol=0.3)
        # Behind one that stands still, its own keyframes are enough
        still = project_of(clip(1, x=50.0), self.word.change(moves=(("y", (Key(0.0, 0.0), Key(3.0, 90.0))),)))
        still = still.with_layer(link_to(still, still.layer(2), still.layer(1), 2.0))
        self.assertEqual(kept(still, still.layer(2), 2.0).moves, self.word.change(moves=still.layer(2).moves).moves)

    def test_split_files_and_project_size(self):
        linked = link_to(self.project, self.word, LEADER, 3.0)
        project = self.project.with_layer(linked)
        for half, t in zip(linked.split(3.0, 9), (2.0, 4.0)):
            np.testing.assert_allclose(pose_of(project, half, t).frame, self.frame(project, 2, t), atol=1e-9)
        file = FOLDER / "free.vfxproj"
        save_project(project, str(file))
        self.assertEqual(load_project(str(file)), project)
        larger = project.with_size(3840, 2160)
        np.testing.assert_allclose(self.frame(larger, 2, 4.0)[:2, 2] - (960, 540), self.frame(project, 2, 4.0)[:2, 2], atol=1e-6)
        damaged = linked.change(link=dataclasses.replace(linked.link, rest=(0.0,) * 6))
        save_project(project.with_layer(damaged), str(file))
        with self.assertRaises(ProjectError):
            load_project(str(file))


class Exported(unittest.TestCase):
    def test_an_export_shows_the_same_place(self):
        info = read_info(counter("link.mp4", 60))
        project = adapt_project(Project(), info)
        size = (Key(0.0, 20.0), Key(2.0, 50.0))
        leader = layer_from(info, project, 0.0).change(
            visible=False, moves=(("x", (Key(0.0, -200.0), Key(2.0, 200.0))), ("scale_x", size), ("scale_y", size)))
        project, leader = project.add_layer(leader)
        project, two = project.add_layer(layer_from(info, project, 0.0))
        project = project.with_layer(same_place(project, link_to(project, two, leader, 0.0), 0.0))
        done, sounds, output = [], Sounds(DiskCache()), str(FOLDER / "linked.mp4")
        job = RenderJob(RenderRequest(project, sounds, output, format_by_key("mp4_h264"), 0, None, 0.25), ["libx264"])
        job.finished.connect(lambda _: done.append(True))
        job.failed.connect(done.append)
        job.start()
        until(lambda: done, "the export", 40)
        sounds.close()
        self.assertEqual(done, [True])
        frames = frames_of(output, info.width, info.height)
        for number in (5, 30, 55):
            columns = np.flatnonzero((frames[number].max(-1) > 35).mean(0) > 0.05)
            now = leader.at(number / 30)
            middle, wide = info.width / 2 + now.x, info.width * now.scale_x / 100
            self.assertAlmostEqual(columns[0], middle - wide / 2, delta=4)
            self.assertAlmostEqual(columns[-1], middle + wide / 2, delta=4)


class Window(unittest.TestCase):
    def setUp(self):
        self.window = MainWindow(Settings())
        self.window.controls.mute_button.setChecked(True)
        self.window.show()
        self.doc, self.inspector = self.window.document, self.window.inspector
        until(lambda: self.window.video.canvas.drawn > 0, "the window")
        info = read_info(counter("window.mp4", 90))
        project = adapt_project(Project(), info)
        for _ in range(3):
            project, _ = project.add_layer(layer_from(info, project, 0.0))
        self.doc.edit("x", project.with_layer(project.layer(2).change(
            moves=(("x", (Key(0.0, 0.0), Key(2.0, 200.0))),))), (1,))
        wait(60)

    def tearDown(self):
        self.window.files.forget_copy()
        self.doc.mark_saved()
        self.window.close()
        self.window.deleteLater()
        wait(20)

    def action(self, text):
        next(action for action in self.window.findChildren(QAction) if action.text() == text).trigger()

    def test_menu(self):
        said = []
        self.inspector.links.notice.connect(said.append)
        self.action("L&ink Selected Clips")
        self.assertIn("Ctrl", said[-1])
        self.doc.select((1, 2, 3))
        self.action("Link Selected Clips in the Same &Place")  # 2 has the keyframes
        self.assertEqual([layer.link and layer.link.layer for layer in (self.doc.project.layer(i) for i in (1, 2, 3))], [2, None, 2])
        self.window.player.show_frame(1.0)
        wait(60)
        poses = [item.pose.frame[0, 2] for item in self.window.player.items()]
        self.assertEqual(len(poses), 3)
        self.assertLess(max(poses) - min(poses), 1e-6)
        self.action("Unlink and Keep the &Movement")
        self.assertEqual([len(layer.move_keys("x")) for layer in self.doc.project.layers], [3, 2, 3])  # with the ends of the clip
        press(self.window, "Ctrl+Z")
        press(self.window, "Ctrl+Z")
        self.assertFalse(any(layer.link for layer in self.doc.project.layers))
        self.doc.select((3,))
        menu = self.window._link_menu
        menu.aboutToShow.emit()
        self.assertEqual([action.text() for action in menu.actions()], ["2: window.mp4", "3: window.mp4"])
        menu.actions()[0].trigger()
        self.assertEqual(self.doc.layer.link.layer, 2)

    def test_inspector(self):
        section, boxes = self.inspector.linking, self.inspector._boxes
        self.assertFalse(section.parts["place"].isVisible())
        index = section.leader_box.findData(2)
        section.leader_box.setCurrentIndex(index)
        section.leader_box.activated.emit(index)
        self.assertTrue(section.parts["place"].isVisible())
        self.assertFalse(section.fit_check.isVisible())
        self.assertTrue(boxes["x"].isEnabled() and section.place_button.isVisible())
        leader = self.doc.project.layer(2)
        self.doc.change_layers("x", lambda layer: layer.change(scale_x=50.0, scale_y=50.0), layers=[leader])
        self.assertIn("320 x 180", self.inspector.facts.text())
        self.assertEqual(boxes["scale_x"].value(), 100.0)
        press(self.window, "Ctrl+Z")
        section.kind_box.activated.emit(1)
        self.assertFalse(self.doc.layer.link.rest or section.place_button.isVisible())
        self.assertFalse(boxes["x"].isEnabled() or self.inspector.animated["x"].watch.isEnabled())
        self.assertTrue(boxes["opacity"].isEnabled())
        for seconds, value in ((0.0, 0.0), (1.0, 100.0)):
            self.window.player.show_frame(seconds)
            self.assertAlmostEqual(boxes["x"].value(), value, 1)
        before = self.doc.project
        self.inspector.place("center")
        self.assertEqual(self.doc.project, before)
        section.parts["place"].click()
        self.assertFalse(self.doc.layer.link.place)
        self.assertTrue(boxes["x"].isEnabled())
        section.parts["place"].click()
        section.leader_box.activated.emit(0)
        self.assertIsNone(self.doc.layer.link)
        self.assertTrue(boxes["x"].isEnabled())

    def test_dragging_in_the_preview(self):
        from PySide6.QtCore import QPointF
        from tests.editor import drag
        self.doc.select((1,))
        self.inspector.links.link(self.doc.project.layer(2), [self.doc.layer])
        video, before, said = self.window.video, self.doc.project, []
        self.window.tracking.notice.connect(said.append)
        middle = video.canvas.picture_rect().center()
        self.doc.change_layers("x", lambda layer: layer.change(visible=False), layers=[self.doc.project.layer(i) for i in (2, 3)])
        self.inspector.links.change("x", free=False)
        before = self.doc.project
        drag(video._overlay, middle, middle + QPointF(60, 20))
        self.assertEqual(self.doc.project, before)
        self.assertTrue(said and "linked" in said[-1])
        self.inspector.links.change("x", free=True)
        before = pose_of(self.doc.project, self.doc.layer, 0.0).frame
        middle = video._overlay.rect().center() if not video.canvas.picture_rect().contains(middle) else middle
        drag(video._overlay, middle, middle + QPointF(60, 20))
        moved = pose_of(self.doc.project, self.doc.layer, 0.0).frame - before
        scale = self.doc.project.width / video.canvas.picture_rect().width()
        self.assertAlmostEqual(moved[0, 2], 60 * scale, delta=8 * scale)  # it can stick to the middle

    def test_dragging_the_link_icon(self):
        from PySide6.QtCore import QPointF
        from tests.editor import drag
        from app.ui.layer_timeline import HEADER, LINES, ROW
        timeline, x = self.window.timeline, HEADER - LINES - 10
        ids = [layer.id for layer in self.doc.project.layers]
        for one, two in ((0, 1), (1, 2)):
            drag(timeline, QPointF(x, ROW * (one + 0.5)), QPointF(x - 60, ROW * (two + 0.5)))
        self.assertEqual([one.id for one in chain_of(self.doc.project, self.doc.project.layer(ids[0]))], ids)
        self.doc.select((ids[0],))
        wait(30)
        self.assertIn("Chain", self.inspector.linking.chain.text())
        self.assertTrue(self.inspector.linking.chain.isVisible())
        self.doc.select((ids[1],))
        self.assertTrue(self.inspector.linking.followers.isVisible())
        before = self.doc.project
        drag(timeline, QPointF(x, ROW * 2.5), QPointF(x, ROW * 0.5))  # a circle
        self.assertEqual(self.doc.project, before)


if __name__ == "__main__":
    unittest.main()
