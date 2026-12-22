"""Solids, 3D models from files and lights, drawn by the graphics card."""
import base64
import json
import os
import struct
import tempfile
import time
import unittest

import moderngl
import numpy as np
from PySide6.QtCore import QBuffer, QByteArray, QIODevice
from PySide6.QtGui import QColor, QGuiApplication, QImage

from app.engine.compositor import Compositor
from app.engine.frames import Frames, Unreadable
from app.engine.model_picture import draw_model
from app.engine.models import BadModel, read_model
from app.project.model import Camera, Layer, Light, Matter, Project, Solid

APP = QGuiApplication.instance() or QGuiApplication([])
W, H = 320, 180


def solid(number: int = 1, shape: str = "full", width: int = W, height: int = H, color: str = "#ff0000", invert=False, **values) -> Layer:
    return Layer(number, "solid", shape, width=width, height=height, last=5.0,
                 solid=Solid(shape, color=color, invert=invert)).change(**values)


def light(number: int, kind: str = "point", **values) -> Layer:
    return Layer(number, "light", "light", width=100, height=100, last=5.0,
                 light=Light(kind, values.pop("color", "#ffffff"), values.pop("falloff", "none"))).change(**values)


def png(color: str) -> bytes:
    image = QImage(8, 8, QImage.Format_RGB888)
    image.fill(QColor(color))
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(data)


def triangle_file(folder: str, name: str = "t.glb", picture: str = "") -> str:
    """A flat square out of two triangles, 2 wide and 1 high."""
    points = np.array([[0, 0, 0], [2, 0, 0], [2, 1, 0], [0, 1, 0]], np.float32).tobytes()
    places = np.array([[0, 1], [1, 1], [1, 0], [0, 0]], np.float32).tobytes()
    faces = np.array([0, 1, 2, 0, 2, 3], np.uint16).tobytes()
    image = png(picture) if picture else b""
    binary = points + places + faces
    start = len(binary)
    binary += image
    binary += b"\0" * (-len(binary) % 4)
    material = {"pbrMetallicRoughness": {"baseColorFactor": [0.0, 1.0, 0.0, 1.0], "metallicFactor": 0.0}, "doubleSided": True}
    if picture:
        material["pbrMetallicRoughness"] = {"baseColorTexture": {"index": 0}, "metallicFactor": 0.0}
    views = [{"buffer": 0, "byteOffset": 0, "byteLength": 48}, {"buffer": 0, "byteOffset": 48, "byteLength": 32},
             {"buffer": 0, "byteOffset": 80, "byteLength": 12}]
    data = {"asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0]}], "nodes": [{"mesh": 0, "scale": [3, 3, 3]}],
            "meshes": [{"primitives": [{"attributes": {"POSITION": 0, "TEXCOORD_0": 1}, "indices": 2, "material": 0}]}],
            "materials": [material], "bufferViews": views, "accessors": [
                {"bufferView": 0, "componentType": 5126, "count": 4, "type": "VEC3", "min": [0, 0, 0], "max": [2, 1, 0]},
                {"bufferView": 1, "componentType": 5126, "count": 4, "type": "VEC2"},
                {"bufferView": 2, "componentType": 5123, "count": 6, "type": "SCALAR"}]}
    if picture:
        views.append({"buffer": 0, "byteOffset": start, "byteLength": len(image)})
        data |= {"images": [{"bufferView": 3, "mimeType": "image/png"}], "textures": [{"source": 0}]}
    path = os.path.join(folder, name)
    if name.endswith(".gltf"):
        data["buffers"] = [{"byteLength": len(binary), "uri": "data:application/octet-stream;base64," + base64.b64encode(binary).decode()}]
        with open(path, "w", encoding="utf-8") as file:
            json.dump(data, file)
        return path
    data["buffers"] = [{"byteLength": len(binary)}]
    text = json.dumps(data).encode()
    text += b" " * (-len(text) % 4)
    with open(path, "wb") as file:
        file.write(struct.pack("<4sII", b"glTF", 2, 28 + len(text) + len(binary)))
        file.write(struct.pack("<I4s", len(text), b"JSON") + text + struct.pack("<I4s", len(binary), b"BIN\0") + binary)
    return path


