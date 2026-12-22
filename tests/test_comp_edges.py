"""Comps and adjustment layers that are moved by effects or links: no cut-off edges while there is footage."""
import dataclasses
import unittest

from tests.editor import clean_up

import moderngl
import numpy as np

from app.effects.library import make
from app.engine.compositor import Compositor, Item
from app.engine.decoder import Picture
from app.engine.motion_blur import Shutter, trail
from app.project.model import Layer, Link, Project
from app.project.motion import pose_of

W, H = 320, 180
WIDE, HIGH = 640, 360


def ramp(width: int, height: int) -> Picture:
    """Red grows to the right and green downwards, so every place can be recognized. Blue is always 200."""
    y, x = np.mgrid[:height, :width]
    data = np.dstack([x * 255 // width, y * 255 // height, np.full_like(x, 200), np.full_like(x, 255)]).astype(np.uint8)
    return Picture(0.0, "rgba", ((data.tobytes(), width * 4, height),), width, height)


def layer(number: int, kind: str = "video", width: int = W, height: int = H, **values) -> Layer:
    return Layer(number, kind, "x", path="x" if kind == "video" else "", last=9.0, media_length=9.0, width=width, height=height,
                 rate=30.0).change(**values)


def changed(kind: str, **values):
    """An effect with other settings than the usual ones."""
    effect = make(kind, 1)
    return dataclasses.replace(effect, values=tuple({**dict(effect.values), **values}.items()))


SHAKE = dict(amount=100.0, move_x=40.0, move_y=30.0, turn=0.0, zoom=0.0, blur=0.0, edges="off", speed=5.0)


class Edges(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.context = moderngl.create_context(standalone=True, require=330)
        cls.compositor = Compositor(cls.context)
        cls.large = ramp(WIDE, HIGH)
        cls.small = ramp(W, H)

    @classmethod
    def tearDownClass(cls):
        cls.compositor.release()
        cls.context.release()

    def items(self, layers, now, insides=None, shutter=Shutter()) -> list[Item]:
        """From the top down, like in a project."""
        project, result = Project(W, H, 30.0, tuple(layers), next_id=90), []
        for one in reversed(layers):
            picture = None if one.kind in ("adjust", "comp") else self.large if one.width == WIDE else self.small
            result.append(Item(one, picture, pose_of(project, one, now), now, trail=trail(project, one, now, shutter)))
            if one.kind == "comp":
                result[-1].inside, result[-1].area = self.items(insides[one.id], now, insides), (W, H)
        return result

    def draw(self, layers, now, insides=None, size=(W, H)) -> np.ndarray:
        self.compositor.compose(size, (W, H), self.items(layers, now, insides))
        data = np.empty((size[1], size[0], 4), np.uint8)
        self.compositor.read_into(data)
        return data[..., :3].astype(int)

    def full(self, picture):
        self.assertGreater(picture[..., 2].min(), 190, "nothing is cut off")

    def test_a_shaken_comp_shows_what_is_outside(self):
        comp, video = layer(1, "comp"), layer(2, width=WIDE, height=HIGH)
        moved = 0
        for now in np.arange(0.1, 2.0, 0.13):
            shaken = self.draw([comp.change(effects=(changed("shake", **SHAKE),))], now, {1: [video]})
            self.full(shaken)
            moved = max(moved, abs(shaken - self.draw([video], now)).max())
            # Exactly what a shaken layer shows that was never in a comp
            alone = self.draw([video.change(effects=(changed("shake", **SHAKE),))], now)
            self.assertLessEqual(abs(shaken - alone).max(), 3)
        self.assertGreater(moved, 5, "it does shake")

    def test_under_an_adjustment_layer_and_comps_in_comps(self):
        video, inner, outer = layer(2, width=WIDE, height=HIGH), layer(3, "comp"), layer(1, "comp")
        shake = (changed("shake", **SHAKE),)
        insides = {1: [inner], 3: [video]}
        for now in np.arange(0.1, 1.5, 0.17):
            alone = self.draw([video.change(effects=shake)], now)
            for layers in ([layer(9, "adjust", effects=shake), outer], [outer.change(effects=shake)]):
                picture = self.draw(layers, now, insides)
                self.full(picture)
                if layers[0].kind == "comp":
                    self.assertLessEqual(abs(picture - alone).max(), 3)
            self.full(self.draw([outer], now, {1: [layer(9, "adjust", effects=shake), inner.change(effects=shake)], 3: [video]}))

    def test_twitch_mirrors_only_where_footage_ends(self):
        twitch = changed("twitch", amount=100.0, slide=40.0, light=0.0, edges="repeat")
        comp = layer(1, "comp", effects=(twitch,))
        for now in np.arange(0.05, 1.0, 0.11):
            large = self.draw([comp], now, {1: [layer(2, width=WIDE, height=HIGH)]})
            # With its own footage red still grows everywhere to the right; a mirrored edge turns around.
            self.assertGreaterEqual(np.diff(large[H // 2, :, 0]).min(), -2)
            small = self.draw([comp], now, {1: [layer(2)]})
            self.assertGreater(small[..., 2].min(), 190, "filled where there is none")

    def test_see_through_comps(self):
        text = layer(2, width=WIDE, height=20)  # a bar that is wider than the picture
        comp = layer(1, "comp", effects=(changed("shake", **{**SHAKE, "move_y": 0.0}),))
        for now in np.arange(0.1, 1.2, 0.2):
            picture = self.draw([comp], now, {1: [text]})
            self.assertGreater(picture[H // 2, :, 2].min(), 190, "the bar goes on")
            self.assertEqual(picture[20, :, 2].max(), 0)

    def test_small_and_cropped_comps_keep_their_borders(self):
        video = {1: [layer(2, width=WIDE, height=HIGH)]}
        for values in (dict(scale_x=50.0, scale_y=50.0), dict(crop_left=25.0)):
            comp = layer(1, "comp", **values)
            shake = comp.change(effects=(changed("shake", **{**SHAKE, "move_x": 8.0, "move_y": 8.0}),))
            still, moved = (self.draw([one], 0.5, video)[..., 2] > 100 for one in (comp, shake))
            self.assertLess(still.sum(), W * H * 0.8)
            self.assertAlmostEqual(moved.sum() / still.sum(), 1, delta=0.06)

    def test_still_comps_are_unchanged(self):
        video = layer(2, width=WIDE, height=HIGH)
        self.assertLessEqual(abs(self.draw([layer(1, "comp")], 0.5, {1: [video]}) - self.draw([video], 0.5)).max(), 1)

    def test_an_adjustment_layer_that_leads(self):
        video = layer(2, width=WIDE, height=HIGH, link=Link(3, fit=False))
        dark = (changed("correct", exposure=-2.0),)  # without it nothing is dark

        def covered(adjust, follower=video) -> float:
            self.full(self.draw([adjust.change(effects=()), follower], 0.5))
            return (self.draw([adjust, follower], 0.5)[..., 2] < 150).mean()
        self.assertEqual(covered(layer(3, "adjust", x=120.0, effects=dark)), 1, "its effects stay everywhere")
        self.assertLess(covered(layer(3, "adjust", x=120.0, effects=dark), video.change(link=None)), 0.7, "no leader")
        self.assertLess(covered(layer(3, "adjust", scale_x=70.0, scale_y=70.0, effects=dark)), 0.6, "made smaller")
        self.assertLess(covered(layer(3, "adjust", crop_left=40.0, effects=dark)), 0.7, "cropped")


def tearDownModule():
    clean_up()


if __name__ == "__main__":
    unittest.main()
