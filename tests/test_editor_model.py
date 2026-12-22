"""Layers, undo and project files. Nothing here opens a window."""
import json
import os
import shutil
import unittest

from tests.editor import FOLDER

import numpy as np

from app.common.dependencies import missing_dependencies
from app.common.timefmt import format_time, parse_time
from app.engine.stills import load_fonts, text_size
from app.export.render import flow_needed, plain_layer
from app.player.media import MediaInfo, usual_rate
from app.effects.model import Key, shaped
from app.project.channels import channels, keys_of, with_keys
from app.project.clips import adapt_project, layer_from, text_layer
from app.project.document import Document
from app.project.files import ProjectError, load_project, missing_files, replace_file, save_project
from app.project.model import Layer, Project
from app.timeline.speed import Keyframe
from app.timeline.speed_state import SpeedState

RAMP = (Keyframe(1.0, 1.0), Keyframe(3.0, 0.25), Keyframe(5.0, 4.0, False), Keyframe(7.0, 1.0))


def video(**values) -> Layer:
    return Layer(**{**dict(id=1, kind="video", name="a.mp4", path="C:/a.mp4", start=2.0, first=1.0, last=6.0,
                           media_length=10.0, width=1920, height=1080, rate=30.0, has_sound=True), **values})


def project_with(*layers: Layer, **values) -> Project:
    project = Project(**values)
    for layer in reversed(layers):
        project, _ = project.add_layer(layer)
    return project


class Layers(unittest.TestCase):
    def test_trimming_leaves_the_footage_in_place(self):
        for layer in (video(), video(speed=0.5), video(ramp=True, keys=RAMP)):
            place = layer.start + layer.length * 0.6
            shown = layer.source_at(place)
            cut = layer.trim_start(layer.start + layer.length * 0.3, 1 / 30).trim_end(layer.start + layer.length * 0.8, 1 / 30)
            self.assertAlmostEqual(cut.source_at(place), shown, 4)
            self.assertAlmostEqual(cut.start, layer.start + layer.length * 0.3, 6)
            self.assertAlmostEqual(cut.end, layer.start + layer.length * 0.8, 3)
            back = cut.trim_end(1e9, 1 / 30).trim_start(0, 1 / 30)
            self.assertAlmostEqual(back.last, 10, 3)

    def test_trimming_stops_at_the_ends_of_the_file(self):
        layer = video(start=5.0)
        self.assertAlmostEqual(layer.trim_start(0, 1 / 30).first, 0)
        self.assertAlmostEqual(layer.trim_start(0, 1 / 30).start, 4)
        self.assertAlmostEqual(layer.trim_end(100, 1 / 30).last, 10)
        self.assertAlmostEqual(layer.trim_start(100, 1 / 30).length, 1 / 30, 5)
        still = Layer(1, "image", "b.png", start=1)
        self.assertEqual(still.trim_end(100, 1 / 30).end, 100)

    def test_slipping_keeps_the_edges(self):
        layer = video()
        slipped = layer.slip(-1.0)
        self.assertEqual((slipped.start, round(slipped.end, 6)), (2.0, 7.0))
        self.assertAlmostEqual(slipped.first, 2.0)
        self.assertAlmostEqual(layer.slip(50).first, 0, 6)  # no further than the file goes
        self.assertAlmostEqual(layer.slip(-50).last, 10, 6)

    def test_splitting_changes_nothing_in_how_it_plays(self):
        layer = video(ramp=True, keys=RAMP)
        at = layer.start + layer.length * 0.45
        left, right = layer.split(at, 2)
        self.assertAlmostEqual(left.end, right.start, 6)
        self.assertAlmostEqual(right.end, layer.end, 3)
        for part in np.linspace(0.01, 0.99, 25):
            seconds = layer.start + layer.length * part
            half = left if seconds < at else right
            self.assertAlmostEqual(half.source_at(seconds), layer.source_at(seconds), 3)

    def test_first_file_decides_the_project(self):
        info = MediaInfo("C:/x.mp4", "video", 12.0, 2560, 1440, 59.9401, "H264", "AAC")
        project = adapt_project(Project(), info)
        self.assertEqual((project.width, project.height, project.rate), (2560, 1440, 59.94))
        project, _ = project.add_layer(layer_from(info, project, 0))
        self.assertEqual(project.layers[0].scale_x, 100)
        small = MediaInfo("C:/y.mp4", "video", 5.0, 1280, 720, 30.0, "H264")
        self.assertEqual(adapt_project(project, small), project)
        self.assertEqual(layer_from(small, project, 0).scale_x, 200)  # fills the picture
        logo = MediaInfo("C:/z.png", "image", width=400, height=400)
        self.assertEqual(layer_from(logo, project, 1).scale_x, 100)  # but a logo stays as it is
        photo = MediaInfo("C:/p.jpg", "image", width=6001, height=4001)
        self.assertEqual(adapt_project(Project(), photo).width, 3840)
        self.assertEqual(adapt_project(Project(), MediaInfo("C:/s.mp3", "audio", 5)), Project())
        self.assertEqual(usual_rate(30000 / 1001), 29.97)

    def test_when_the_original_file_can_be_used(self):
        info = MediaInfo("C:/x.mp4", "video", 10.0, 1920, 1080, 30.0, "H264", "AAC")
        base = adapt_project(Project(), info)
        project, layer = base.add_layer(layer_from(info, base, 0))
        self.assertIsNotNone(plain_layer(project))
        self.assertIsNotNone(plain_layer(project.with_layer(layer.change(first=2.0, last=5.0, speed=0.5))))
        for change in ({"x": 5.0}, {"start": 1.0}, {"blend": "screen"}, {"opacity": 50.0}, {"crop_top": 4.0},
                       {"volume": 50.0}, {"audible": False}, {"rotation": 90.0}):
            self.assertIsNone(plain_layer(project.with_layer(layer.change(**change))), change)
        self.assertIsNone(plain_layer(project.change(rate=60.0)))
        self.assertIsNotNone(plain_layer(project.change(rate=60.0).with_layer(layer.change(flow=True))))
        self.assertIsNone(plain_layer(project.add_layer(text_layer(project, 1))[0]))
        self.assertFalse(flow_needed(layer.change(flow=True), project.change(rate=24.0)))

    def test_times(self):
        self.assertEqual(format_time(75.9), "00:01:15.900")
        self.assertEqual(parse_time("1:15.9"), 75.9)
        self.assertIsNone(parse_time("abc"))