class Drawing(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.context = moderngl.create_context(standalone=True, require=330)
        cls.compositor, cls.frames = Compositor(cls.context), Frames()
        cls.folder = tempfile.TemporaryDirectory()

    @classmethod
    def tearDownClass(cls):
        cls.compositor.release()
        cls.context.release()
        cls.folder.cleanup()

    def draw(self, *layers, seconds: float = 0.5) -> np.ndarray:
        project = Project(W, H, 30.0, layers, next_id=99)
        begin = time.monotonic()
        while True:
            items = self.frames.items(project, seconds)
            if all(item.model or item.layer.kind != "model" for item in items) and (
                    len(items) == sum(layer.kind not in ("camera", "light") for layer in layers) or time.monotonic() - begin > 3):
                break
            if time.monotonic() - begin > 5:
                self.fail("the model never came")
            time.sleep(0.02)
        self.compositor.compose((W, H), (W, H), items)
        data = bytearray(W * H * 4)
        self.compositor.read_into(data)
        return np.frombuffer(bytes(data), np.uint8).reshape(H, W, 4)[:, :, :3].astype(int)

    # --- solids ---

    def test_shapes(self):
        for shape, area in (("circle", np.pi / 4), ("box", 1.0), ("ring", np.pi / 4 * (1 - 0.36)), ("polygon", 0.5)):
            picture = self.draw(solid(shape=shape, width=100, height=100))
            self.assertAlmostEqual(picture[:, :, 0].sum() / 255 / 10000, area, delta=0.03, msg=shape)
            self.assertFalse(picture[:, :, 1:].any())

    def test_invert_is_the_rest_of_the_frame(self):
        for shape in ("circle", "box", "star", "ring", "polygon"):
            for values in ({}, {"edge_soft": 12.0}, {"deep": True}):
                one, other = (self.draw(solid(shape=shape, width=110, height=90, invert=invert, rotation=20.0, **values))[:, :, 0]
                              for invert in (False, True))
                self.assertLess(abs(one + other - 255).max(), 6, (shape, values))

    def test_gradient(self):
        layer = solid().change(solid=Solid(paint="linear", color="#ff0000", second="#0000ff"), paint_turn=0.0)
        picture = self.draw(layer)
        self.assertGreater(picture[90, 3, 0], 235)
        self.assertGreater(picture[90, -3, 2], 235)

    # --- 3D changes nothing until something is moved ---

    def test_ticking_3d_changes_nothing(self):
        for values in ({}, {"x": 40.0, "y": -20.0, "rotation": 25.0}, {"scale_x": 60.0, "scale_y": 60.0, "opacity": 50.0}, {"blend": "add"}):
            layers = [solid(2, "star", 120, 120, "#30c0ff", **values), solid(1, color="#402010")]
            flat, deep = self.draw(*layers), self.draw(layers[0].change(deep=True), layers[1])
            self.assertLess(abs(flat - deep).mean(), 0.35, values)
            self.assertLess((abs(flat - deep).max(2) > 40).mean(), 0.004, values)

    def test_camera_at_the_start_changes_nothing(self):
        layers = solid(2, "star", 120, 120, deep=True, turn_y=30.0), solid(1, color="#402010")
        zoom = W * 50 / 36
        camera = Layer(3, "camera", "c", width=9, height=9, last=5.0, camera=Camera(), z=-zoom, cam_zoom=zoom)
        self.assertLess(abs(self.draw(*layers) - self.draw(camera, *layers)).max(), 3)

    # --- light ---

    def test_light_and_shadow(self):
        wall = solid(1, width=900, height=600, color="#c0c0c0", deep=True, z=100.0)
        lamp = light(9, z=-300.0, x=-100.0)
        block = solid(2, "box", 60, 60, "#ffffff", deep=True, z=-50.0, x=0.0)
        bright = self.draw(lamp, wall)
        self.assertGreater(bright[90, 100].min(), 150)
        self.assertGreater(bright[90, 100, 0], bright[5, 310, 0])  # it comes in at an angle there
        shaded = self.draw(lamp, block, wall)
        place = 209, 90  # beside the block, on the side away from the light
        self.assertLess(shaded[place[1], place[0], 0], bright[place[1], place[0], 0] * 0.6)
        without = self.draw(lamp, block.change(matter=Matter(casts=False)), wall)
        self.assertLess(abs(without[place[1], place[0]] - bright[place[1], place[0]]).max(), 4)
        dark = self.draw(lamp.change(power=0.0), wall)
        self.assertLess(dark.max(), 4)
        self.assertGreater(self.draw(lamp.change(power=0.0), wall.change(matter=Matter(lit=False)))[90, 160, 0], 185)

    def test_colored_spot(self):
        wall = solid(1, width=900, height=600, color="#ffffff", deep=True)
        picture = self.draw(light(9, "spot", color="#ff0000", z=-200.0, cone=30.0, cone_soft=10.0), wall)
        self.assertGreater(picture[90, 160, 0], 150)
        self.assertLess(picture[90, 160, 1], 5)
        self.assertLess(picture[90, 20].max(), 5)

    def test_flat_layers_stay_as_they_are(self):
        self.assertTrue((self.draw(light(9, z=-300.0), solid(1, color="#336699"))[90, 160] == (0x33, 0x66, 0x99)).all())

    # --- models ---

    def model(self, path: str = "", **values) -> Layer:
        return Layer(5, "model", "m", path=path, form="" if path else values.pop("form", "cube"), width=160, height=80, depth=1.0, last=5.0,
                     shine=50.0).change(**values)

    def test_glb_gltf_and_pictures(self):
        for name, picture, channel in (("green.glb", "", 1), ("green.gltf", "", 1), ("blue.glb", "#0000ff", 2)):
            path = triangle_file(self.folder.name, name, picture)
            model = read_model(path)
            np.testing.assert_allclose(model.size[:2], (6, 3), atol=1e-4)
            self.assertFalse(draw_model(model).isNull())
            seen = self.draw(self.model(path))
            self.assertEqual(int(seen[90, 160].argmax()), channel, name)
            self.assertGreater(seen[90, 160, channel], 60)
            self.assertEqual(seen[30, 160].max(), 0)
            self.assertAlmostEqual((seen.max(2) > 30).sum(), 160 * 80, delta=500)

    def test_missing_and_damaged(self):
        for name, data in (("a.glb", b""), ("b.glb", b"glTF\2\0\0\0\xff\0\0\0"), ("c.gltf", b"{}"), ("d.obj", b"v 1 2\nf 1 2 3"),
                           ("e.gltf", b'{"asset":{"version":"2.0"},"meshes":[{"primitives":[{"attributes":{"POSITION":7}}]}],"nodes":[{"mesh":0}]}')):
            path = os.path.join(self.folder.name, name)
            with open(path, "wb") as file:
                file.write(data)
            with self.assertRaises(BadModel, msg=name):
                read_model(path)
        with self.assertRaises(BadModel):
            read_model(os.path.join(self.folder.name, "not there.glb"))
        with self.assertRaises(Unreadable):  # exports say what is wrong
            self.draw(self.model(os.path.join(self.folder.name, "a.glb")))

    def test_hides_what_is_behind(self):
        cube = self.model(width=80, height=80, depth=80.0, z=0.0, matter=Matter(color="#ffffff"))
        card = solid(2, "box", 200, 60, "#ff0000", deep=True)
        through = self.draw(card, cube)
        self.assertGreater(through[90, 160, 1], 60)  # the front of the cube, though its layer is below
        self.assertEqual(through[90, 70].tolist(), [255, 0, 0])


if __name__ == "__main__":
    unittest.main()
