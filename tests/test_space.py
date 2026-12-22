"""Places in 3D space: cameras, rotations, and links of all kinds of layers."""
import unittest

from tests.editor import FOLDER, clean_up

import numpy as np

from app.effects.model import Key
from app.project import space
from app.project.document import Document
from app.project.files import load_project, save_project
from app.project.model import Camera, Layer, Light, Project
from app.project.motion import look, pose_of, shown
from app.project.ties import change_link, kept, link_to, same_place, unlinked

W, H = 1920, 1080


def layer(number: int, kind: str = "image", **values) -> Layer:
    extra = {"camera": {"camera": Camera()}, "light": {"light": Light()}, "model": {"form": "cube"}}.get(kind, {})
    return Layer(number, kind, kind, width=400, height=300, last=9.0, path="x" if kind == "image" else "").change(**{**extra, **values})


def project(*layers) -> Project:
    return Project(W, H, 30.0, layers, next_id=50)


def place(these: Project, number: int, now: float = 1.0) -> np.ndarray:
    return space.place_in_space(these, these.layer(number), now)


class Space(unittest.TestCase):
    def test_without_a_camera_it_looks_like_in_2d(self):
        flat = layer(1, x=120.0, y=-40.0, scale_x=70.0, scale_y=-30.0, rotation=33.0, even=False)
        deep = flat.change(deep=True)
        form = space.on_screen(project(deep), deep, 1.0)
        np.testing.assert_allclose(form / form[2, 2], look(project(flat), flat, 1.0)[0], atol=1e-6)
        np.testing.assert_allclose(pose_of(project(deep), deep, 1.0).frame, look(project(flat), flat, 1.0)[0], atol=1e-6)
        # Twice as far away is half as large.
        far = deep.change(z=space.standard_zoom(project()))
        np.testing.assert_allclose(space.flat_form(project(far), far, 1.0)[:2, :2] * 2, look(project(flat), flat, 1.0)[0][:2, :2], atol=1e-6)

    def test_angles_and_back(self):
        for wanted in ((10, 20, 30), (-100, 45, 170), (0, 89, 5), (179, -60, -90)):
            turn = space.turned(*wanted)
            np.testing.assert_allclose(space.turned(*space.angles(turn[:3, :3])), turn, atol=1e-9)
        for values in (dict(scale_x=-50.0, scale_y=80.0), dict(scale_x=50.0, scale_y=-80.0), dict(scale_x=-50.0, scale_y=-80.0), {}):
            one = layer(1, deep=True, turn_x=20.0, turn_y=-30.0, rotation=40.0, x=5.0, z=70.0, anchor_x=30.0, anchor_z=-9.0,
                        even=False, **values)
            found = space.numbers_of(project(one), one, place(project(one), 1))
            for name, value in found.items():
                self.assertAlmostEqual(value, getattr(one, name), 6, f"{name} {values}")

    def test_the_camera_looks_at_its_aim(self):
        camera = layer(1, "camera", x=500.0, y=-300.0, z=-900.0, aim_x=100.0, aim_y=50.0, aim_z=400.0, cam_zoom=1500.0)
        x, y, far = space.point_on_screen(project(camera), (W / 2 + 100, H / 2 + 50, 400), 1.0)
        self.assertAlmostEqual(x, W / 2, 6), self.assertAlmostEqual(y, H / 2, 6)
        self.assertAlmostEqual(far, np.linalg.norm((400, 350, 1300)), 6)
        # What is higher in space is higher on the screen.
        self.assertLess(space.point_on_screen(project(camera), (W / 2 + 100, H / 2 - 50, 400), 1.0)[1], y)
        hidden = project(camera.change(visible=False))
        self.assertAlmostEqual(space.view_of(hidden, 1.0).zoom, W * 50 / 36)

    def test_everything_can_lead_everything(self):
        kinds = {"image": dict(deep=True, turn_y=40.0, scale_x=50.0, scale_y=50.0), "model": dict(turn_x=30.0), "camera": dict(z=-800.0),
                 "light": dict(z=-300.0, y=-200.0), "adjust": dict(deep=True)}
        for led, own in kinds.items():
            for leading, its in kinds.items():
                with self.subTest(led=led, leading=leading):
                    leader = layer(2, leading, **{"x": -100.0, **its})
                    these = project(layer(1, led, **{"x": 60.0, **own}), leader)
                    before = place(these, 1)
                    linked = link_to(these, these.layer(1), leader, 1.0)
                    self.assertEqual({name: getattr(linked, name) for name in own}, own)  # nothing had to change
                    these = these.with_layer(linked)
                    np.testing.assert_allclose(place(these, 1), before, atol=1e-6)
                    # The leader moves and turns: what it leads keeps its place relative to it.
                    old = place(these, 2)
                    moved = leader.change(x=250.0, z=leader.z + 500.0, rotation=25.0)
                    these = these.with_layer(moved)
                    np.testing.assert_allclose(np.linalg.inv(place(these, 2)) @ place(these, 1), np.linalg.inv(old) @ before, atol=1e-5)
                    # Without the link it stays there.
                    now = place(these, 1)
                    free = unlinked(these, these.layer(1), 1.0)
                    self.assertIsNone(free.link)
                    np.testing.assert_allclose(place(these.with_layer(free), 1), now, atol=0.05)

    def test_a_chain_and_a_leader_with_keyframes(self):
        keys = (Key(0.0, 0.0, "linear"), Key(2.0, 600.0, "linear"))
        lead = layer(3, "adjust", deep=True).with_move("z", keys).with_move("turn_y", (Key(0.0, 0.0), Key(2.0, 90.0)))
        these = project(layer(1, "light", x=200.0), layer(2, deep=True, x=100.0), lead)
        for one, other in ((2, 3), (1, 2)):
            these = these.with_layer(link_to(these, these.layer(one), these.layer(other), 0.0))
        # 90 degrees around y, then 600 away: x becomes -z
        np.testing.assert_allclose(place(these, 1, 2.0)[:3, 3], (W / 2, H / 2, 600 - 200), atol=1e-3)
        before = [place(these, 1, at) for at in (0.0, 0.7, 1.3, 2.0)]
        free = kept(these, these.layer(1), 0.0)
        self.assertIsNone(free.link)
        self.assertGreater(len(free.move_keys("z")), 1)
        for at, wanted in zip((0.0, 0.7, 1.3, 2.0), before):
            np.testing.assert_allclose(place(these.with_layer(free), 1, at)[:3, 3], wanted[:3, 3], atol=1.0)

    def test_parts_of_a_link_and_the_same_place(self):
        leader = layer(2, deep=True, x=100.0, z=300.0, turn_y=30.0, scale_x=50.0, scale_y=50.0)
        these = project(layer(1, deep=True), leader)
        these = these.with_layer(link_to(these, these.layer(1), leader, 1.0))
        only = these.with_layer(change_link(these, these.layer(1), 1.0, turn=False, size=False))
        before = place(only, 1)
        after = place(only.with_layer(leader.change(x=150.0, turn_y=80.0, scale_x=90.0, scale_y=90.0)), 1)
        np.testing.assert_allclose(after - before, space.shift(50, 0, 0) - np.eye(4), atol=1e-6)
        same = these.with_layer(same_place(these, these.layer(1), 1.0))
        np.testing.assert_allclose(place(same, 1), place(same, 2), atol=0.05)
        exactly = these.with_layer(change_link(these, these.layer(1), 1.0, free=False))
        np.testing.assert_allclose(place(exactly, 1), place(exactly, 2), atol=1e-6)
        self.assertAlmostEqual(shown(exactly, exactly.layer(1), 1.0).z, 300.0)

    def test_flat_and_deep_layers_together(self):
        flat = layer(2, x=-200.0)
        these = project(layer(1, deep=True, z=400.0), flat)
        these = these.with_layer(link_to(these, these.layer(1), flat, 1.0))
        these = these.with_layer(flat.change(x=-150.0, rotation=90.0))
        np.testing.assert_allclose(place(these, 1)[:3, 3], (W / 2 - 150, H / 2 + 200, 400), atol=1e-6)
        # Ticking 3D on a linked layer moves nothing.
        one = project(layer(1), flat)
        one = one.with_layer(link_to(one, one.layer(1), flat, 1.0)).with_layer(flat.change(rotation=20.0))
        deep = one.layer(1).change(deep=True)
        np.testing.assert_allclose(space.flat_form(one.with_layer(deep), deep, 1.0), look(one, one.layer(1), 1.0)[0], atol=1e-6)

    def test_a_deleted_leader_leaves_everything_in_place(self):
        document = Document()
        these = project(layer(1, "camera", z=-900.0), layer(2, "adjust", deep=True, x=70.0))
        these = these.with_layer(link_to(these, these.layer(1), these.layer(2), 0.0)).with_layer(these.layer(2).change(x=300.0, turn_y=20.0))
        document.reset(these)
        before = space.view_of(these, 0.0)
        document.select([2])
        document.delete_selected()
        self.assertIsNone(document.project.layer(1).link)
        np.testing.assert_allclose(space.view_of(document.project, 0.0).matrix, before.matrix, atol=1e-3)

    def test_files_keep_all_of_it(self):
        these = project(layer(1, "camera", aperture=12.0), layer(2, "light", light=Light("spot", "#ff8800", "real", False)),
                        layer(3, "model", form="sphere", shine=40.0, depth=30.0), layer(4, deep=True, turn_x=9.0).with_move("z", (Key(0.0, 5.0),)))
        these = these.with_layer(link_to(these, these.layer(1), these.layer(4), 0.0))
        path = str(FOLDER / "space.vfxproj")
        save_project(these, path)
        self.assertEqual(load_project(path).layers, these.layers)


def tearDownModule():
    clean_up()


if __name__ == "__main__":
    unittest.main()
