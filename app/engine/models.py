"""3D models: the app's own simple forms, and files in GLB, glTF and OBJ format.

A model is kept with its longest shape untouched, but its corners count from -0.5
to 0.5 in each direction, so that a layer's width, height and depth decide how
large it is. x goes to the right, y down and z away, as everywhere in the app."""
import base64
import json
import math
import os
import struct
import threading
import urllib.parse
from dataclasses import dataclass, field

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QImageReader

from app.project.model import Layer

ENDINGS = (".glb", ".gltf", ".obj")
_MOST_BYTES = 1_500_000_000
_MOST_CORNERS = 12_000_000
_MOST_SIDE = 4096  # pixels of a texture


class BadModel(Exception):
    """The message says what is wrong, for the user."""


@dataclass(eq=False)
class Paint:
    """A material."""
    color: tuple[float, float, float, float] = (0.6, 0.6, 0.6, 1.0)  # linear
    metal: float = 0.0
    rough: float = 0.5
    glow: tuple[float, float, float] = (0.0, 0.0, 0.0)
    image: np.ndarray | None = None  # rows x columns x 4, top row first
    surface: np.ndarray | None = None  # green: roughness, blue: metal
    bumps: np.ndarray | None = None  # a normal map
    glowing: np.ndarray | None = None
    blended: bool = False
    cut: float = 0.0  # what has less alpha isn't there


@dataclass(eq=False)
class Part:
    points: np.ndarray  # place, normal, place in the texture: 8 numbers each
    faces: np.ndarray  # three corners each
    paint: Paint = field(default_factory=Paint)


@dataclass(eq=False)
class Model:
    parts: list[Part]
    size: tuple[float, float, float]  # in the units of its file

    @property
    def corners(self) -> int:
        return sum(len(part.points) for part in self.parts)


# --- forms ---

def _part(places, normals, spots, faces, paint: Paint | None = None) -> Part:
    points = np.hstack([np.asarray(places, np.float32), np.asarray(normals, np.float32), np.asarray(spots, np.float32)])
    return Part(points, np.asarray(faces, np.uint32).reshape(-1, 3), paint or Paint())


def _cube() -> Part:
    places, normals, spots, faces = [], [], [], []
    for axis in range(3):
        for sign in (-1, 1):
            start = len(places)
            for a, b in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
                place = np.zeros(3)
                place[axis], place[(axis + 1) % 3], place[(axis + 2) % 3] = sign, a, b
                places.append(place / 2)
                normals.append(np.eye(3)[axis] * sign)
                spots.append(((a + 1) / 2, (b + 1) / 2))
            faces += [(start, start + 1, start + 2), (start, start + 2, start + 3)]
    return _part(places, normals, spots, faces)


def _grid(across: int, down: int, start: int = 0) -> np.ndarray:
    """Faces between rows of points."""
    y, x = np.mgrid[:down, :across]
    first = (start + y * (across + 1) + x).ravel()
    return np.stack([first, first + 1, first + across + 2, first, first + across + 2, first + across + 1], 1).reshape(-1, 3)


def _sphere(across: int = 96, down: int = 48) -> Part:
    y, x = np.mgrid[:down + 1, :across + 1]
    u, v = x.ravel() / across, y.ravel() / down
    turn, tilt = u * 2 * math.pi, v * math.pi
    normals = np.column_stack([np.sin(tilt) * np.sin(turn), -np.cos(tilt), np.sin(tilt) * np.cos(turn)])
    return _part(normals / 2, normals, np.column_stack([u, v]), _grid(across, down))


def _cylinder(around: int = 96) -> Part:
    u = np.arange(around + 1) / around
    x, z = np.sin(u * 2 * math.pi), np.cos(u * 2 * math.pi)
    places = [np.column_stack([x / 2, np.full_like(x, y), z / 2]) for y in (-0.5, 0.5)]
    normals, spots = [np.column_stack([x, 0 * x, z])] * 2, [np.column_stack([u, np.full_like(u, v)]) for v in (0, 1)]
    faces, count = [_grid(around, 1)], 2 * (around + 1)
    for y in (-0.5, 0.5):
        places.append(np.vstack([np.column_stack([x / 2, np.full_like(x, y), z / 2]), [(0, y, 0)]]))
        normals.append(np.tile([0, math.copysign(1, y), 0], (around + 2, 1)))
        spots.append(np.vstack([np.column_stack([x / 2 + 0.5, z / 2 + 0.5]), [(0.5, 0.5)]]))
        ring = np.arange(around)
        faces.append(np.column_stack([ring, ring + 1, np.full(around, around + 1)]) + count)
        count += around + 2
    return _part(np.vstack(places), np.vstack(normals), np.vstack(spots), np.vstack(faces))