class Scale(unittest.TestCase):
    """One scale with one keyframe at a time, unless the proportions are let go."""

    def same(self, layer: Layer, flip: float = 1.0):
        for seconds in np.linspace(layer.start, layer.end, 40):
            now = layer.at(seconds)
            self.assertAlmostEqual(now.scale_y, now.scale_x * flip, 9)

    def test_nothing_can_stretch_it(self):
        layer = video().with_scale((Key(1.0, 100.0), Key(5.0, 160.0, "ease")))
        self.assertEqual([one.name for one in channels(layer) if one.name.startswith("Scale")], ["Scale"])
        layer = layer.put(4.0, 1 / 30, scale_x=40.0)
        layer = layer.put(5.0, 1 / 30, scale_y=75.0)
        layer = layer.put(6.0, 1 / 30, scale_x=90.0, scale_y=300.0)
        self.assertEqual(len(layer.move_keys("scale_x")), 4)
        self.same(layer)
        scale = ("move", "scale_x")
        keys = keys_of(layer, scale)
        for new in (keys[1:], (shaped(keys[0], "sharp"), *keys[1:]), (*keys[:2], Key(4.2, -50.0)), keys[:1]):
            self.same(with_keys(layer, scale, new))
        none = with_keys(layer, scale, ())
        self.assertEqual((none.moves, none.scale_x, none.scale_y), ((), keys[-1].value, keys[-1].value))
        mirrored = video(scale_x=-50.0, scale_y=50.0).put(3.0, 1 / 30, scale_x=-80.0)
        self.assertEqual((mirrored.scale_x, mirrored.scale_y), (-80.0, 80.0))

    def test_letting_go_and_taking_the_stretching_out(self):
        free = video(even=False).put(3.0, 1 / 30, scale_y=50.0)
        self.assertEqual((free.scale_x, free.scale_y), (100.0, 50.0))
        free = free.with_move("scale_x", (Key(1.0, 100.0), Key(3.0, 50.0))).with_move("scale_y", (Key(1.0, 100.0), Key(2.0, 90.0)))
        self.assertEqual([one.name for one in channels(free)][1:], ["Scale W", "Scale H"])
        again = free.evened(3.0)
        self.assertEqual(again.move_keys("scale_x"), free.move_keys("scale_x"))
        self.same(again)

    def test_older_projects_look_the_same(self):
        file = str(FOLDER / "older.vfxproj")
        both = (Key(1.0, 100.0), Key(3.0, 150.0, "ease"))
        for layer, even in ((video(scale_x=60.0, scale_y=60.0), True), (video(scale_x=60.0, scale_y=80.0), False),
                            (video(scale_x=-60.0, scale_y=60.0), True),
                            (video(moves=(("scale_x", both), ("scale_y", both))), True),
                            (video(moves=(("scale_x", both), ("scale_y", both[:1]))), False),
                            (video(moves=(("scale_x", both),), scale_y=100.0), False)):
            save_project(project_with(layer), file)
            with open(file, encoding="utf-8") as stream:
                data = json.load(stream)
            del data["project"]["layers"][0]["even"]
            with open(file, "w", encoding="utf-8") as stream:
                json.dump(data, stream)
            loaded = load_project(file).layers[0]
            self.assertEqual(loaded.even, even)
            for seconds in np.linspace(2.0, 7.0, 30):
                one, two = layer.at(seconds), loaded.at(seconds)
                self.assertAlmostEqual(one.scale_x, two.scale_x, 6)
                self.assertAlmostEqual(one.scale_y, two.scale_y, 6)


