"""Edge Lighting and Drop Shadow, measured on cut-outs with known shapes."""
import unittest

from tests.editor import clean_up

import moderngl
import numpy as np

from app.effects.draw import grow, values_at
from app.effects.library import KINDS, make
from app.effects.model import Key
from app.effects.presets import PRESETS
from app.engine.compositor import Compositor, Item
from app.engine.decoder import Picture
from app.project.model import Layer, Project
from app.project.motion import pose_of

W, H, R = 320, 240, 50
BACK = np.array((40, 80, 60))
Y, X = np.mgrid[0:H, 0:W] + 0.5
FROM = np.hypot(X - W / 2, Y - H / 2) - R  # pixels from the edge of the disc
INK = np.array((255, 0, 0))


def effect(kind: str, **values):
    result = make(kind, 1)
    for name, value in values.items():
        number = KINDS[kind].param(name).kind == "number" and not isinstance(value, tuple)
        result = result.with_value(name, float(value) if number else value)
    return result


class Outlines(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.context = moderngl.create_context(standalone=True, require=330)
        cls.compositor = Compositor(cls.context)

    @classmethod
    def tearDownClass(cls):
        cls.compositor.release()
        cls.context.release()

    def draw(self, *effects, size=(W, H), seconds: float = 0.5, part=None) -> np.ndarray:
        """A blue disc, or another shape, in front of a plain color."""
        part = np.clip(0.5 - FROM, 0, 1) if part is None else part
        data = np.dstack([part * 30, part * 40, part * 220, part * 255]).round().astype(np.uint8)
        plain = np.dstack([np.full((H, W), one, np.uint8) for one in (*BACK, 255)])
        base, project = Layer(1, "image", "x", path="x", last=9.0, width=W, height=H), Project(W, H)
        self.compositor.compose(size, (W, H), [
            Item(base.change(id=i, effects=own), Picture(0.0, "rgba", ((one.tobytes(), W * 4, H),), W, H),
                 pose_of(project, base, seconds), seconds) for i, one, own in ((2, plain, ()), (1, data, effects))])
        result = np.empty((size[1], size[0], 4), np.uint8)
        self.compositor.read_into(result)
        return result[..., :3].astype(int)

    def ink(self, *args, **values) -> np.ndarray:
        """How much of the line there is, 0 to 1, drawn without the subject."""
        seen = self.draw(effect("edgelight", show="edge", one="#ff0000", **values), *args)
        return ((seen - BACK) @ (INK - BACK)) / ((INK - BACK) @ (INK - BACK))

    def test_start_and_expand_are_exact(self):
        for where, gap, width, begin, end in (("out", 0, 8, 0, 8), ("out", 12, 5, 12, 17), ("in", 0, 10, -10, 0),
                                              ("in", 6, 5, -11, -6), ("both", 0, 12, -6, 6), ("out", -6, 14, -6, 8)):
            ink = self.ink(where=where, gap=gap, width=width)
            with self.subTest(where=where, gap=gap):
                self.assertGreater(ink[(FROM > begin + 1) & (FROM < end - 1)].min(), 0.97)
                self.assertLess(ink[(FROM < begin - 1) | (FROM > end + 1)].max(), 0.03)
                area = np.pi * ((R + end) ** 2 - (R + begin) ** 2)
                self.assertAlmostEqual(ink.sum() / area, 1, delta=0.015)

    def test_feathers_fade_on_their_own_side(self):
        ink = self.ink(width=6, feather_out=20)
        rings = [ink[abs(FROM - at) < 0.7].mean() for at in (3, 8, 12, 16, 20, 24, 28)]
        self.assertEqual(rings, sorted(rings, reverse=True))
        self.assertAlmostEqual(rings[3], 0.5, delta=0.04)
        self.assertLess(rings[-1], 0.01)
        self.assertLess(ink[FROM < -1].max(), 0.02, "nothing on the subject")
        ink = self.ink(width=6, feather_in=20)
        self.assertAlmostEqual(ink[abs(FROM + 10) < 0.7].mean(), 0.5, delta=0.04)
        self.assertLess(ink[FROM > 7].max(), 0.02)
        fine = [self.ink(width=6, feather_out=amount).sum() for amount in (0, 0.25, 0.5, 1, 2)]
        self.assertEqual(fine, sorted(fine), "small amounts count as well")
        tight, long = (self.ink(width=2, feather_out=30, falloff=value).sum() for value in (90, 10))
        self.assertGreater(long, tight * 1.5)

    def test_no_gap_between_the_subject_and_its_stroke(self):
        seen = self.draw(effect("edgelight", one="#ff0000", width=10))
        self.assertLess(seen[abs(FROM) < 3][:, 1].max(), 45, "no green from below")
        plain = self.draw()
        self.assertLess(abs(seen - plain)[FROM < -1].max(), 2, "the subject itself is not changed")

    def test_a_small_preview_is_the_same(self):
        for values in ({"width": 9}, {"gap": 10, "width": 4}, {"width": 4, "wave": 12, "feather_out": 6}, {"glow": 100, "glow_size": 40}):
            one = effect("edgelight", **values)
            large = self.draw(one).reshape(H // 2, 2, W // 2, 2, 3).mean((1, 3))
            with self.subTest(values):
                self.assertLess(abs(large - self.draw(one, size=(W // 2, H // 2))).mean(), 1.2)

    def test_waves(self):
        regular = self.ink(width=8)
        for kind in ("smooth", "jagged", "regular"):
            wavy = self.ink(width=8, wave=16, wave_size=20, wave_kind=kind)
            with self.subTest(kind):
                self.assertGreater(wavy[(FROM > 1) & (FROM < 7)].min(), 0.95, "stays attached")
                ring = wavy[abs(FROM - 16) < 1]
                self.assertTrue(ring.min() < 0.05 and ring.max() > 0.9, "some far, some near")
                self.assertLess(wavy[FROM > 26].max(), 0.03)
        line = self.ink(width=5, gap=20, wave=10, wave_size=25, wave_on="line")
        self.assertLess(line[(FROM > 21) & (FROM < 24)].min(), 0.1)
        moved, still = ([self.ink(width=8, wave=16, wave_speed=speed, evolution=turn) for turn in (0, 90)] for speed in (1, 0))
        self.assertGreater(abs(moved[0] - moved[1]).sum(), 100)
        self.assertGreater(abs(still[0] - regular).sum(), 100)
        early = self.draw(effect("edgelight", wave=16, wave_speed=2), seconds=0.1)
        self.assertGreater(abs(early - self.draw(effect("edgelight", wave=16, wave_speed=2), seconds=0.9)).mean(), 0.5)

    def test_glow_and_gradients(self):
        glow = self.draw(effect("edgelight", width=3, glow=100, glow_size=30, glow_paint="color", glow_one="#ff0000"))
        rings = [glow[abs(FROM - at) < 1][:, 0].mean() for at in (6, 14, 22, 34)]
        self.assertEqual(rings, sorted(rings, reverse=True))
        self.assertGreater(rings[1], BACK[0] + 40)
        self.assertLess(abs(glow - self.draw())[FROM < -2].max(), 2, "outside only")
        inner = self.draw(effect("edgelight", width=3, glow=100, glow_size=30, glow_paint="color", glow_one="#ff0000", glow_where="in"))
        self.assertGreater(inner[abs(FROM + 6) < 1][:, 0].mean(), 100)
        out = self.draw(effect("edgelight", width=20, paint="out", one="#ff0000", two="#0000ff"))
        near, far = out[abs(FROM - 3) < 1].mean(0), out[abs(FROM - 17) < 1].mean(0)
        self.assertTrue(near[0] > near[2] + 100 and far[2] > far[0] + 100)
        across = self.draw(effect("edgelight", width=20, paint="across", one="#ff0000", two="#0000ff", grad_angle=90))
        ring = abs(FROM - 10) < 5
        left, right = across[ring & (X < 100)].mean(0), across[ring & (X > 220)].mean(0)
        self.assertTrue(left[0] > left[2] + 50 and right[2] > right[0] + 50)

    def test_fire_water_energy_and_smoke(self):
        for name in ("fire", "water", "energy", "smoke"):
            values = {"width": 2, "texture": name, "tex_reach": 50, "tex_size": 40}
            here, later = (self.draw(effect("edgelight", **values), seconds=t) for t in (0.5, 0.6))
            with self.subTest(name):
                self.assertGreater(abs(here - self.draw(effect("edgelight", width=2)))[(FROM > 3) & (FROM < 20)].mean(), 6)
                self.assertLess(abs(here - self.draw())[FROM < -2].max(), 2, "behind the subject")
                self.assertGreater(abs(here - later).mean(), 0.2, "moves")
                small = self.draw(effect("edgelight", **values), size=(W // 2, H // 2))
                self.assertLess(abs(small - here.reshape(H // 2, 2, W // 2, 2, 3).mean((1, 3))).mean(), 4)
        fire = abs(self.draw(effect("edgelight", width=2, texture="fire", tex_reach=60, tex_size=40)) - BACK).sum(2)
        self.assertGreater(fire[(FROM > 12) & (Y < 80)].mean(), 3 * fire[(FROM > 12) & (Y > 160)].mean(), "flames rise")

    def test_light_from_one_side(self):
        ink = self.ink(width=10, sided=100, angle=90, wide=50)
        ring = (FROM > 2) & (FROM < 8)
        self.assertGreater(ink[ring & (X > 210)].min(), 0.9)
        self.assertLess(ink[ring & (X < 110)].max(), 0.1)

    def test_drop_shadow(self):
        seen = self.draw(effect("shadow", distance=20, angle=90, soft=0, strength=100))
        shade = np.hypot(X - W / 2 - 20, Y - H / 2) - R
        self.assertLess(seen[(shade < -1) & (FROM > 1)].max(), 6)
        self.assertLess(abs(seen[(shade > 1) & (FROM > 1)] - BACK).max(), 3)
        self.assertLess(abs(seen - self.draw())[FROM < -1].max(), 2)
        wide = self.draw(effect("shadow", distance=0, soft=0, spread=14, strength=100))
        self.assertLess(wide[(FROM > 1) & (FROM < 13)].max(), 6)
        self.assertLess(abs(wide[FROM > 15] - BACK).max(), 3)
        only = self.draw(effect("shadow", distance=0, soft=0, strength=100, alone=True))
        self.assertLess(only[FROM < -1].max(), 6)

    def test_a_roto_mask_that_goes_on_below_the_picture(self):
        mask = np.zeros((H, W), np.uint8)
        mask[100:, 100:220] = 255
        project, white = Project(W, H), np.full((H, W, 4), 120, np.uint8)
        white[..., 3] = 255
        for values in ({"where": "in", "width": 10}, {"where": "both", "width": 10}, {"where": "in", "width": 10, "smooth": 12}):
            layer = Layer(1, "video", "x", path="x", last=9.0, media_length=9.0, rate=30.0, width=W, height=H,
                          effects=(effect("edgelight", one="#ff0000", **values),))
            self.compositor.compose((W, H), (W, H), [Item(layer, Picture(0.0, "rgba", ((white.tobytes(), W * 4, H),), W, H),
                                                          pose_of(project, layer, 0.5), 0.5, mask)])
            seen = np.empty((H, W, 4), np.uint8)
            self.compositor.read_into(seen)
            with self.subTest(values):
                self.assertGreater(seen[103, 160, 0], 200, "a line at the top of the cut-out")
                self.assertLess(seen[-8:, 130:190, 0].max(), 130, "none at the border of the picture")

    def test_room_for_what_reaches_out(self):
        for preset in PRESETS:
            if preset.group in ("Edge Lighting", "Drop Shadow"):
                layer = Layer(1, "image", "x", path="x", last=9.0, width=W, height=H, effects=preset.made(1))
                kind, values = values_at(layer, 0.0)[0]
                self.assertEqual(grow(kind, values, (W, H), False) > 0, values.get("where") != "in", preset.name)
        both = effect("edgelight", gap=(Key(0.0, 0.0), Key(1.0, 40.0)))
        sizes = [grow(*values_at(Layer(1, "image", "x", path="x", last=9.0, effects=(both,)), t)[0], (W, H), False) for t in (0.0, 1.0)]
        self.assertEqual(sizes[1] - sizes[0], 40)


def tearDownModule():
    clean_up()


if __name__ == "__main__":
    unittest.main()