def _plane() -> Part:
    """It lies flat, like a floor."""
    places = [(-0.5, 0, -0.5), (0.5, 0, -0.5), (0.5, 0, 0.5), (-0.5, 0, 0.5)]
    return _part(places, [(0, -1, 0)] * 4, [(0, 1), (1, 1), (1, 0), (0, 0)], [(0, 1, 2), (0, 2, 3)])


_FORMS = {"cube": _cube, "sphere": _sphere, "cylinder": _cylinder, "plane": _plane}


# --- files ---

def _even(parts: list[Part]) -> Model:
    """In its place around the middle, with corners from -0.5 to 0.5."""
    parts = [part for part in parts if len(part.points) and len(part.faces)]
    if not parts:
        raise BadModel("There is nothing to see in this 3D file")
    if sum(len(part.points) for part in parts) > _MOST_CORNERS:
        raise BadModel("This 3D model is too detailed. Make it simpler in a 3D program first")
    for part in parts:
        if not np.isfinite(part.points[:, :6]).all() or part.faces.max() >= len(part.points):
            raise BadModel("This 3D file is damaged")
    low = np.min([part.points[:, :3].min(0) for part in parts], 0)
    high = np.max([part.points[:, :3].max(0) for part in parts], 0)
    size = high - low
    if size.max() <= 0:
        raise BadModel("There is nothing to see in this 3D file")
    safe = np.where(size > size.max() * 1e-6, size, 1.0)
    for part in parts:
        part.points[:, :3] = (part.points[:, :3] - (low + high) / 2) / safe
    return Model(parts, tuple(float(side) for side in size))


def _smooth(places: np.ndarray, faces: np.ndarray) -> np.ndarray:
    """Normals for a shape that came without them."""
    a, b, c = (places[faces[:, i]] for i in range(3))
    flat = np.cross(b - a, c - a)
    result = np.zeros_like(places)
    for i in range(3):
        np.add.at(result, faces[:, i], flat)
    return result / np.maximum(np.linalg.norm(result, axis=1), 1e-20)[:, None]


def _pixels(image: QImage) -> np.ndarray | None:
    if image.isNull():
        return None
    if max(image.width(), image.height()) > _MOST_SIDE:
        image = image.scaled(_MOST_SIDE, _MOST_SIDE, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    image = image.convertToFormat(QImage.Format.Format_RGBA8888)
    return np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.bytesPerLine())[:, :image.width() * 4].reshape(
        image.height(), image.width(), 4).copy()


def _beside(path: str, name: str) -> str:
    """A file that a model mentions. Only from this computer, next to the model."""
    name = urllib.parse.unquote(name).replace("\\", "/")
    if "://" in name or os.path.isabs(name) or name.startswith("//") or ":" in name:
        name = name.rsplit("/", 1)[-1]  # some programs write where it was on another computer
    return os.path.join(os.path.dirname(path), name)


def _read(path: str) -> bytes:
    if os.path.getsize(path) > _MOST_BYTES:
        raise BadModel("This 3D file is too large")
    with open(path, "rb") as file:
        return file.read()


_TYPES = {5120: np.int8, 5121: np.uint8, 5122: np.int16, 5123: np.uint16, 5125: np.uint32, 5126: np.float32}
_WIDE = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}