class Undo(unittest.TestCase):
    def setUp(self):
        self.doc = Document()
        self.doc.add(video())

    def test_back_and_forth(self):
        doc, states = self.doc, [self.doc.project]
        doc.split(4.0)
        states.append(doc.project)
        doc.set_values("Opacity", opacity=40.0)
        states.append(doc.project)
        doc.duplicate_selected()
        states.append(doc.project)
        doc.delete_selected()
        states.append(doc.project)
        for state in reversed(states[:-1]):
            doc.undo()
            self.assertEqual(doc.project, state)
        for state in states[1:]:
            doc.redo()
            self.assertEqual(doc.project, state)
        self.assertFalse(doc.redo_label)

    def test_one_drag_is_one_step(self):
        doc, before = self.doc, self.doc.project
        for x in range(1, 30):
            doc.set_values("Move", "drag1", x=float(x))
        doc.end_merge()
        doc.undo()
        self.assertEqual(doc.project, before)

    def test_a_new_edit_ends_redo(self):
        self.doc.split(4.0)
        self.doc.undo()
        self.doc.set_values("Opacity", opacity=40.0)
        self.assertFalse(self.doc.redo_label)

    def test_layer_numbers_are_never_reused(self):
        self.doc.split(4.0)
        used = {layer.id for layer in self.doc.project.layers}
        self.doc.undo()
        self.doc.duplicate_selected() if self.doc.selection else self.doc.add(video())
        self.assertFalse({layer.id for layer in self.doc.project.layers} - {1} & used)

    def test_keyframes_belong_to_one_clip(self):
        doc = self.doc
        other = doc.add(video(start=0.0, name="b.mp4"))
        state = SpeedState(doc)
        state.set_ramp(True)
        state.add(3.0, 1 / 30)
        self.assertEqual(len(doc.project.layer(other.id).keys), 3)
        self.assertEqual(doc.project.layer(1).keys, ())
        doc.select([1])
        self.assertEqual((state.keys, state.ramp), ((), False))
        # After a split, each half shows and changes only its own.
        doc.select([other.id])
        middle = doc.project.layer(other.id).time_of(3.0) + 0.5
        doc.split(middle)
        right = doc.layer
        self.assertEqual(state.shown_keys, [2])
        state.select(2)
        state.set_speed(0.5)
        self.assertEqual(doc.project.layer(right.id).keys[2].speed, 0.5)
        self.assertEqual(doc.project.layer(other.id).keys[2].speed, 1.0)

    def test_a_keyframe_lands_where_it_is_dropped(self):
        state = SpeedState(self.doc)
        self.doc.select([1])
        state.set_ramp(True)
        state.add(3.0, 1 / 30)
        for seconds, speed in ((4.0, 0.3), (4.6, 2.5), (3.2, 0.5)):
            state.place_selected(seconds, speed)
            self.assertAlmostEqual(state.key_time(1), seconds, 3)
            self.assertAlmostEqual(state.selected_key.speed, speed)
        state.place_selected(1000)
        self.assertLess(state.selected_key.time, state.keys[2].time)


