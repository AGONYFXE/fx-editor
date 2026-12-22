"""Draws layers in 3D space with OpenGL: their light and shadows, how the camera
sees them, what is out of focus, and lights that can be seen themselves.

This is the only file that knows how that is done. The compositor hands over the
layers and gets one picture of each, as large as the whole result, which it then
puts together like any others. Another renderer would only have to replace this.

Flat layers first become a "sheet", the layer in its own pixels with its effects.
Light falls on the sheet, and then a formula finds for every pixel of the result
which place of the sheet is seen there. So their edges need no multisampling."""
import math
from dataclasses import dataclass

import moderngl
import numpy as np

from app.engine import stage_code as code
from app.engine.deep import Deep
from app.engine.models import Model
from app.project.model import Layer
from app.project.space import LENS, NEAR, LightNow, View, flat_through, toward

_ATLAS = 4096  # pixels of all shadow maps together
_LARGEST_TILE = 2048
_FAR = 60000.0  # what is further away from everything else throws no shadows
_MODEL_MOMENTS = 24  # of motion blur
_MARGIN = 0.97  # of a shadow map; the rest is for the soft edge
_IDLE = 240  # pictures after which a model leaves the graphics card


def _color(text: str) -> tuple[float, float, float]:
    """Linear."""
    parts = np.array([int(text[i:i + 2], 16) / 255 for i in (1, 3, 5)])
    return tuple(np.where(parts <= 0.04045, parts / 12.92, ((parts + 0.055) / 1.055) ** 2.4).tolist())


@dataclass
class Thing:
    """A layer in this picture."""
    layer: Layer  # as it is at that moment
    deep: Deep
    buf: tuple[float, float] = (0.0, 0.0)  # size of the sheet in pixels of the layer
    sheet: moderngl.Texture | None = None
    model: Model | None = None

    @property
    def matrix(self) -> np.ndarray:
        """From the corners of a model, or pixels of the sheet, to space."""
        if self.model is None:
            return self.deep.place
        return self.deep.place @ np.diag([self.layer.width, self.layer.height, self.layer.depth, 1.0])

    def corners(self) -> np.ndarray:
        """In space, 4 x n."""
        if self.model is None:
            x, y = self.buf[0] / 2, self.buf[1] / 2
            return self.deep.place @ np.array([(-x, x, -x, x), (-y, -y, y, y), (0, 0, 0, 0), (1, 1, 1, 1.0)])
        half = np.array([(x, y, z, 1) for x in (-0.5, 0.5) for y in (-0.5, 0.5) for z in (-0.5, 0.5)]).T
        return self.matrix @ half


class _Loaded:
    """A model on the graphics card."""

    def __init__(self, stage: "Stage", model: Model):
        context, self.used = stage.context, 0
        self._things, self.parts, self._images = [], [], {}
        for part in model.parts:
            points, faces = context.buffer(part.points.astype(np.float32).tobytes()), context.buffer(part.faces.astype(np.uint32).tobytes())
            draw = context.vertex_array(stage.programs["model"], [(points, "3f 3f 2f", "spot", "normal", "at")], faces)
            cast = context.vertex_array(stage.programs["cast_model"], [(points, "3f 20x", "spot")], faces)
            far = context.vertex_array(stage.programs["far_model"], [(points, "3f 20x", "spot")], faces)
            self._things += [draw, cast, far, points, faces]
            paint = part.paint
            self.parts.append((paint, draw, cast, far, [self._image(context, one) for one in (
                paint.image, paint.surface, paint.bumps, paint.glowing)]))
        self.parts.sort(key=lambda part: part[0].blended)  # what can be seen through comes last

    def _image(self, context, image: np.ndarray | None) -> moderngl.Texture | None:
        if image is None:
            return None
        if id(image) not in self._images:
            texture = context.texture((image.shape[1], image.shape[0]), 4, np.ascontiguousarray(image).tobytes())
            texture.build_mipmaps()
            texture.filter, texture.anisotropy = (moderngl.LINEAR_MIPMAP_LINEAR, moderngl.LINEAR), 8.0
            self._images[id(image)] = texture
            self._things.append(texture)
        return self._images[id(image)]

    def release(self) -> None:
        for thing in self._things:
            thing.release()