class _Gltf:
    def __init__(self, path: str):
        self._path = path
        data, rest = _read(path), None
        if data[:4] == b"glTF":
            at, parts = 12, {}
            while at + 8 <= len(data):
                length, kind = struct.unpack_from("<II", data, at)
                parts.setdefault(kind, data[at + 8:at + 8 + length])
                at += 8 + length
            data, rest = parts[0x4E4F534A], parts.get(0x004E4942)
        self._all = json.loads(data.decode("utf-8"))
        needed = set(self._all.get("extensionsRequired", ()))
        if needed & {"KHR_draco_mesh_compression", "EXT_meshopt_compression"}:
            raise BadModel("This 3D file is compressed in a way that can't be read yet. Export it again without compression")
        self._rest = rest
        self._buffers: dict[int, bytes] = {}
        self._images: dict[int, np.ndarray | None] = {}

    def _buffer(self, number: int) -> bytes:
        if number not in self._buffers:
            uri = self._all["buffers"][number].get("uri")
            self._buffers[number] = self._rest if uri is None else self._uri(uri)
        return self._buffers[number]

    def _uri(self, uri: str) -> bytes:
        if uri.startswith("data:"):
            return base64.b64decode(uri.split(",", 1)[1])
        path = _beside(self._path, uri)
        if not os.path.isfile(path):
            raise BadModel(f"A part of this 3D model is missing: {os.path.basename(path)}. It has to be next to the model")
        return _read(path)

    def _view(self, number: int) -> bytes:
        view = self._all["bufferViews"][number]
        begin = view.get("byteOffset", 0)
        return self._buffer(view["buffer"])[begin:begin + view["byteLength"]]

    def _numbers(self, number: int, whole: bool = False) -> np.ndarray:
        """Values of an accessor. `whole`: as they are, for indices."""
        entry = self._all["accessors"][number]
        kind, wide, count = np.dtype(_TYPES[entry["componentType"]]), _WIDE[entry["type"]], entry["count"]
        if count > _MOST_CORNERS * 6:
            raise BadModel("This 3D model is too detailed. Make it simpler in a 3D program first")
        result = np.zeros((count, wide), kind)
        if "bufferView" in entry:
            data, begin = self._view(entry["bufferView"]), entry.get("byteOffset", 0)
            step = self._all["bufferViews"][entry["bufferView"]].get("byteStride") or kind.itemsize * wide
            result = np.ndarray((count, wide), kind, data, begin, (step, kind.itemsize)).copy()
        if "sparse" in entry:
            sparse = entry["sparse"]
            places = np.frombuffer(self._view(sparse["indices"]["bufferView"]), _TYPES[sparse["indices"]["componentType"]],
                                   sparse["count"], sparse["indices"].get("byteOffset", 0))
            result[places] = np.frombuffer(self._view(sparse["values"]["bufferView"]), kind, sparse["count"] * wide,
                                           sparse["values"].get("byteOffset", 0)).reshape(-1, wide)
        if whole:
            return result
        values = result.astype(np.float64)
        if entry.get("normalized") and kind.kind in "iu":
            values = np.maximum(values / np.iinfo(kind).max, -1.0)
        return values

    def _image(self, texture: dict | None) -> np.ndarray | None:
        if not texture:
            return None
        entry = self._all["textures"][texture["index"]]
        number = entry.get("source", next((one["source"] for one in entry.get("extensions", {}).values() if "source" in one), None))
        if number is None:
            return None
        if number not in self._images:
            image = self._all["images"][number]
            try:
                data = self._view(image["bufferView"]) if "bufferView" in image else self._uri(image["uri"])
            except BadModel:  # without it the model is still worth seeing
                data = b""
            self._images[number] = _pixels(QImage.fromData(data))
        return self._images[number]

    def _paint(self, number: int | None) -> Paint:
        if number is None:
            return Paint((0.6, 0.6, 0.6, 1.0))
        entry = self._all["materials"][number]
        pbr, extra = entry.get("pbrMetallicRoughness", {}), entry.get("extensions", {})
        strength = extra.get("KHR_materials_emissive_strength", {}).get("emissiveStrength", 1.0)
        color, image = pbr.get("baseColorFactor", (1, 1, 1, 1)), pbr.get("baseColorTexture")
        metal, rough = pbr.get("metallicFactor", 1.0), pbr.get("roughnessFactor", 1.0)
        old = extra.get("KHR_materials_pbrSpecularGlossiness")
        if old:
            color, image, metal, rough = old.get("diffuseFactor", (1, 1, 1, 1)), old.get("diffuseTexture"), 0.0, 1 - old.get("glossinessFactor", 1.0)
        mode, color = entry.get("alphaMode", "OPAQUE"), [float(part) for part in color]
        glass = extra.get("KHR_materials_transmission", {}).get("transmissionFactor", 0.0)
        if glass > 0:
            mode, color[3] = "BLEND", color[3] * (1 - 0.8 * glass)
        if mode == "OPAQUE":
            color[3] = 1.0
        return Paint(tuple(color), float(metal), float(rough), tuple(float(part) * strength for part in entry.get("emissiveFactor", (0, 0, 0))),
                     self._image(image), self._image(pbr.get("metallicRoughnessTexture")), self._image(entry.get("normalTexture")),
                     self._image(entry.get("emissiveTexture")), mode == "BLEND", entry.get("alphaCutoff", 0.5) if mode == "MASK" else 0.0)

    @staticmethod
    def _place(node: dict) -> np.ndarray:
        if "matrix" in node:
            return np.array(node["matrix"], float).reshape(4, 4).T
        x, y, z, w = node.get("rotation", (0, 0, 0, 1))
        turn = np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                         [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                         [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])
        result = np.eye(4)
        result[:3, :3] = turn * np.array(node.get("scale", (1, 1, 1)), float)
        result[:3, 3] = node.get("translation", (0, 0, 0))
        return result

    def load(self) -> Model:
        nodes, scenes = self._all.get("nodes", []), self._all.get("scenes")
        children = {child for node in nodes for child in node.get("children", ())}
        roots = scenes[self._all.get("scene", 0)].get("nodes", []) if scenes else [i for i in range(len(nodes)) if i not in children]
        where, waiting = {}, [(number, np.eye(4)) for number in roots]
        while waiting:
            number, above = waiting.pop()
            if number not in where:
                where[number] = above @ self._place(nodes[number])
                waiting += [(child, where[number]) for child in nodes[number].get("children", ())]
        parts, paints = [], {}
        for number, place in where.items():
            node = nodes[number]
            if "mesh" not in node:
                continue
            for shape in self._all["meshes"][node["mesh"]]["primitives"]:
                if shape.get("mode", 4) not in (4, 5, 6) or "POSITION" not in shape["attributes"]:
                    continue
                key = shape.get("material")
                if key not in paints:
                    paints[key] = self._paint(key)
                parts.append(self._shape(shape, node, place, where, paints[key]))
        return _even(parts)

    def _shape(self, shape: dict, node: dict, place: np.ndarray, where: dict, paint: Paint) -> Part:
        names = shape["attributes"]
        places = self._numbers(names["POSITION"])
        faces = (self._numbers(shape["indices"], True).ravel() if "indices" in shape else np.arange(len(places))).astype(np.int64)
        mode = shape.get("mode", 4)
        if mode == 4:
            faces = faces[:len(faces) // 3 * 3].reshape(-1, 3)
        elif mode == 5:
            faces = np.stack([faces[:-2], faces[1:-1], faces[2:]], 1)
            faces[1::2] = faces[1::2, ::-1]
        else:
            faces = np.stack([np.full(len(faces) - 2, faces[0]), faces[1:-1], faces[2:]], 1)
        if len(faces) and (faces.max() >= len(places) or faces.min() < 0):
            raise BadModel("This 3D file is damaged")
        normals = self._numbers(names["NORMAL"]) if "NORMAL" in names else _smooth(places, faces)
        if "skin" in node and "JOINTS_0" in names and "WEIGHTS_0" in names:  # as it stands in its file
            skin = self._all["skins"][node["skin"]]
            backs = self._numbers(skin["inverseBindMatrices"]).reshape(-1, 4, 4).transpose(0, 2, 1) \
                if "inverseBindMatrices" in skin else np.tile(np.eye(4), (len(skin["joints"]), 1, 1))
            bones = np.array([where.get(joint, np.eye(4)) for joint in skin["joints"]]) @ backs[:len(skin["joints"])]
            joints, weights = self._numbers(names["JOINTS_0"], True), self._numbers(names["WEIGHTS_0"])
            mixed = np.einsum("ij,ijkl->ikl", weights / np.maximum(weights.sum(1), 1e-9)[:, None], bones[joints.astype(np.int64)])
            places = np.einsum("ijk,ik->ij", mixed[:, :3, :3], places) + mixed[:, :3, 3]
            normals = np.einsum("ijk,ik->ij", mixed[:, :3, :3], normals)
        else:
            turn = place[:3, :3]
            places = places @ turn.T + place[:3, 3]
            normals = normals @ (np.linalg.inv(turn) if abs(np.linalg.det(turn)) > 1e-12 else turn.T)
        normals = normals / np.maximum(np.linalg.norm(normals, axis=1), 1e-20)[:, None]
        spots = self._numbers(names["TEXCOORD_0"]) if "TEXCOORD_0" in names else np.zeros((len(places), 2))
        return _part(places * (1, -1, -1), normals * (1, -1, -1), spots, faces, paint)


def _materials(path: str) -> dict[str, Paint]:
    """Of an OBJ file."""
    found, now, images = {}, Paint(), {}
    if not os.path.isfile(path):
        return found
    with open(path, encoding="utf-8", errors="replace") as file:
        for line in file:
            word, _, rest = line.strip().partition(" ")
            rest, name = rest.strip(), word.lower()
            try:
                if name == "newmtl":
                    now = found[rest] = Paint()
                elif name == "kd":
                    now.color = (*(max(0.0, float(part)) ** 2.2 for part in rest.split()[:3]), now.color[3])
                elif name == "ke":
                    now.glow = tuple(max(0.0, float(part)) for part in rest.split()[:3])
                elif name in ("d", "tr"):
                    alpha = float(rest.split()[-1])
                    now.color = (*now.color[:3], alpha if name == "d" else 1 - alpha)
                    now.blended = now.color[3] < 0.999
                elif name == "ns":
                    now.rough = float(min(max((2 / (float(rest) + 2)) ** 0.25, 0.05), 1.0))
                elif name == "pr":
                    now.rough = float(rest)
                elif name == "pm":
                    now.metal = float(rest)
                elif name in ("map_kd", "map_ke", "norm"):
                    image = _beside(path, rest if os.path.isfile(_beside(path, rest)) else rest.split()[-1])
                    if image not in images:
                        images[image] = _pixels(QImageReader(image).read()) if os.path.isfile(image) else None
                    if name == "map_kd":
                        now.image = images[image]
                        if max(now.color[:3]) <= 0:
                            now.color = (1.0, 1.0, 1.0, now.color[3])
                    elif name == "map_ke":
                        now.glowing, now.glow = images[image], (1.0, 1.0, 1.0)
                    else:
                        now.bumps = images[image]
            except (ValueError, IndexError):
                continue
    return found


def _obj(path: str) -> Model:
    places, spots, normals, paints = [], [], [], {}
    groups: dict[str, list] = {}
    now = groups.setdefault("", [])
    _read(path)[:1]  # says if it is too large
    with open(path, encoding="utf-8", errors="replace") as file:
        for line in file:
            if line.startswith("v "):
                places.append([float(part) for part in line.split()[1:4]])
            elif line.startswith("vt "):
                spots.append([float(part) for part in (line.split()[1:3] + ["0"])[:2]])
            elif line.startswith("vn "):
                normals.append([float(part) for part in line.split()[1:4]])
            elif line.startswith("f "):
                corners = []
                for corner in line.split()[1:]:
                    a, b, c = (corner.split("/") + ["", ""])[:3]
                    a, b, c = int(a), int(b or 0), int(c or 0)
                    corners.append((a - 1 if a > 0 else len(places) + a, b - 1 if b > 0 else len(spots) + b if b else -1,
                                    c - 1 if c > 0 else len(normals) + c if c else -1))
                for i in range(1, len(corners) - 1):
                    now += (corners[0], corners[i], corners[i + 1])
            elif line.startswith("usemtl"):
                now = groups.setdefault(line[6:].strip(), [])
            elif line.startswith("mtllib"):
                paints |= _materials(_beside(path, line[6:].strip()))
    if not places:
        raise BadModel("There is nothing to see in this 3D file")
    places, spots = np.array(places, float), np.array(spots or [(0.0, 0.0)], float)
    parts, shared = [], None
    for name, corners in groups.items():
        if not corners:
            continue
        picks = np.array(corners, np.int64)
        if picks[:, 0].min() < 0 or picks[:, 0].max() >= len(places) or picks[:, 1].max() >= len(spots) or picks[:, 2].max() >= max(len(normals), 1):
            raise BadModel("This 3D file is damaged")
        unique, where = np.unique(picks, axis=0, return_inverse=True)
        faces = where.reshape(-1, 3)
        if normals and unique[:, 2].min() >= 0:
            own = np.array(normals, float)[unique[:, 2]]
        else:
            if shared is None:  # smooth over all of it
                shared = _smooth(places, np.vstack([np.array(one, np.int64)[:, 0].reshape(-1, 3) for one in groups.values() if one]))
            own = shared[unique[:, 0]]
        own = own / np.maximum(np.linalg.norm(own, axis=1), 1e-20)[:, None]
        spot = np.where(unique[:, 1:2] >= 0, spots[unique[:, 1]], 0.0)
        parts.append(_part(places[unique[:, 0]] * (1, -1, -1), own * (1, -1, -1), np.column_stack([spot[:, 0], 1 - spot[:, 1]]), faces,
                           paints.get(name)))
    return _even(parts)


def read_model(path: str) -> Model:
    """Takes a while for large files. Raises BadModel."""
    if path.lower().endswith(".fbx"):
        raise BadModel("FBX files can't be opened yet. Export the model as GLB instead, for example with the free program Blender")
    try:
        return _obj(path) if path.lower().endswith(".obj") else _Gltf(path).load()
    except BadModel:
        raise
    except OSError as error:
        raise BadModel(error.strerror or "The file can't be opened") from error
    except Exception as error:  # noqa: BLE001 - files from anywhere can be broken in any way
        raise BadModel("This 3D file is damaged or has a kind of content that can't be read") from error


class Models:
    """All models in memory, for the whole app. Can be used from any thread."""

    def __init__(self):
        self._lock = threading.Lock()
        self._known: dict[tuple, Model | BadModel] = {}
        self._working: dict[tuple, threading.Event] = {}
        self._told: dict[tuple, set] = {}  # who wants to know when it is there

    @staticmethod
    def _key(layer: Layer) -> tuple:
        if layer.form:
            return (layer.form,)
        try:
            return layer.path, os.path.getmtime(layer.path)
        except OSError:
            return layer.path, 0.0

    def _make(self, key: tuple) -> None:
        try:
            result = _even([_FORMS[key[0]]()]) if len(key) == 1 else read_model(key[0])
        except BadModel as error:
            result = error
        with self._lock:
            self._known[key] = result
            self._working.pop(key).set()
            told = self._told.pop(key, ())
        for tell in told:
            try:
                tell()
            except RuntimeError:
                pass  # the app was closed meanwhile

    def _begin(self, key: tuple, apart: bool) -> threading.Event | None:
        with self._lock:
            if key in self._known:
                return None
            event = self._working.get(key)
            if event:
                return event
            event = self._working[key] = threading.Event()
        if apart:
            threading.Thread(target=self._make, args=(key,), name="model", daemon=True).start()
        else:
            self._make(key)
        return event

    def get(self, layer: Layer, on_ready=None) -> Model | None:
        """None while it is still loading, which starts now, or if it can't be read.
        `on_ready` is then called once from another thread."""
        key = self._key(layer)
        if on_ready and len(key) > 1 and key not in self._known:
            with self._lock:
                self._told.setdefault(key, set()).add(on_ready)
        self._begin(key, len(key) > 1)
        found = self._known.get(key)
        return found if isinstance(found, Model) else None

    def load(self, layer: Layer) -> Model:
        """Waits for it. Raises BadModel."""
        key = self._key(layer)
        event = self._begin(key, False)
        if event:
            event.wait()
        found = self._known[key]
        if isinstance(found, BadModel):
            raise BadModel(str(found))
        return found

    def settled(self, layer: Layer) -> bool:
        """Loaded, or known to be unreadable."""
        return self._key(layer) in self._known

    def keep_only(self, layers) -> None:
        """Forgets models of files that aren't in use any more."""
        paths = {layer.path for layer in layers if layer.kind == "model"}
        with self._lock:
            for key in [key for key in self._known if len(key) > 1 and key[0] not in paths]:
                del self._known[key]


NOTHING = Model([], (1.0, 1.0, 1.0))  # stands for one that isn't needed
MODELS = Models()