class Files(unittest.TestCase):
    def test_round_trip_and_moving_the_folder(self):
        folder = FOLDER / "project é"
        folder.mkdir(exist_ok=True)
        media = folder / "clip.mp4"
        media.write_bytes(b"x")
        project = project_with(
            video(path=str(media), ramp=True, keys=RAMP, blend="divide", crop_left=10.0, flow=True, volume=50.0),
            text_layer(Project(), 1.0), rate=59.94, media=(str(media),))
        file = str(folder / "my project.vfxproj")
        save_project(project, file)
        self.assertEqual(load_project(file), project)
        moved = FOLDER / "moved"
        shutil.rmtree(moved, ignore_errors=True)
        shutil.move(folder, moved)
        found = load_project(str(moved / "my project.vfxproj"))
        self.assertEqual(found.layers[0].path, str(moved / "clip.mp4"))
        self.assertEqual(missing_files(found), [])
        os.remove(moved / "clip.mp4")
        self.assertEqual(len(missing_files(load_project(str(moved / "my project.vfxproj")))), 1)
        self.assertEqual(replace_file(found, found.media[0], "D:/new.mp4").layers[0].path, "D:/new.mp4")

    def test_damaged_files_are_refused(self):
        file = str(FOLDER / "bad.vfxproj")
        save_project(project_with(video()), file)
        with open(file, encoding="utf-8") as stream:
            good = json.load(stream)

        def broken(change):
            data = json.loads(json.dumps(good))
            change(data)
            with open(file, "w", encoding="utf-8") as stream:
                json.dump(data, stream)
            with self.assertRaises(ProjectError):
                load_project(file)

        layer = lambda data: data["project"]["layers"][0]
        broken(lambda d: d.update(type="other"))
        broken(lambda d: d.update(version=99))
        broken(lambda d: d["project"].update(rate=0.0))
        broken(lambda d: d["project"].update(width="wide"))
        broken(lambda d: layer(d).update(blend="magic"))
        broken(lambda d: layer(d).update(speed=0.0))
        broken(lambda d: layer(d).update(last=0.0))
        broken(lambda d: layer(d).update(x=float("nan")))
        broken(lambda d: layer(d).update(keys=[{"time": 2.0, "speed": 1.0}, {"time": 1.0, "speed": 1.0}]))
        broken(lambda d: d["project"].pop("layers"))
        for text in ("", "{", "[]", "null"):
            with open(file, "w", encoding="utf-8") as stream:
                stream.write(text)
            with self.assertRaises(ProjectError):
                load_project(file)

    def test_failed_save_keeps_the_old_file(self):
        file = FOLDER / "keep.vfxproj"
        save_project(project_with(video()), str(file))
        before = file.read_bytes()
        os.chmod(file, 0o444)
        try:
            with self.assertRaises(OSError):
                save_project(Project(), str(file))
            self.assertEqual(file.read_bytes(), before)
            self.assertFalse((FOLDER / "keep.vfxproj.saving").exists())
        finally:
            os.chmod(file, 0o666)


class Parts(unittest.TestCase):
    def test_everything_is_there(self):
        self.assertEqual(missing_dependencies(), [])

    def test_fonts(self):
        fonts = load_fonts()
        self.assertEqual(len(fonts), 40)
        widths = {text_size(text_layer(Project(), 0).text.__class__(text="Hamburgefonts", font=name)) for name in fonts}
        self.assertGreater(len(widths), 35, "fonts that all look the same were not really loaded")


if __name__ == "__main__":
    unittest.main()
