"""The effects: how they look, their keyframes, files, exports and controls."""
import dataclasses
import unittest
from unittest import mock

from tests.editor import FOLDER, clean_up, click, counter, drag, frames_of, press, until, wait

import moderngl
import numpy as np
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QColorDialog

from app.effects.draw import values_at
from app.effects.library import KINDS, make
from app.effects.shapes import SHAPES, Mesh, box, new_mesh
from app.effects.model import Effect, Key, chance, value_at, wobble
from app.engine.compositor import Compositor, Item
from app.engine.decoder import Picture
from app.engine.stills import Stills
from app.export.formats import format_by_key
from app.export.render import RenderJob, RenderRequest, plain_layer
from app.player.media import read_info
from app.project.clips import adapt_project, layer_from, text_layer
from app.project.files import ProjectError, load_project, save_project, to_text
from app.project.model import Layer, Project
from app.project.motion import pose_of
from app.settings.store import Settings
from app.timeline.speed import Keyframe
from app.ui.main_window import MainWindow
from app.ui.theme import theme

W, H = 320, 180


def effect(kind: str, number: int = 1, **values) -> Effect:
    result = make(kind, number)
    for key, value in values.items():
        value = float(value) if KINDS[kind].param(key).kind == "number" and not isinstance(value, tuple) else value
        result = result.with_value(key, value)
    return result


def scene() -> Picture:
    """Soft colors, hard shapes and a bright spot."""
    y, x = np.mgrid[0:H, 0:W].astype(np.float32)
    data = np.stack([60 + 110 * x / W, 70 + 60 * y / H, 160 - 100 * x / W, np.full_like(x, 255)], -1)
    data[40:90, 60:130, :3] = (215, 60, 70)
    data[100:150, 180:260, :3] = (40, 170, 80)
    data[(x - 220) ** 2 + (y - 50) ** 2 < 300, :3] = 252
    data[20:170:12, 20:40, :3] = 15
    return Picture(0.0, "rgba", ((data.astype(np.uint8).tobytes(), W * 4, H),), W, H)


VIDEO = Layer(1, "video", "scene", path="x", last=100.0, media_length=100.0, width=W, height=H, rate=30.0)