class Stage:
    """Lives in one OpenGL context."""

    def __init__(self, context: moderngl.Context, vertex: str):
        self.context = context
        self.programs = {name: context.program(vertex_shader=before or vertex, fragment_shader=after)
                         for name, (before, after) in code.PROGRAMS.items()}
        self._meshes = {name: context.vertex_array(program, []) for name, program in self.programs.items() if "model" not in name}
        self._white = context.texture((1, 1), 4, b"\xff" * 4)
        self._targets: dict[tuple, moderngl.Framebuffer] = {}  # by what they are for and how large they are
        self._used: set[tuple] = set()
        self._models: dict[int, tuple[Model, _Loaded]] = {}
        self._count = 0
        self.things: dict[int, Thing] = {}
        self._view: View | None = None
        self._size, self._area, self._shift, self._tiles, self._grid = (1, 1), (1, 1), (0.0, 0.0), {}, 1
        self._fits: dict[int, tuple] = {}
        self._lights: tuple[LightNow, ...] = ()

    # --- targets ---

    def _target(self, name, size, parts: int = 4, kind: str = "f2", depth: bool = False, samples: int = 0, levels: bool = False):
        key = name, size, parts, kind
        self._used.add(key)
        known = self._targets.get(key)
        if not known:
            texture = self.context.texture(size, parts, dtype=kind, samples=samples)
            if not samples:
                texture.repeat_x = texture.repeat_y = False
                if kind == "f4":
                    texture.filter = moderngl.NEAREST, moderngl.NEAREST
                elif levels:
                    texture.build_mipmaps()
                    texture.filter, texture.anisotropy = (moderngl.LINEAR_MIPMAP_LINEAR, moderngl.LINEAR), 16.0
            known = self._targets[key] = self.context.framebuffer(
                [texture], self.context.depth_renderbuffer(size, samples=samples) if depth else None)
        return known

    @staticmethod
    def _drop(target: moderngl.Framebuffer) -> None:
        for texture in target.color_attachments:
            texture.release()
        if target.depth_attachment:
            target.depth_attachment.release()
        target.release()

    def tidy(self) -> None:
        """After each picture."""
        for key in self._targets.keys() - self._used:
            self._drop(self._targets.pop(key))
        self._used.clear()
        self.things = {}
        self._count += 1
        for number in [number for number, (_, loaded) in self._models.items() if self._count - loaded.used > _IDLE]:
            self._models.pop(number)[1].release()

    def release(self) -> None:
        for target in self._targets.values():
            self._drop(target)
        for _, loaded in self._models.values():
            loaded.release()
        self._targets, self._models = {}, {}
        for thing in (*self._meshes.values(), *self.programs.values(), self._white):
            thing.release()

    # --- small helpers ---

    @staticmethod
    def _set(program: moderngl.Program, **values) -> None:
        for name, value in values.items():
            place = program.get(name, None)
            if place is None:  # the graphics driver left it out, as it makes no difference
                continue
            count = place.array_length  # shorter if the program only looks at the first ones
            if count > 1 or isinstance(value, list):
                value = value[:count] if count > 1 else value[0]
            if isinstance(value, np.ndarray):  # matrices: columns first, as OpenGL wants them
                square = value.ndim > 1 and value.shape[-1] == value.shape[-2]
                place.write(np.asarray(np.swapaxes(value, -1, -2) if square else value, np.float32).tobytes()[:count * place.dimension * 4])
            else:
                place.value = value

    def _run(self, name: str, target: moderngl.Framebuffer, textures: dict[str, moderngl.Texture], **values) -> moderngl.Texture:
        """Draws the whole target."""
        program = self.programs[name]
        for number, (key, texture) in enumerate(textures.items()):
            texture.use(number)
            self._set(program, **{key: number})
        self._set(program, **values)
        target.use()
        self._meshes[name].render(moderngl.TRIANGLES, 3)
        return target.color_attachments[0]

    # --- what there is ---

    def begin(self, view: View, size: tuple[int, int], area, shift) -> None:
        """`area` and `shift`: what is drawn around the project's picture counts as well."""
        self.things, self._view, self._size, self._area, self._shift = {}, view, size, area, shift
        self._lights = view.lights

    def add_sheet(self, layer: Layer, deep: Deep, texture: moderngl.Texture, buf) -> None:
        target = self._target(("sheet", layer.id), texture.size, levels=True)
        self._run("copy", target, {"first": texture})
        self.things[layer.id] = Thing(layer, deep, buf, target.color_attachments[0])

    def add_model(self, layer: Layer, deep: Deep, model: Model) -> None:
        known = self._models.get(id(model))
        if not known:
            known = self._models[id(model)] = model, _Loaded(self, model)
        known[1].used = self._count
        self.things[layer.id] = Thing(layer, deep, model=model)

    # --- light ---

    def light_up(self) -> None:
        """Once all things are there."""
        self._make_shadows()
        for thing in self.things.values():
            if thing.sheet is None:
                continue
            layer, lit = thing.layer, self._view.lit and thing.layer.matter.lit
            if lit or layer.lit_up > 0:
                target = self._target(("lit", layer.id), thing.sheet.size, levels=True)
                program = self.programs["sheet"]
                self._set_lights(program, 5, self._lights if lit else (), layer.matter.takes)
                self._set(program, place4=thing.deep.place, buf=thing.buf, eye=tuple(self._eye()), lit=lit, shine=layer.shine / 100,
                          metal=layer.metal / 100, lit_up=layer.lit_up / 100)
                self._run("sheet", target, {"first": thing.sheet})
                thing.sheet = target.color_attachments[0]
            thing.sheet.build_mipmaps()
            thing.sheet.filter = moderngl.LINEAR_MIPMAP_LINEAR, moderngl.LINEAR

    def _eye(self) -> np.ndarray:
        return np.linalg.inv(self._view.matrix)[:3, 3]

    def _set_lights(self, program: moderngl.Program, unit: int, lights, takes: bool = True) -> None:
        count = 8
        table = np.zeros((count, 3)), np.zeros((count, 3)), np.zeros((count, 3)), np.zeros((count, 4)), np.zeros((count, 4)), np.tile(np.eye(3), (count, 1, 1))
        places, ways, colors, more, fits, turns = table
        kinds, falls, tiles, shades = [0] * count, [0] * count, [-1] * count, [0.0] * count
        for i, light in enumerate(lights):
            places[i], ways[i], colors[i] = light.place, light.way, light.color
            outer = math.radians(light.cone / 2)
            more[i] = light.range, math.cos(outer), math.cos(outer * (1 - 0.98 * light.cone_soft)) + 1e-5, light.shade_soft
            kinds[i], falls[i] = ("point", "spot", "sun", "ambient").index(light.kind), ("none", "smooth", "real").index(light.falloff)
            if light.id in self._tiles:
                tiles[i], shades[i] = self._tiles[light.id], light.shade if takes else 0.0
                fits[i], turns[i] = self._fits[light.id]
        self._shadow_map().use(unit)
        self._set(program, lights=len(lights), l_kind=kinds, l_fall=falls, l_tile=tiles, l_shade=shades, l_place=places, l_way=ways,
                  l_color=colors, l_more=more, l_fit=fits, l_turn=turns, shadows=unit, grid=self._grid)

    def _shadow_map(self) -> moderngl.Texture:
        return self._target("shadows", (self._grid * self._tile(), ) * 2, 1, "f4", depth=True).color_attachments[0] if self._tiles else self._white

    def _tile(self) -> int:
        return min(_ATLAS // self._grid, _LARGEST_TILE)

    def _make_shadows(self) -> None:
        """What each light sees, as distances."""
        self._tiles, self._fits = {}, {}
        glowing = {thing.id for thing in self._lights if thing.id in self._rays}
        wanted = [light for light in self._lights if light.kind != "ambient" and (light.shade > 0 or light.id in glowing) and max(light.color) > 0]
        casters = [thing for thing in self.things.values() if thing.layer.matter.casts and thing.layer.opacity > 0]
        if not wanted or not casters:
            return
        count = 0
        for light in wanted:
            self._tiles[light.id] = count
            count += 6 if light.kind == "point" else 1
        self._grid = math.ceil(math.sqrt(count) - 1e-9)
        side, corners = self._tile(), np.hstack([thing.corners()[:3] for thing in self.things.values()]).T
        near = corners[np.linalg.norm(corners - np.median(corners, 0), axis=1) < _FAR]
        low, high = near.min(0), near.max(0)
        middle, radius = (low + high) / 2, float(np.linalg.norm(high - low)) / 2 + 1
        target = self._target("shadows", (self._grid * side,) * 2, 1, "f4", depth=True)
        target.use()
        target.clear(1e9, 1e9, 1e9, 1e9, depth=1.0)
        self.context.enable_only(moderngl.DEPTH_TEST)
        for light in wanted:
            turn = toward((0, 0, 0), light.way)[:3, :3]
            place, far = np.array(light.place), float(np.linalg.norm(corners - light.place, axis=1).max()) + 10
            if light.kind == "sun":
                self._fits[light.id] = (*middle, radius), turn
                faces = [np.vstack([np.append(turn[:, 0], -turn[:, 0] @ middle) / radius, np.append(turn[:, 1], -turn[:, 1] @ middle) / radius,
                                    np.append(turn[:, 2], -turn[:, 2] @ middle + radius), (0, 0, 0, 1.0)])]
                far = 2 * radius
            elif light.kind == "spot":
                grown = _MARGIN / math.tan(math.radians(light.cone / 2))
                self._fits[light.id] = (grown, 0, 0, 0), turn
                faces = [self._face(turn[:, 0] * grown, turn[:, 1] * grown, turn[:, 2], place)]
            else:
                self._fits[light.id] = (_MARGIN, 0, 0, 0), np.eye(3)
                axes = np.eye(3)
                faces = [self._face(axes[(a + 1) % 3] * _MARGIN, axes[(a + 2) % 3] * _MARGIN, axes[a] * sign, place)
                         for a in range(3) for sign in (1, -1)]
            for number, face in enumerate(faces, self._tiles[light.id]):
                target.viewport = target.scissor = (number % self._grid * side, number // self._grid * side, side, side)
                for thing in casters:
                    self._cast(thing, face, far, light.kind == "sun")
        target.viewport, target.scissor = (0, 0, *target.size), None
        self.context.disable(moderngl.DEPTH_TEST)

    @staticmethod
    def _face(x, y, z, place) -> np.ndarray:
        """Rows: across, down, distance, and what to divide by."""
        rows = [np.append(row, -row @ place) for row in (x, y, z)]
        return np.vstack([*rows, rows[2]])

    def _cast(self, thing: Thing, face: np.ndarray, far: float, even: bool) -> None:
        values = {"seen": face @ thing.matrix, "far": far, "even": even, "opacity": thing.layer.opacity / 100}
        if thing.model is None:
            program = self.programs["cast_sheet"]
            thing.sheet.use(0)
            self._set(program, first=0, buf=thing.buf, **values)
            self._meshes["cast_sheet"].render(moderngl.TRIANGLE_STRIP, 4)
            return
        program = self.programs["cast_model"]
        clear = thing.layer.clear / 100
        for paint, _, cast, _, _ in self._models[id(thing.model)][1].parts:
            self._set(program, **{**values, "opacity": values["opacity"] * (1 - clear) * (paint.color[3] if paint.blended else 1.0)})
            cast.render(moderngl.TRIANGLES)

    # --- the picture ---

    _rays: frozenset[int] = frozenset()

    def set_rays(self, lights) -> None:
        """Lights with rays, which need to know what is in their way. Before light_up()."""
        self._rays = frozenset(lights)

    def start(self) -> None:
        """Nothing is in front of anything yet."""
        self._scene().clear(1e9, 1e9, 1e9, 1e9)

    def _scene(self) -> moderngl.Framebuffer:
        return self._target("scene", self._size, 1, "f4")

    def _moved(self, matrix: np.ndarray) -> np.ndarray:
        """Counted from the corner of everything that is drawn."""
        move = np.eye(4)
        move[0, 3], move[1, 3] = self._shift
        return move @ matrix

    def order(self, ids: list[int]) -> list[int]:
        """The same things, those that are further away first. In one plane the order of the layers counts."""
        seen = {number: self.things[number] for number in ids}
        far, planes = {}, []
        for number, thing in seen.items():
            place = self._view.matrix @ thing.deep.place
            middle = place[:3, 3] if thing.model is None else (self._view.matrix @ thing.matrix)[:3, 3]
            far[number] = float(middle[2])
            if thing.model is not None:
                continue
            normal = np.cross(place[:3, 0], place[:3, 1])
            normal /= max(np.linalg.norm(normal), 1e-12)
            for own, point, members in planes:
                if abs(own @ normal) > 0.99999 and abs(own @ (middle - point)) < 0.5:
                    members.append(number)
                    break
            else:
                planes.append((normal, middle, [number]))
        for _, _, members in planes:
            depth = sum(far[number] for number in members) / len(members)
            far.update(dict.fromkeys(members, depth))
        return sorted(ids, key=lambda number: -far[number])  # sorting keeps the order of equal ones

    def draw(self, number: int) -> tuple[moderngl.Texture, moderngl.Texture]:
        """One thing as it is seen, as large as the whole result, premultiplied. Also how far away it is."""
        thing = self.things[number]
        return self._draw_model(thing) if thing.model else self._draw_sheet(thing)

    def finish(self, number: int, picture: moderngl.Texture, depths: moderngl.Texture) -> moderngl.Texture:
        """After its effects: hides what is behind it, and takes it out of focus."""
        thing, view = self.things[number], self._view
        if thing.layer.opacity > 50:
            self.context.enable(moderngl.BLEND)
            self.context.blend_equation = moderngl.MIN
            self._run("settle", self._scene(), {"first": picture, "depths": depths})
            self.context.blend_equation = moderngl.FUNC_ADD
            self.context.disable(moderngl.BLEND)
        if view.focus <= 0 or view.aperture <= 0:
            return picture
        ratio = self._size[0] / self._area[0]
        distances = np.maximum((view.matrix @ thing.corners())[2], NEAR)
        most = 0.12 * max(view.area)
        # The distance in focus can lie between the corners; only the largest blur counts here.
        if min(view.aperture * float(abs(1 - view.focus / distances).max()), most) * ratio < 0.4:
            return picture
        source = self._target("focus", self._size, levels=True)
        texture = self._run("copy", source, {"first": picture})
        texture.build_mipmaps()
        texture.filter = moderngl.LINEAR_MIPMAP_LINEAR, moderngl.LINEAR
        return self._run("focus", self._target("blurred", self._size), {"first": texture, "depths": depths}, focus=view.focus,
                         aperture=view.aperture * ratio, most=most * ratio, dots=self._size)

    def _draw_sheet(self, thing: Thing) -> tuple[moderngl.Texture, moderngl.Texture]:
        deep, pick = thing.deep, np.ix_([0, 1, 3], [0, 1, 3])
        forms = [self._moved(one)[pick] for one in (deep.trail or (deep.seen,))]
        count = 1
        if len(forms) > 1:
            count = min(max(2, math.ceil(self._way(forms, thing.buf)) + 8), 256)
        middle = self._moved(deep.seen)[pick]
        poses = np.array(forms + [forms[-1]] * (17 - len(forms)))
        values = dict(area=self._area, dots=self._size, size=thing.buf, poses=poses, count=count, back=np.linalg.inv(middle), near=NEAR)
        depths = self._run("plane", self._target("depths", self._size, 1, "f4"), {}, **values)
        return self._run("flat", self._target("seen", self._size), {"first": thing.sheet, "scene": self._scene().color_attachments[0]},
                         **values), depths

    def _way(self, forms, size) -> float:
        """The longest way of a corner while the shutter is open, in pixels of the result."""
        corners = np.array([(x * size[0] / 2, y * size[1] / 2, 1) for x in (-1, 1) for y in (-1, 1)]).T
        places = np.array([form @ corners for form in forms])
        places = places[:, :2] / np.maximum(places[:, 2:], NEAR)
        return float(np.hypot(*np.moveaxis(np.diff(places, axis=0), 1, 0)).sum(0).max()) * self._size[0] / self._area[0]

    def _studio(self) -> tuple[LightNow, ...]:
        """Models need light to be seen at all. Without lights of the user these are there."""
        back = np.linalg.inv(self._view.matrix)[:3, :3]
        return tuple(LightNow(0, "sun", (0.0, 0.0, 0.0), tuple(back @ np.array(way) / np.linalg.norm(way)), color, "none", 1.0, 60.0, 0.5, 0.0, 0.0, 1.0)
                     for way, color in (((0.55, 0.75, 0.8), (0.75, 0.74, 0.72)), ((-0.8, 0.1, 0.5), (0.16, 0.18, 0.22))))

    def _draw_model(self, thing: Thing) -> tuple[moderngl.Texture, moderngl.Texture]:
        context, layer, view = self.context, thing.layer, self._view
        loaded, scale = self._models[id(thing.model)][1], np.diag([layer.width, layer.height, layer.depth, 1.0])
        distances = (view.matrix @ thing.corners())[2]
        ends = max(float(distances.min()) * 0.98 - 2, NEAR), max(float(distances.max()) * 1.02 + 2, NEAR + 1)
        box = np.array([(x, y, z, 1) for x in (-0.5, 0.5) for y in (-0.5, 0.5) for z in (-0.5, 0.5)]).T
        forms = [self._moved(one) @ scale for one in (thing.deep.trail or (thing.deep.seen,))]
        if len(forms) > 1:
            places = np.array([form @ box for form in forms])
            places = places[:, :2] / np.maximum(places[:, 3:], NEAR)
            way = float(np.hypot(*np.moveaxis(np.diff(places, axis=0), 1, 0)).sum(0).max()) * self._size[0] / self._area[0]
            count = min(max(1, math.ceil(way)), _MODEL_MOMENTS)
            at = (np.arange(count) + 0.5) / count * (len(forms) - 1)
            first = np.minimum(at.astype(int), len(forms) - 2)
            forms = [forms[i] + (forms[i + 1] - forms[i]) * (place - i) for i, place in zip(first, at)]
            ends = max(min(ends[0], min(float((form @ box)[3].min()) for form in forms) * 0.98 - 2), NEAR), \
                max(ends[1], max(float((form @ box)[3].max()) for form in forms) * 1.02 + 2)
        program, lights = self.programs["model"], self._lights if view.lit and layer.matter.lit else self._studio()
        self._set_lights(program, 6, lights, layer.matter.takes)
        strength = min(1.0, sum(max(light.color) for light in lights if light.kind != "ambient"))
        around = np.sum([light.color for light in lights if light.kind == "ambient"], axis=0) if any(
            light.kind == "ambient" for light in lights) else np.zeros(3)
        glance = np.array([1.0, 1.0, 1.0]) if lights is not self._lights else 0.3 * strength * self._tint(lights) + around
        linear = self.deep_turn(thing)
        self._set(program, matrix=thing.matrix, turn=linear, dots=self._size, area=self._area, eye=tuple(self._eye()),
                  camera=view.matrix[:3, :3], ends=ends, scene=4, shine=layer.shine / 100, more_metal=layer.metal / 100,
                  lit_up=layer.lit_up / 100, clear=layer.clear / 100, glance=tuple(np.maximum(glance, 0.0)),
                  fill=0.35 if lights is not self._lights else 0.12 * strength)
        drawn, flat = self._target("model", self._size, depth=True, samples=min(4, context.max_samples)), self._target("seen", self._size)
        total = self._target("sum", self._size) if len(forms) > 1 else None
        if total:
            total.clear(0, 0, 0, 0)
        glass = layer.clear > 0
        for form in forms:
            self._scene().color_attachments[0].use(4)
            drawn.use()
            drawn.clear(0, 0, 0, 0, depth=1.0)
            self._set(program, seen=form)
            context.enable_only(moderngl.DEPTH_TEST | moderngl.BLEND)
            context.blend_func = moderngl.ONE, moderngl.ONE_MINUS_SRC_ALPHA
            for side in ((-1, 1) if glass else (0,)):
                if side == 1:
                    self._clear_depth(drawn)
                for paint, mesh, _, _, images in loaded.parts:
                    self._set_paint(program, paint, images, layer.matter.color, side)
                    mesh.render(moderngl.TRIANGLES)
            context.disable(moderngl.DEPTH_TEST | moderngl.BLEND)
            context.copy_framebuffer(flat, drawn)
            if total:
                context.enable(moderngl.BLEND)
                context.blend_func = moderngl.ONE, moderngl.ONE
                self._run("copy", total, {"first": flat.color_attachments[0]}, part=1 / len(forms))
                context.disable(moderngl.BLEND)
                self._set(self.programs["copy"], part=1.0)
        depths = self._target("depths", self._size, 1, "f4", depth=True)
        middle = float((view.matrix @ thing.matrix)[2, 3])
        depths.use()
        depths.clear(middle, middle, middle, middle, depth=1.0)
        context.enable(moderngl.DEPTH_TEST)
        self._set(self.programs["far_model"], seen=self._moved(thing.deep.seen) @ scale, dots=self._size, area=self._area, ends=ends)
        for _, _, _, far, _ in loaded.parts:
            far.render(moderngl.TRIANGLES)
        context.disable(moderngl.DEPTH_TEST)
        return (total or flat).color_attachments[0], depths.color_attachments[0]

    @staticmethod
    def deep_turn(thing: Thing) -> np.ndarray:
        """For the normals of a model."""
        linear = thing.deep.place[:3, :3]
        sizes = np.maximum(np.linalg.norm(linear, axis=0), 1e-9)
        return linear / sizes / sizes

    def _clear_depth(self, target: moderngl.Framebuffer) -> None:
        """Keeps the colors."""
        target.color_mask = (False,) * 4
        target.clear(depth=1.0)
        target.color_mask = (True,) * 4

    @staticmethod
    def _tint(lights) -> np.ndarray:
        total = np.sum([np.maximum(light.color, 0.0) for light in lights], axis=0) if lights else np.ones(3)
        return total / max(total.max(), 1e-6)

    def _set_paint(self, program, paint, images, color: str, side: int) -> None:
        for number, image in enumerate(images):
            (image or self._white).use(number)
        base = (*_color(color), paint.color[3]) if color else paint.color
        self._set(program, base=base, metal=paint.metal, rough=paint.rough, own_glow=paint.glow, cut=paint.cut, side=side,
                  image=0, surface=1, bumps=2, glowing=3, has=tuple(int(image is not None) for image in images))

    # --- lights that are seen ---

    def glow(self, layer: Layer, deep: Deep) -> list[moderngl.Texture]:
        """What to add to the picture for a light, after everything that could hide it."""
        light, view, result = deep.light, self._view, []
        if not light or max(light.color) <= 0:
            return result
        scene = {"scene": self._scene().color_attachments[0]}
        seen = self._moved(deep.seen)[[0, 1, 3], 3]
        if layer.flare > 0 and light.kind != "sun" and seen[2] > NEAR:
            size = layer.flare_size * view.zoom / seen[2]
            result.append(self._run("glow", self._target(("glow", layer.id), self._size), scene, area=self._area,
                                    middle=tuple(seen[:2] / seen[2]), far=float(seen[2]), size=size, color=light.color, power=layer.flare / 100))
        if layer.rays > 0:
            half = tuple(max(1, side // 2) for side in self._size)
            program = self.programs["rays"]
            self._set_lights(program, 5, (light,))
            back = np.linalg.inv(view.matrix)
            self._set(program, area=self._area, shift=(self._shift[0] + view.area[0] / 2, self._shift[1] + view.area[1] / 2), zoom=view.zoom,
                      turn=back[:3, :3], eye=tuple(back[:3, 3]), power=layer.rays / 100, reach=layer.rays_size)
            rough = self._run("rays", self._target(("rays", layer.id), half), scene)
            result.append(self._run("smooth", self._target(("smooth", layer.id), half), {"first": rough}, dots=half))
        return result


def facing(deep: Deep) -> bool:
    """Is there anything to see of a flat layer? Not if the camera looks along it."""
    form = flat_through(deep.view.matrix, deep.view.zoom, deep.view.area, deep.place)
    size = np.linalg.norm(deep.place[:3, :2], axis=0)
    if size.min() < 1e-5:
        return False
    return abs(np.linalg.det(form)) > 1e-9 * deep.view.zoom ** 2 * size.prod() * LENS