class Looks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.context = moderngl.create_context(standalone=True, require=330)
        cls.compositor = Compositor(cls.context)
        cls.picture, cls.stills = scene(), Stills()

    @classmethod
    def tearDownClass(cls):
        cls.compositor.release()
        cls.context.release()

    def draw(self, *effects, seconds: float = 0.43, size=(W, H), layer: Layer = VIDEO, below: bool = False,
             area=(W, H)) -> np.ndarray:
        project = Project(*area)
        items = [Item(VIDEO.change(id=9), self.picture, pose_of(project, VIDEO, seconds), seconds)] if below else []
        layer = layer.change(effects=effects)
        picture = self.picture if layer.kind == "video" else self.stills.load(layer)
        items.append(Item(layer, picture, pose_of(project, layer, seconds), seconds))
        self.compositor.compose(size, area, items)
        data = bytearray(size[0] * size[1] * 4)
        self.compositor.read_into(data)
        return np.frombuffer(data, np.uint8).reshape(size[1], size[0], 4)[..., :3].astype(float)

    def away(self, one, two) -> float:
        return float(abs(one - two).mean())

    def test_every_setting_does_something(self):
        """Every control is moved, where needed together with what it belongs to."""
        needs = {
            ("shake", "rough"): {"rough": 0}, ("flicker", "share"): {"style": "strobe"},
            ("flicker", "color"): {"what": "color", "amount": 100}, ("flicker", "phase"): {"style": "wave"},
            ("hsb", "width"): {"range": "0", "hue": 90}, ("hsb", "soft"): {"range": "0", "hue": 90, "width": 90},
            ("hsb", "c_hue"): {"colorize": True}, ("hsb", "c_saturation"): {"colorize": True},
            ("correct", "low_color"): {"low": 100}, ("correct", "mid_color"): {"mid": 100},
            ("correct", "high_color"): {"high": 100}, ("lens", "rings"): {"style": "ripple"},
            ("lens", "speed"): {"style": "ripple"}, ("lens", "radius"): {"style": "twirl"},
            ("glow", "color"): {"tint": 100}, ("rays", "detail"): {"shimmer": 100, "threshold": 10},
            ("rays", "speed"): {"shimmer": 100, "threshold": 10}, ("rays", "seed"): {"shimmer": 100, "threshold": 10},
            ("rays", "evolution"): {"shimmer": 100, "threshold": 10}, ("lens", "phase"): {"style": "ripple"}, ("wave", "edges"): {"height": 60, "width": 200},
            ("lens", "edges"): {"amount": -80}, ("edges", "style"): {"back": "#305080"},
            ("wave", "seed"): {"style": "noise"}, ("twitch", "spread"): {"angle": 0},
            ("twitch", "color_on"): {"color": 100}, ("twitch", "color_rate"): {"color": 100}, ("flicker", "wave_speed"): {"wave": 80},
            ("twitch", "light_way"): {"light": 100, "seed": 2},
            **{("twitch", f"{part}_count"): {"often": 5, "color": 60, "blur": 60} for part in ("slide", "zoom", "light", "color", "blur")},
            ("jaws", "color"): {"teeth": "color"}, ("blur", "repeat"): {"amount": 80},
            ("edges", "own"): {"strength": 300}, ("turbulent", "pin"): {"amount": 300},
            ("tint", "mid"): {"use_mid": True}, ("split", "speed"): {"shake": 200}, ("split", "seed"): {"shake": 200},
            ("detail", "clarity_radius"): {"clarity": 200}, ("detail", "grain_size"): {"grain": 60},
            ("detail", "grain_speed"): {"grain": 60}, ("detail", "grain_color"): {"grain": 60}, ("detail", "seed"): {"grain": 60},
            ("halo", "speed"): {"pulse": 150}, ("halo", "seed"): {"pulse": 150},
            ("cells", "grid"): {"loose": 0}, ("cells", "one"): {"style": "colors"}, ("cells", "two"): {"style": "colors"},
            ("cells", "swap"): {"share": 50}, ("cells", "reach"): {"shine": 80}, ("cells", "edges"): {"push": 150},
            ("cells", "soft"): {"width": 12}, ("cells", "rough"): {"width": 12},
            ("key", "shade"): {"color": "#28aa50", "tolerance": 25, "soft": 20}, ("key", "thin"): {"color": "#28aa50"},
            ("key", "feather"): {"color": "#28aa50"}, ("key", "clean"): {"tolerance": 5, "soft": 60},
            ("key", "spill"): {"tolerance": 2, "soft": 5, "color": "#20ff40"},
            ("mosaic", "rounded"): {"gap": 4}, ("mosaic", "light"): {"relief": 100}, ("mosaic", "swap"): {"share": 50},
            ("mosaic", "one"): {"duo": 100}, ("mosaic", "two"): {"duo": 100}, ("mosaic", "gap_color"): {"gap": 6},
            ("mosaic", "gap_part"): {"gap": 6}, ("mosaic", "holes"): {"gap": 6, "gap_color": "#808080"},
            ("lines", "color"): {"style": "color"}, ("lines", "style"): {"color": "#ff2020"},
            ("lines", "rate"): {"jitter": 30}, ("lines", "seed"): {"jitter": 30}, ("lines", "edges"): {"comb": 80},
            ("lines", "band_size"): {"band": 150}, ("lines", "band_speed"): {"band": 150},
            ("contours", "back"): {}, ("flash", "color"): {"fade": 0}, ("flash", "fade"): {"length": 600},
            ("whip", "edges"): {"style": "once"}, ("whip", "bounce"): {"length": 900}, ("whip", "turn"): {"style": "once"},
            ("split", "x"): {"style": "out"}, ("split", "y"): {"style": "out"}, ("mosaic", "seed"): {"vary": 50},
            ("flash", "every"): {"every": 0.4}, **{("edgelight", key): {"wave": 20} for key in (
                "wave_kind", "wave_on", "wave_size", "wave_detail", "wave_speed", "evolution", "seed")},
            **{("edgelight", key): {"glow": 100} for key in ("glow_size", "glow_fall", "glow_where", "glow_paint")},
            **{("edgelight", key): {"texture": "fire"} for key in (
                "tex_amount", "tex_reach", "tex_size", "tex_detail", "tex_contrast", "tex_speed", "tex_angle", "tex_where",
                "tex_hot", "tex_warm", "tex_cool")},
            ("edgelight", "flicker"): {"glow": 60}, ("edgelight", "speed"): {"glow": 60, "flicker": 100},
            ("edgelight", "glow_one"): {"glow": 100, "glow_paint": "grad"}, ("edgelight", "glow_two"): {"glow": 100, "glow_paint": "grad"},
            **{("edgelight", key): {"paint": "across", "grad_angle": 20} for key in (
                "two", "use_mid", "grad_angle", "grad_size", "grad_shift", "grad_speed")},
            ("edgelight", "paint"): {"one": "#20c040"}, ("edgelight", "mid"): {"paint": "across", "use_mid": True}, ("edgelight", "gain"): {"one": "#404040"},
            ("edgelight", "blend"): {"where": "in", "one": "#808080"}, ("edgelight", "falloff"): {"feather_out": 30},
            ("edgelight", "angle"): {"sided": 100}, ("edgelight", "wide"): {"sided": 100}, ("tile", "rows"): {"phase": 90},
        }
        mesh = new_mesh(W, H)
        high, wide = mesh.shape[:2]
        mesh[..., 0] = np.linspace(-0.3, 0.3, wide)
        mesh[..., 1] = np.linspace(0.2, -0.2, high)[:, None]
        pushed = Mesh.of(mesh)
        basis = {"shake": {"amount": 200}, "twitch": {"often": 100, "decay": 30, "color": 20}, "hsb": {"hue": 40},
                 "correct": {"exposure": 0.2}, "glow": {"threshold": 40, "fringe": 20},
                 "rays": {"threshold": 40}, "lens": {"fringe": 20}, "wave": {"height": 10, "width": 60},
                 "cells": {"size": 40, "push": 10}, "mosaic": {"size": 24}, "contours": {"size": 90, "smooth": 4},
                 "whip": {"distance": 150, "length": 600, "end_length": 300}, "flash": {"length": 300}, "tile": {"tile_w": 60, "tile_h": 60}, "jaws": {"color": "#ff2010"},
                 "liquify": {"mesh": pushed}, "mask": {"path": box(0.6, 0.6)}}
        elsewhere = {("mask", "mode"), ("liquify", "freeze")}  # need two masks, or one: test_masks.py
        ends = VIDEO.change(last=1.4)  # so that something happens at its end as well
        word = text_layer(Project(W, H), 0.0).change(last=100.0)
        word = word.change(text=dataclasses.replace(word.text, size=90.0, text="Oo"), width=230, height=150)
        places = {"whip": {"layer": ends}, "flash": {"layer": ends}, "halo": {"layer": word, "below": True},
                  "edgelight": {"layer": word, "below": True}, "shadow": {"layer": word, "below": True},
                  "tile": {"layer": VIDEO.change(scale_x=50.0, scale_y=50.0)}}
        away = VIDEO.change(opacity=99.0)  # something is below this one
        moments = (0.0, 0.43, 0.81, 1.37)
        for kind in KINDS.values():
            for param in kind.params:
                if param.kind in SHAPES or (kind.key, param.key) in elsewhere:
                    continue
                start = effect(kind.key, **{**basis.get(kind.key, {}), **needs.get((kind.key, param.key), {})})
                old = start.raw(param.key)
                if param.kind == "number":
                    low, high = param.slider
                    others = [high if abs(old - high) > abs(old - low) else low, (low + high) / 2 + 0.2 * (high - low)]
                elif param.kind == "check":
                    others = [not old]
                elif param.kind == "color":
                    others = ["#2060ff" if old == "#ff2010" else "#ff2010"]
                else:
                    others = [key for key, _ in param.options if key != old]
                for other in others if param.kind == "choice" else [others]:
                    tries = other if isinstance(other, list) else [other]
                    place = places.get(kind.key, {})
                    if param.key == "holes" or (kind.key, param.key) == ("lines", "style"):
                        place = {"layer": away, "below": True}
                    most = max(self.away(self.draw(start, seconds=t, **place),
                                         self.draw(start.with_value(param.key, value), seconds=t, **place))
                               for value in tries for t in moments)
                    with self.subTest(effect=kind.key, setting=param.key, value=tries):
                        self.assertGreater(most, 0.02)

    def test_effects_that_change_nothing(self):
        plain = self.draw()
        for nothing in (effect("blur").change(on=False), effect("hsb"), effect("correct"), effect("jaws", done=0),
                        effect("shake", amount=0), effect("twitch", amount=0), effect("blur", amount=0),
                        effect("cells", share=0), effect("mosaic", share=0), effect("split", amount=0), effect("whip"),
                        effect("flash"), effect("lines", strength=0), effect("detail", amount=0, clarity=0), effect("halo"),
                        effect("edgelight"), effect("shadow"),
                        effect("turbulent", amount=0), effect("glow", exposure=0), effect("lens", amount=0),
                        effect("mask", path=box(1, 1)), effect("mask", mode="none"),
                        *(effect(kind, mix=100) for kind in KINDS if kind != "mask")):
            with self.subTest(effect=nothing.kind):
                self.assertLess(abs(self.draw(nothing) - plain).max(), 2.1)

    def test_a_small_preview_looks_like_the_export(self):
        for kind in KINDS:
            large = self.draw(effect(kind), size=(W, H)).reshape(H // 2, 2, W // 2, 2, 3).mean((1, 3))
            small = self.draw(effect(kind), size=(W // 2, H // 2))
            plain = self.draw().reshape(H // 2, 2, W // 2, 2, 3).mean((1, 3))
            with self.subTest(effect=kind):
                self.assertLess(self.away(large, small), max(2.5, self.away(large, plain) * 0.35))

    def test_directions_and_places(self):
        box = np.s_[60:70, 90:100]
        moved = self.draw(effect("wave", style="square", height=30, width=2000, angle=0, speed=0, phase=10))
        self.assertGreater(self.away(moved, self.draw()), 3)
        streak = self.draw(effect("directional", angle=90, amount=60))
        self.assertLess(self.away(streak[:, :, 1][box], self.draw()[:, :, 1][box]), 8, "long shapes stay along the blur")
        halves = self.draw(effect("jaws", done=50, height=0, angle=0))
        self.assertEqual(halves[H // 2].max(), 0)
        self.assertGreater(halves[2].min(), 10)
        sides = self.draw(effect("jaws", done=50, height=0, angle=90))
        self.assertEqual(sides[:, W // 2].max(), 0)
        self.assertGreater(sides[:, 2].min(), 10)
        self.assertEqual(self.draw(effect("jaws", done=100, style="robo", angle=33)).max(), 0)
        rays = self.draw(effect("rays", x=220 / W * 100, y=50 / H * 100, source=0, threshold=90, tint=0))
        self.assertGreater(rays[50, 220].mean(), rays[150, 30].mean() + 20)

    def stack(self, *layers, seconds: float = 0.43) -> np.ndarray:
        """Layers from the bottom up."""
        project = Project(W, H)
        self.compositor.compose((W, H), (W, H), [
            Item(layer.change(id=i + 1), None if layer.kind == "adjust" else self.picture, pose_of(project, layer, seconds), seconds)
            for i, layer in enumerate(layers)])
        data = bytearray(W * H * 4)
        self.compositor.read_into(data)
        return np.frombuffer(data, np.uint8).reshape(H, W, 4)[..., :3].astype(float)

    def test_footage_around_the_picture_comes_before_mirroring(self):
        adjust = VIDEO.change(kind="adjust", media_length=0.0)
        slide = effect("wave", style="square", height=24, width=5000, angle=0, speed=0, phase=10)
        big = VIDEO.change(scale_x=160.0, scale_y=160.0)
        for clip in (big, big.change(x=30.0, y=-12.0), big.change(rotation=8.0), big.change(crop_left=5.0)):
            seen = self.stack(clip, adjust.change(effects=(slide,)))
            real = min(self.away(seen, self.stack(clip.change(x=clip.x + way))) for way in (24.0, -24.0))
            self.assertLess(real, 0.6, "only moved, nothing mirrored")
        # A clip that ends to the left: real footage on one side, mirrored on the other
        for x in (-36.0, 36.0):
            clip = VIDEO.change(scale_x=(W + 72) / W * 100, scale_y=(W + 72) / W * 100, x=x)
            seen, whole = self.stack(clip, adjust.change(effects=(slide,))), self.stack(clip)
            moved = min((self.stack(clip.change(x=clip.x + way)) for way in (24.0, -24.0)), key=lambda one: self.away(seen, one))
            self.assertLess(self.away(seen[:, 30:-30], moved[:, 30:-30]), 0.6)
            self.assertGreater(min(seen[:, :20].mean(), seen[:, -20:].mean()), 5, "no black border")
            self.assertEqual(whole.shape, seen.shape)
        # What another adjustment layer does goes on around the picture
        gray = adjust.change(effects=(effect("hsb", saturation=-100),))
        seen = self.stack(big, gray, adjust.change(effects=(slide,)))
        self.assertLess(np.ptp(seen, axis=2).max(), 3)
        # A clip that just fits is mirrored, as before
        same = self.stack(VIDEO, adjust.change(effects=(slide,)))
        self.assertLess(self.away(same, self.draw(slide)), 0.6)
        # A center is still counted from the picture
        for one in (effect("lens", style="twirl", amount=60), effect("jaws", height=0), effect("rays"), effect("mosaic")):
            near = self.stack(big, adjust.change(effects=(one,)))
            far = self.stack(big, adjust.change(effects=(one, effect("wave", height=0.001, width=5000), effect("shake", amount=0.01, zoom=0, size=100),
                                                         effect("twitch", amount=0.001, slide=5000, smear=0))))
            self.assertLess(self.away(near, far), 1.0, one.kind)

    def test_motion_tile(self):
        small = VIDEO.change(scale_x=50.0, scale_y=50.0)
        half = self.stack(small)[H // 4:-H // 4, W // 4:-W // 4]
        seen = self.stack(small.change(effects=(effect("tile", out_w=300, out_h=300),)))
        inner = np.s_[2:-2, 2:-2]
        right = seen[H // 4:-H // 4, 3 * W // 4:]
        self.assertLess(self.away(right[2:-2, 2:-2], half[2:-2, 2:W // 4 - 2]), 1.5, "the same again")
        self.assertLess(self.away(seen[H // 4:-H // 4, W // 4:-W // 4][inner], half[inner]), 1.0)
        mirrored = self.stack(small.change(effects=(effect("tile", out_w=300, out_h=300, mirror=True),)))[H // 4:-H // 4, 3 * W // 4:]
        self.assertLess(self.away(mirrored[2:-2, 2:-2], half[:, ::-1][2:-2, 2:W // 4 - 2]), 1.5)
        # It hides the border when a later effect moves the picture, also one that fills the picture
        shake = effect("wave", 2, style="square", height=40, width=5000, angle=0, speed=0, phase=10, edges="off")
        bare, tiled = self.stack(VIDEO.change(effects=(shake,))), self.stack(VIDEO.change(effects=(effect("tile", out_w=300, out_h=300, mirror=True), shake)))
        self.assertEqual(min(bare[:, :30].max(), bare[:, -30:].max()), 0)
        self.assertGreater(min(tiled[:, :30].mean(), tiled[:, -30:].mean()), 5)
        three = self.draw(effect("tile", tile_w=100 / 3, tile_h=100 / 3))
        third = W // 3
        self.assertLess(self.away(three[3:50, 3:third - 3], three[3:50, third + 3:2 * third - 3]), 8)

    def test_jaws_bars(self):
        """Bars in a color, and the layer below in the middle."""
        project, word = Project(W, H), np.zeros((H, W, 4), np.uint8)
        word[...] = (10, 200, 40, 255)
        green = Picture(0.0, "rgba", ((word.tobytes(), W * 4, H),), W, H)

        def seen(**values):
            layer = VIDEO.change(effects=(effect("jaws", height=0, done=50, **values),))
            self.compositor.compose((W, H), (W, H), [
                Item(VIDEO.change(id=9), green, pose_of(project, VIDEO, 0), 0.0), Item(layer, self.picture, pose_of(project, layer, 0), 0.0)])
            data = bytearray(W * H * 4)
            self.compositor.read_into(data)
            return np.frombuffer(data, np.uint8).reshape(H, W, 4)[..., :3].astype(float)
        plain, below = self.draw(), np.array((10, 200, 40))
        edge, middle = np.s_[4:H // 4 - 6], np.s_[H // 4 + 6:-H // 4 - 6]
        bars = seen(teeth="color")
        self.assertEqual(bars[edge].max(), 0)
        self.assertLess(abs(bars[middle] - below).max(), 2)
        turned = seen(teeth="color", invert=True)
        self.assertEqual(turned[middle].max(), 0)
        self.assertLess(abs(turned[edge] - below).max(), 2)
        over = seen(teeth="color", middle="picture", color="#ff0000")
        self.assertLess(abs(over[edge] - (255, 0, 0)).max(), 2)
        self.assertLess(abs(over[middle] - plain[middle]).max(), 2)
        usual, other = seen(), seen(invert=True)
        self.assertLess(abs(usual[edge] - plain[edge]).max(), 2)
        self.assertLess(abs(usual[middle] - below).max(), 2)
        self.assertLess(abs(other[middle] - plain[middle]).max(), 2)
        self.assertLess(abs(other[edge] - below).max(), 2)
        # On an adjustment layer everything below gets the bars
        adjust = VIDEO.change(kind="adjust", media_length=0.0, effects=(effect("jaws", height=0, done=50, teeth="color"),))
        self.compositor.compose((W, H), (W, H), [
            Item(VIDEO.change(id=9), green, pose_of(project, VIDEO, 0), 0.0), Item(adjust, None, pose_of(project, adjust, 0), 0.0)])
        data = bytearray(W * H * 4)
        self.compositor.read_into(data)
        data = np.frombuffer(data, np.uint8).reshape(H, W, 4)[..., :3].astype(float)
        self.assertEqual(data[edge].max(), 0)
        self.assertLess(abs(data[middle] - below).max(), 2)

    def test_colors(self):
        self.assertLess(np.ptp(self.draw(effect("hsb", saturation=-100)), axis=-1).max(), 3)
        self.assertGreater(self.draw(effect("hsb", brightness=100)).min(), 253)
        red, green = np.s_[65, 95], np.s_[120, 220]
        only = self.draw(effect("hsb", range="0", hue=120))
        self.assertGreater(only[red][1], only[red][0] + 60, "red becomes green")
        np.testing.assert_allclose(only[green], self.draw()[green], atol=2)
        one = self.draw(effect("correct", exposure=1))[green] / 255
        np.testing.assert_allclose(one ** 2.2, np.minimum(1, 2 * (self.draw()[green] / 255) ** 2.2), atol=0.03)

    def test_blur_is_even_and_keeps_the_light(self):
        plain = self.draw()
        for amount in (3, 12, 40, 150):
            blurred = self.draw(effect("blur", amount=amount))
            self.assertLess(abs(blurred.mean() - plain.mean()), 5)
            self.assertGreater(blurred[0].mean(), 60, "no dark borders")
        self.assertLess(self.draw(effect("blur", amount=40, repeat=False))[0].mean(), self.draw(
            effect("blur", amount=40))[0].mean() * 0.7)

    def test_light_around_text_never_darkens(self):
        words = text_layer(Project(W, H), 0.0).change(scale_x=40.0, scale_y=40.0)
        plain = self.draw(effect("hsb"), layer=words, below=True, seconds=0.5)
        for kind in ("glow", "rays"):
            lit = self.draw(effect(kind, threshold=0, exposure=2), layer=words, below=True, seconds=0.5)
            self.assertGreater((lit - plain).min(), -2.5)
            self.assertGreater(self.away(lit, plain), 0.5)
        blurred = self.draw(effect("blur", amount=60), layer=words, seconds=0.5)
        self.assertEqual(max(blurred[0].max(), blurred[:, 0].max()), 0, "nothing is cut off")

    def test_effects_keep_layers_sharp(self):
        """An effect without any change must not soften a layer, whatever its size."""
        words = text_layer(Project(W, H), 0.0)
        for scale in (100.0, 63.0, 40.0, 25.0):
            for layer in (words.change(scale_x=scale, scale_y=scale), VIDEO.change(scale_x=scale, scale_y=scale)):
                plain, same = (self.draw(*effects, layer=layer, seconds=0.5) for effects in ((), (effect("hsb"),)))
                with self.subTest(kind=layer.kind, scale=scale):
                    detail = [abs(np.diff(one, axis=1)).mean() for one in (plain, same)]
                    self.assertGreater(detail[1], detail[0] * 0.9)
                    self.assertLess(self.away(plain, same), 1.0)

    def test_a_small_clip_stays_in_its_borders(self):
        small = VIDEO.change(scale_x=50.0, scale_y=50.0)
        outside = np.ones((H, W), bool)
        outside[H // 4:-H // 4, W // 4:-W // 4] = False
        for one in (effect("shake", amount=400), effect("blur", amount=60), effect("wave"), effect("radial")):
            self.assertLess(self.draw(one, layer=small)[outside].max(), 3, one.kind)
        for one in (effect("shake", amount=400, edges="off"), effect("blur", amount=60, repeat=False),
                    effect("glow", exposure=4, threshold=10)):
            self.assertGreater(self.draw(one, layer=small)[outside].max(), 20, one.kind)

    def test_order_counts(self):
        blur, lines = effect("blur", 1), effect("edges", 2)
        self.assertGreater(self.away(self.draw(blur, lines), self.draw(lines, blur)), 2)

    def test_cuts_keep_the_rhythm(self):
        layer = VIDEO.change(effects=(effect("shake", 1), effect("twitch", 2), effect("flicker", 3)), speed=2.0)
        left, right = layer.split(1.0, 2)
        for seconds in (1.0, 1.3):
            one, two = (self.draw(*part.effects, layer=part, seconds=seconds) for part in (layer, right))
            np.testing.assert_array_equal(one, two)
        self.assertGreater(self.away(self.draw(*layer.effects, seconds=0.2), self.draw(*layer.effects, seconds=0.3)), 1)

    def test_memory_stays_the_same(self):
        drawer = self.compositor._effects
        every = tuple(effect(kind, i) for i, kind in enumerate(KINDS))
        counts = set()
        for number in range(6):
            self.draw(*every, seconds=number / 30)
            counts.add(len(drawer._free))
        self.assertEqual(len(counts - {min(counts)}) <= 1, True, counts)
        self.assertLess(max(counts), 60)
        self.draw()
        self.assertEqual((drawer._free, drawer._taken), ([], []))


class Numbers(unittest.TestCase):
    def test_a_frequency_with_keyframes_goes_on_smoothly(self):
        keys = (Key(1.0, 2.0), Key(3.0, 20.0))
        ramp = dict(ramp=True, keys=(Keyframe(0.0, 0.5), Keyframe(5.0, 2.0)))
        for layer in (VIDEO, VIDEO.change(start=2.0, first=0.5, speed=0.5), VIDEO.change(media_length=0.0), VIDEO.change(**ramp)):
            layer = layer.change(effects=(effect("shake", speed=keys),))
            begin, come = layer.time_of(0.0), []
            for seconds in np.arange(layer.start, layer.start + 8, 0.02):
                (_, values), = values_at(layer, seconds)
                come.append((seconds - begin) * values["speed"] + values["+speed"])
                want = layer.effects[0].at("speed", layer.source_at(seconds))
                if len(come) > 1:  # each step is as long as the frequency says
                    self.assertAlmostEqual((come[-1] - come[-2]) / 0.02, want, delta=0.35)
        (_, plain), = values_at(VIDEO.change(effects=(effect("shake"),)), 3.0)
        self.assertNotIn("+speed", plain)

    def test_older_settings_look_the_same(self):
        """What a saved project doesn't have yet gets settings that change nothing."""
        for kind, names in (("flicker", ("wave",)), ("shake", ("evolution", "rate_x", "rate_y", "rate_turn", "rate_zoom")), ("jaws", ("teeth", "middle", "invert")),
                            ("twitch", tuple(f"{part}_{end}" for part in ("slide", "zoom", "light", "color", "blur") for end in ("on", "rate", "count"))
                             + ("ease_in", "evolution", "light_way"))):
            neutral = {"evolution": 0.0, "wave": 0.0, "ease_in": 0.0, "light_way": "both", "teeth": "picture", "middle": "below", "invert": False}
            for name in names:
                want = neutral.get(name, True if name.endswith("_on") else 0.0 if name.endswith("_count") else 100.0)
                self.assertEqual(KINDS[kind].param(name).default, want, name)

    def test_keyframes(self):
        keys = (Key(1.0, 10.0), Key(2.0, 20.0, "ease"), Key(3.0, 0.0, "hold"), Key(4.0, 50.0))
        for time, value in ((0, 10), (1.5, 15), (2.5, 10), (2.25, 20 - 20 * 0.15625), (3.9, 0), (4, 50), (9, 50)):
            self.assertAlmostEqual(value_at(keys, time), value)
        one = effect("blur")
        self.assertEqual(one.put("amount", 1.0, 5.0, 0.01).raw("amount"), 5.0)
        one = one.with_value("amount", (Key(1.0, 10.0),)).put("amount", 2.0, 30.0, 0.01).put("amount", 1.005, 12.0, 0.01)
        self.assertEqual(one.keys("amount"), (Key(1.0, 12.0), Key(2.0, 30.0)))
        self.assertEqual(one.at("amount", 1.5), 21.0)

    def test_chance_is_always_the_same(self):
        self.assertEqual(chance(3, 17), chance(3, 17))
        values = np.array([chance(1, n) for n in range(4000)])
        self.assertLess(abs(values.mean()), 0.05)
        self.assertTrue(0.5 < values.std() < 0.65)
        self.assertAlmostEqual(wobble(2, 5.0), chance(2, 5))
        self.assertLess(max(abs(wobble(2, n / 100) - wobble(2, (n + 1) / 100)) for n in range(1000)), 0.06)

    def test_keyframes_stay_with_the_clip(self):
        keys = (Key(1.0, 0.0), Key(2.0, 100.0))
        layer = VIDEO.change(effects=(effect("jaws", done=keys),), start=1.0)

        def done(layer: Layer, seconds: float) -> float:
            return layer.effects[0].at("done", layer.source_at(seconds))
        self.assertAlmostEqual(done(layer, 2.5), 50)
        self.assertAlmostEqual(done(layer.change(start=4.0), 5.5), 50)
        self.assertAlmostEqual(done(layer.trim_start(2.0, 1 / 30), 2.5), 50)
        self.assertAlmostEqual(done(layer.split(2.2, 5)[1], 2.5), 50)
        self.assertAlmostEqual(done(layer.change(first=2.0, last=50.0).slip(1.0).change(first=1.0), 2.5), 100)
        moved = layer.change(first=10.0, last=20.0, effects=(effect("jaws", done=(Key(11.0, 0.0), Key(12.0, 100.0))),))
        self.assertAlmostEqual(done(moved.slip(3.0), 2.5), 50, msg="slipping leaves them on the timeline")

    def test_files(self):
        every = tuple(effect(kind, i + 1) for i, kind in enumerate(KINDS))
        every = (every[0].with_value("amount", (Key(0.5, 1.0), Key(1.25, 99.5, "hold"))), *every[1:])
        project = Project(layers=(VIDEO.change(path="", effects=every),), next_id=2)
        path = str(FOLDER / "fx.vfxproj")
        save_project(project, path)
        self.assertEqual(load_project(path), project)
        text = to_text(Project(layers=(VIDEO.change(path="", effects=every[:1]),), next_id=2), path)
        for old, new in (('"kind": "shake"', '"kind": "unknown"'), ('"hold"', '"jump"'), ('99.5', '1e6'), ('"smooth"', '"x"'),
                         ('99.5', 'NaN'), ('"time": 1.25', '"time": 0.25'), ('"mirror"', '3')):
            self.assertIn(old, text)
            (FOLDER / "bad.vfxproj").write_text(text.replace(old, new), "utf-8")
            with self.subTest(new=new), self.assertRaises(ProjectError):
                load_project(str(FOLDER / "bad.vfxproj"))
        # From before a setting existed
        old = dataclasses.replace(every[1], values=every[1].values[2:])
        save_project(Project(layers=(VIDEO.change(path="", effects=(old,)),)), path)
        self.assertEqual(load_project(path).layers[0].effects, (every[1],))


class Exports(unittest.TestCase):
    def test_the_export_has_the_effects(self):
        from app.cache.store import DiskCache
        from app.engine.sound import Sounds
        info = read_info(counter("fx.mp4", frames=60))
        project = adapt_project(Project(), info)
        project, layer = project.add_layer(layer_from(info, project, 0.0))
        self.assertIsNotNone(plain_layer(project))
        keys = (Key(0.5, 0.0), Key(1.5, 100.0))
        off = effect("blur", 1).change(on=False)
        self.assertIsNotNone(plain_layer(project.with_layer(layer.change(effects=(off,)))))
        project = project.with_layer(layer.change(effects=(off, effect("jaws", 2, done=keys, height=0))))
        self.assertIsNone(plain_layer(project))
        sounds, output, result = Sounds(DiskCache()), str(FOLDER / "fx_out.mp4"), {}
        job = RenderJob(RenderRequest(project, sounds, output, format_by_key("mp4_h264"), 0, None, 0.25), ["libx264"])
        job.finished.connect(lambda path: result.update(done=path))
        job.failed.connect(lambda text: result.update(error=text))
        job.start()
        until(lambda: result, "the export", 60)
        sounds.close()
        self.assertIn("done", result, result)
        frames = frames_of(output, info.width, info.height)
        self.assertEqual(len(frames), 60)
        black = [(frame.max(-1) < 8).mean() for frame in frames]
        self.assertLess(black[10], 0.01)
        self.assertAlmostEqual(black[30], 0.5, delta=0.05)
        self.assertGreater(black[50], 0.99)


class Window(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        theme.apply()

    def setUp(self):
        self.window = w = MainWindow(Settings())
        w.controls.mute_button.setChecked(True)
        w.show()
        self.doc, self.effects, self.video = w.document, w.effect_controls, w.video
        until(lambda: w.video.canvas.drawn > 0, "the window")
        w.add_files([counter("fx.mp4", frames=60)], 0.0)
        until(lambda: self.doc.project.layers, "adding")
        wait(80)

    def tearDown(self):
        self.window.files.forget_copy()
        self.doc.mark_saved()
        self.window.close()
        self.window.deleteLater()
        wait(20)

    def choose(self, name: str):
        """Through the menu, like the user."""
        found = [action for group in self.effects.add_button.menu().actions() if group.menu() for action in group.menu().actions()
                 if action.text() == name]
        self.assertEqual(len(found), 1)
        found[0].trigger()
        wait(30)

    def row(self, key: str, card: int = 0):
        return self.effects.cards[card].rows[key]

    @property
    def effect(self) -> Effect:
        return self.doc.layer.effects[0]

    def test_whole_library_can_be_added(self):
        self.window.workspace.reveal("project")
        self.assertFalse(self.effects.in_sight)
        for kind in KINDS.values():
            self.choose("Square Mask" if kind.key == "mask" else kind.name)
        self.assertEqual([one.kind for one in self.doc.layer.effects], ["mask", *(kind for kind in KINDS if kind != "mask")])
        self.assertTrue(self.effects.in_sight, "the tab comes to the front")
        self.assertEqual(self.window.video.canvas.problem, "")
        for _ in KINDS:
            press(self.window, "Ctrl+Z")
        self.assertEqual((self.doc.layer.effects, self.effects.cards), ((), []))

    def test_slider_box_and_label(self):
        self.choose("Gaussian Blur")
        row, steps = self.row("amount"), len(self.doc._undo)
        place = QPointF(10, row.slider.height() / 2)
        drag(row.slider, place, QPointF(row.slider.width() - 2, place.y()))
        self.assertEqual(self.effect.raw("amount"), 200)
        self.assertEqual(len(self.doc._undo), steps + 1, "one drag is one step")
        self.assertEqual(row.box.value(), 200)
        drag(row.slider, QPointF(row.slider.width() - 2, place.y()), place)
        self.assertEqual(len(self.doc._undo), steps + 2)
        row.box.setFocus()
        row.box.selectAll()
        QTest.keyClicks(row.box, "900")
        QTest.keyClick(row.box, Qt.Key_Return)
        self.assertEqual(self.effect.raw("amount"), 900, "typing goes further than the slider")
        drag(row.label, QPointF(5, 5), QPointF(-25, 5))
        self.assertLess(self.effect.raw("amount"), 900)

    def test_keyframes(self):
        player = self.window.player
        self.choose("Jaws")
        row = self.row("done")
        self.assertFalse(row.keys.isVisible())
        player.show_frame(0.5)
        row.box.setValue(0)
        row.watch.click()
        self.assertTrue(row.keys.isVisible())
        player.show_frame(1.5)
        row.box.setValue(80)
        self.assertEqual([(round(k.time, 3), k.value) for k in self.effect.keys("done")], [(0.5, 0), (1.5, 80)])
        player.show_frame(1.0)
        self.assertEqual(row.box.value(), 40, "it follows the playhead")
        self.assertFalse(row.here.isChecked())
        row.back.click()
        self.assertEqual(player.position, 0.5)
        self.assertTrue(row.here.isChecked())
        self.assertFalse(row.back.isEnabled())
        row.ease.setCurrentIndex(2)
        row.ease.activated.emit(2)
        player.show_frame(1.0)
        self.assertEqual(row.box.value(), 0)
        row.here.click()
        self.assertEqual(len(self.effect.keys("done")), 3)
        row.here.click()
        self.assertEqual(len(self.effect.keys("done")), 2)
        row.next.click()
        self.assertEqual(player.position, 1.5)
        row.watch.click()
        self.assertEqual(self.effect.raw("done"), 80)
        self.assertFalse(row.keys.isVisible())

    def test_other_settings(self):
        self.choose("Edge Detection")
        self.row("own").widget.click()
        self.assertTrue(self.effect.raw("own"))
        with mock.patch.object(QColorDialog, "getColor", return_value=QColor("#12ab34")):
            self.row("color").widget.click()
        self.assertEqual(self.effect.raw("color"), "#12ab34")
        box = self.row("style").widget
        box.setCurrentIndex(1)
        box.activated.emit(1)
        self.assertEqual(self.effect.raw("style"), "over")
        self.effects.cards[0].on.click()
        self.assertFalse(self.effect.on)
        self.effects.cards[0].reset.click()
        self.assertEqual(self.effect, make("edges", 1).change(on=False))
        press(self.window, "Ctrl+Z")
        self.assertEqual(self.effect.raw("color"), "#12ab34")
        self.assertEqual(self.row("style").widget.currentIndex(), 1, "the controls follow undo")

    def test_order_remove_and_fold(self):
        for name in ("Shake", "Deep Glow", "Flicker"):
            self.choose(name)
        self.effects.cards[2].up.click()
        self.assertEqual([one.kind for one in self.doc.layer.effects], ["shake", "flicker", "glow"])
        self.assertFalse(self.effects.cards[0].up.isEnabled())
        self.effects.cards[0].fold.click()
        self.assertFalse(self.effects.cards[0].body.isVisible())
        self.effects.cards[1].remove.click()
        self.assertEqual([one.kind for one in self.doc.layer.effects], ["shake", "glow"])
        self.assertFalse(self.effects.cards[0].body.isVisible(), "stays folded")

    def test_copy_and_paste(self):
        self.choose("Shake")
        self.choose("Deep Glow")
        press(self.window, "Ctrl+Shift+C")
        first = self.doc.layer.id
        self.window.add_text()
        text = self.doc.layer.id
        self.assertEqual(self.effects.cards, [])
        press(self.window, "Ctrl+Shift+V")
        self.assertEqual([one.kind for one in self.doc.layer.effects], ["shake", "glow"])
        self.doc.select([first, text])
        press(self.window, "Ctrl+Shift+V")
        self.assertEqual([len(layer.effects) for layer in self.doc.project.layers], [4, 4])
        self.assertEqual(len({one.id for one in self.doc.layer.effects}), 4)
        wait(60)

    def test_new_seed(self):
        self.choose("Twitch")
        row = self.row("seed")
        self.assertFalse(row.slider.isVisible())
        row.dice.click()
        self.assertNotEqual(self.effect.raw("seed"), 1.0)
        self.assertEqual(row.box.value(), self.effect.raw("seed"))
        press(self.window, "Ctrl+Z")
        self.assertEqual(self.effect.raw("seed"), 1.0)

    def test_copying_one_effect_and_replacing(self):
        self.assertFalse(self.effects.copy_button.isEnabled() or self.effects.paste_button.isEnabled())
        self.choose("Deep Glow")
        self.choose("Shake")
        glow, shake = self.doc.layer.effects
        keys = (Key(0.5, 1.0), Key(1.5, 30.0, "ease"))
        self.doc.change_layers("x", lambda layer: layer.change(effects=(glow.with_value("radius", keys), shake)))
        source = self.doc.layer
        self.effects.cards[0].copy.click()
        # One clip that begins later in its file, one at half speed: each gets the keyframes at its own moments
        project, late = self.doc.project.add_layer(source.change(first=0.4, effects=(shake,)))
        project, slow = project.add_layer(source.change(speed=0.5, start=1.0, effects=(shake,)))
        self.doc.edit("x", project, (late.id, slow.id))
        self.assertTrue(self.effects.paste_button.isEnabled())
        self.assertIn("Deep Glow", self.effects.paste_button.toolTip())
        self.effects.paste_button.click()
        for layer in self.doc.selected:
            self.assertEqual([effect.kind for effect in layer.effects], ["shake", "glow"])
            pasted = layer.effects[1].keys("radius")
            for old, new in zip(keys, pasted, strict=True):
                self.assertAlmostEqual(layer.time_of(new.time) - layer.start, source.time_of(old.time) - source.start, 5)
                self.assertEqual((old.value, old.ease), (new.value, new.ease))
        press(self.window, "Ctrl+Z")
        self.assertEqual([len(layer.effects) for layer in self.doc.selected], [1, 1])
        self.effects.replace_button.click()
        self.assertEqual([[effect.kind for effect in layer.effects] for layer in self.doc.selected], [["glow"], ["glow"]])

    def test_center_in_the_preview(self):
        self.choose("God Rays")
        (number, place), = self.video.effect_points()
        steps = len(self.doc._undo)
        rect = self.video.canvas.picture_rect()
        drag(self.video._overlay, place, place + QPointF(rect.width() * 0.2, rect.height() * 0.3))
        self.assertAlmostEqual(self.effect.raw("x"), 70, delta=0.5)
        self.assertAlmostEqual(self.effect.raw("y"), 50, delta=0.5)
        self.assertEqual(self.doc.layer.x, 0, "the clip itself stays")
        self.assertEqual(len(self.doc._undo), steps + 1)
        self.effects.cards[0].fold.click()
        self.assertEqual(self.video.effect_points(), [])
        self.effects.cards[0].fold.click()
        self.window.workspace.reveal("project")
        self.assertEqual(self.video.effect_points(), [], "only while the effects are in sight")

    def test_without_a_layer(self):
        self.doc.select(())
        self.assertFalse(self.effects.add_button.isEnabled())
        self.effects.add("shake")
        self.assertIn("Select", self.window.statusBar().currentMessage())
        press(self.window, "Ctrl+Shift+C")
        press(self.window, "Ctrl+Shift+V")
        self.assertEqual(self.doc.project.layers[0].effects, ())

    def test_deleting_the_clip_while_playing(self):
        self.choose("Twitch")
        self.window.player.play()
        wait(200)
        click(self.window.timeline, self.window.timeline.clip_rect(self.doc.project.layers[0]).center())
        self.doc.delete_selected()
        wait(100)
        self.assertEqual(self.effects.cards, [])


def tearDownModule():
    clean_up()


if __name__ == "__main__":
    unittest.main()
