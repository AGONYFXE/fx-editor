"""What a project consists of. Nothing here ever changes in place: every edit
makes a new Project, which is what makes undo simple and safe.

Kinds of time:
  project time   a moment on the timeline
  source time    a moment in the original file
  A layer shows its source from `first` to `last`, beginning at `start` on the
  timeline. Its speed decides how much timeline that takes.
  footage time   the moment of the file that is seen and heard. The same as source time, unless
  the clip has a time remap: keyframes in source time whose values are footage time. All other
  keyframes stay in source time, so they don't move when the footage runs backward or stands still.
"""
import dataclasses
import math
from bisect import bisect_left, bisect_right
from dataclasses import dataclass, field
from functools import cached_property, lru_cache

import numpy as np

from app.effects.model import Effect, Key, put_key, value_at, values_over
from app.roto.model import Roto
from app.timeline.speed import MAX_SPEED, Keyframe, SpeedCurve

BLENDS = (
    ("normal", "Normal"), ("darken", "Darken"), ("multiply", "Multiply"), ("color_burn", "Color Burn"),
    ("linear_burn", "Linear Burn"), ("lighten", "Lighten"), ("screen", "Screen"), ("color_dodge", "Color Dodge"),
    ("add", "Add (Linear Dodge)"), ("overlay", "Overlay"), ("soft_light", "Soft Light"),
    ("hard_light", "Hard Light"), ("vivid_light", "Vivid Light"), ("linear_light", "Linear Light"),
    ("pin_light", "Pin Light"), ("hard_mix", "Hard Mix"), ("difference", "Difference"),
    ("exclusion", "Exclusion"), ("subtract", "Subtract"), ("divide", "Divide"), ("hue", "Hue"),
    ("saturation", "Saturation"), ("color", "Color"), ("luminosity", "Luminosity"))
BLEND_KEYS = tuple(key for key, _ in BLENDS)
# What can have keyframes besides speed and effects: name, lowest, highest, unit, decimals.
MOVES = {
    "x": ("Position X", -30000.0, 30000.0, " px", 1), "y": ("Position Y", -30000.0, 30000.0, " px", 1),
    "scale_x": ("Scale W", -5000.0, 5000.0, " %", 1), "scale_y": ("Scale H", -5000.0, 5000.0, " %", 1),
    "rotation": ("Rotation", -3600.0, 3600.0, "°", 1), "opacity": ("Opacity", 0.0, 100.0, " %", 1),
    "crop_left": ("Crop left", 0.0, 99.0, " %", 1), "crop_right": ("Crop right", 0.0, 99.0, " %", 1),
    "crop_top": ("Crop top", 0.0, 99.0, " %", 1), "crop_bottom": ("Crop bottom", 0.0, 99.0, " %", 1),
    "volume": ("Volume", 0.0, 400.0, " %", 0),
    "mask_feather": ("Mask feather", 0.0, 200.0, " px", 1), "mask_smooth": ("Mask smooth", 0.0, 50.0, " px", 1),
    "mask_grow": ("Mask grow", -100.0, 100.0, " px", 1), "mask_steady": ("Mask steady", 0.0, 100.0, " %", 0),
    "mask_clean": ("Mask color cleaning", 0.0, 100.0, " %", 0),
    # In 3D space, see space.py
    "z": ("Position Z", -100000.0, 100000.0, " px", 1),
    "turn_x": ("X Rotation", -3600.0, 3600.0, "\u00b0", 1), "turn_y": ("Y Rotation", -3600.0, 3600.0, "\u00b0", 1),
    "anchor_x": ("Anchor X", -30000.0, 30000.0, " px", 1), "anchor_y": ("Anchor Y", -30000.0, 30000.0, " px", 1),
    "anchor_z": ("Anchor Z", -30000.0, 30000.0, " px", 1),
    "aim_x": ("Aim X", -30000.0, 30000.0, " px", 1), "aim_y": ("Aim Y", -30000.0, 30000.0, " px", 1),
    "aim_z": ("Aim Z", -100000.0, 100000.0, " px", 1),
    "shine": ("Shine", 0.0, 100.0, " %", 1), "metal": ("Metal", 0.0, 100.0, " %", 1),
    "lit_up": ("Own light", 0.0, 1000.0, " %", 1), "clear": ("See-through", 0.0, 100.0, " %", 1),
    "cam_zoom": ("Zoom", 20.0, 100000.0, " px", 1), "focus": ("Focus Distance", 1.0, 100000.0, " px", 1),
    "aperture": ("Blur Strength", 0.0, 2000.0, " px", 1),
    "power": ("Intensity", -400.0, 2000.0, " %", 1), "range": ("Range", 1.0, 100000.0, " px", 1),
    "cone": ("Cone Angle", 1.0, 160.0, "\u00b0", 1), "cone_soft": ("Cone Feather", 0.0, 100.0, " %", 1),
    "shade": ("Shadow Strength", 0.0, 100.0, " %", 1), "shade_soft": ("Shadow Softness", 0.0, 1000.0, " px", 1),
    "flicker": ("Flicker", 0.0, 100.0, " %", 1), "flicker_rate": ("Flicker Speed", 0.1, 60.0, " /s", 2),
    "flare": ("Glow", 0.0, 400.0, " %", 1), "flare_size": ("Glow Size", 1.0, 5000.0, " px", 1),
    "rays": ("Light Rays", 0.0, 400.0, " %", 1), "rays_size": ("Ray Length", 1.0, 10000.0, " px", 1),
    # Solids
    "edge_soft": ("Edge Feather", 0.0, 2000.0, " px", 1), "round": ("Roundness", 0.0, 100.0, " %", 1),
    "inner": ("Inner Size", 0.0, 99.0, " %", 1), "paint_turn": ("Gradient Angle", -3600.0, 3600.0, "\u00b0", 1)}
# adjust: its effects change everything below; comp: see comps.py; the last three are always in 3D space
KINDS = ("video", "image", "audio", "text", "adjust", "comp", "solid", "model", "camera", "light")
STILL_S = 5.0  # how long a new picture or text lasts
_SAME_SCALE = 0.05  # percent
TINY = 1e-6
_LONGER = 3600.0  # seconds that a clip with a time remap can go on after its file


TEXT_MOVES = (("", "All at once"), ("fade", "Fade"), ("type", "Typewriter"), ("up", "Slide up"), ("down", "Slide down"),
              ("left", "Slide left"), ("right", "Slide right"), ("blur", "Blur"), ("grow", "Grow"), ("shrink", "Shrink"),
              ("spin", "Spin"))
TEXT_PIECES = (("letter", "Letters"), ("word", "Words"), ("line", "Lines"))
TEXT_ORDERS = (("forward", "First to last"), ("backward", "Last to first"), ("middle", "From the middle"),
               ("random", "Random"))


@dataclass(frozen=True)
class TextStyle:
    text: str = "Your text"
    font: str = "Montserrat"
    size: float = 120.0  # pixels in the project's picture
    bold: bool = True
    italic: bool = False
    color: str = "#ffffff"
    align: str = "center"  # left, center or right
    spacing: float = 0.0  # extra room between letters, in percent
    leading: float = 1.0  # line height
    outline: float = 0.0
    outline_color: str = "#000000"
    shadow: bool = False
    appear: str = ""  # how it comes piece by piece, a name in TEXT_MOVES
    vanish: str = ""
    piece: str = "letter"
    order: str = "forward"
    appear_s: float = 1.0  # seconds until the last piece is there
    vanish_s: float = 1.0
    overlap: float = 60.0  # percent: how much the pieces move at the same time
    travel: float = 60.0  # percent of the text size


SHAPES = (("full", "Full Frame"), ("circle", "Circle"), ("box", "Rectangle"), ("polygon", "Triangle / Polygon"), ("star", "Star"),
          ("ring", "Ring"), ("line", "Line"))
PAINTS = (("color", "One Color"), ("linear", "Linear Gradient"), ("radial", "Radial Gradient"))
LIGHTS = (("point", "Point"), ("spot", "Spot"), ("sun", "Sun"), ("ambient", "Ambient"))
FALLOFFS = (("none", "None"), ("smooth", "Smooth, up to its range"), ("real", "Realistic"))
FORMS = (("cube", "Cube"), ("sphere", "Sphere"), ("cylinder", "Cylinder"), ("plane", "Plane"))


@dataclass(frozen=True)
class Solid:
    """A shape of the app's own. Its numbers with keyframes are in the layer."""
    shape: str = "full"
    paint: str = "color"
    color: str = "#e02433"
    second: str = "#2a0709"  # where a gradient ends
    invert: bool = False  # everything but the shape
    points: int = 3  # corners of a polygon or tips of a star


@dataclass(frozen=True)
class Matter:
    """How a layer in 3D space takes light."""
    lit: bool = True  # lights change it
    casts: bool = True  # it throws shadows
    takes: bool = True  # shadows fall on it
    color: str = ""  # of a model; empty: the colors of its file


@dataclass(frozen=True)
class Light:
    kind: str = "point"
    color: str = "#ffffff"
    falloff: str = "none"
    shadows: bool = True
    aims: bool = True  # spot and sun: at the point that it aims at, instead of by rotation


@dataclass(frozen=True)
class Camera:
    aims: bool = True
    blurs: bool = False  # what is out of focus


@dataclass(frozen=True)
class Track:
    """Where a target is: places on the layer, in its own pixels from its
    middle, at moments of the source. There is always at least one."""
    times: tuple[float, ...]
    x: tuple[float, ...]
    y: tuple[float, ...]

    def __hash__(self):  # the standard one goes through all numbers every time
        return hash((len(self.times), self.times[0], self.times[-1], self.x[0], self.x[-1], self.y[0], self.y[-1]))

    @cached_property
    def arrays(self) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        return np.array(self.times), np.array(self.x), np.array(self.y)

    def merged(self, new: "Track", frame: float) -> "Track":
        """The new places take over where there are any."""
        begin, end = new.times[0] - frame / 2, new.times[-1] + frame / 2
        low, high = bisect_left(self.times, begin), bisect_right(self.times, end)
        return Track(*(old[:low] + fresh + old[high:] for old, fresh in (
            (self.times, new.times), (self.x, new.x), (self.y, new.y))))

    def part(self, begin: float, end: float) -> "Track | None":
        low, high = bisect_left(self.times, begin), bisect_right(self.times, end)
        return Track(self.times[low:high], self.x[low:high], self.y[low:high]) if high > low else None


@dataclass(frozen=True)
class Target:
    """Something in the picture to follow."""
    id: int
    track: Track
    half: float = 30.0  # half the size of the pattern to look for
    search: float = 80.0  # half the size of the area to look in

    @property
    def tracked(self) -> bool:
        return len(self.track.times) > 1


@dataclass(frozen=True)
class Steady:
    """How a clip is stabilized with its targets."""
    mode: str = ""  # lock: the targets stand still; smooth: only the shaking goes
    smooth: float = 1.0  # seconds
    rotation: bool = True  # these two need at least two targets
    scale: bool = False
    fill: bool = True  # zoom in until no edges show


@dataclass(frozen=True)
class Follow:
    """What a layer is attached to. Its position then counts from the target."""
    layer: int
    target: int
    turn: bool = False  # also turn and grow, for clips with two or more targets
    time: float = 0.0  # moment of the followed clip at which it had its own size


@dataclass(frozen=True)
class Link:
    """The layer that another one is linked to, and what comes from it."""
    layer: int
    place: bool = True
    size: bool = True
    turn: bool = True
    opacity: bool = False
    crop: bool = False
    fit: bool = True  # equally large in the picture, instead of the same percentage
    own_time: bool = False  # both count from their own beginning, instead of the same moment
    after: float = 0.0  # seconds after the beginning, for the second half of a split layer
    # Where the leader was when both were linked: the first two rows of its matrix, from the middle of the picture.
    # The layer moves along from there, with numbers of its own. Empty: it is exactly where the leader is.
    rest: tuple[float, ...] = ()
    rest3: tuple[float, ...] = ()  # the same in 3D space: three rows of four numbers


LINK_PARTS = (("place", "Position", ("x", "y", "z")), ("size", "Scale", ("scale_x", "scale_y")),
              ("turn", "Rotation", ("rotation", "turn_x", "turn_y")),
              ("opacity", "Opacity", ("opacity",)), ("crop", "Crop", ("crop_left", "crop_right", "crop_top", "crop_bottom")))
STEADY_MODES = ("", "lock", "smooth")
MAX_TARGETS = 8


@lru_cache(512)
def _table(curve: SpeedCurve, length: float):
    return curve.table(0.0, length)


@lru_cache(128)
def _plain_table(curve: SpeedCurve, length: float):
    return tuple(tuple(map(float, part)) for part in _table(curve, length))


@dataclass(frozen=True)
class Layer:
    id: int
    kind: str
    name: str
    path: str = ""
    start: float = 0.0
    first: float = 0.0
    last: float = STILL_S
    media_length: float = 0.0  # 0: endless, like a picture
    width: int = 0
    height: int = 0
    rate: float = 0.0
    has_sound: bool = False
    speed: float = 1.0
    ramp: bool = False
    keys: tuple[Keyframe, ...] = ()
    flow: bool = False
    blend_frames: bool = False  # slowed without Optical Flow: mix frames instead of repeating them
    visible: bool = True
    audible: bool = True
    volume: float = 100.0  # percent
    x: float = 0.0  # from the middle of the picture
    y: float = 0.0
    scale_x: float = 100.0  # percent; negative mirrors
    scale_y: float = 100.0
    even: bool = True  # keeps its proportions: one scale, and scale_y always follows scale_x
    rotation: float = 0.0
    opacity: float = 100.0
    crop_left: float = 0.0  # percent of the layer's own size
    crop_top: float = 0.0
    crop_right: float = 0.0
    crop_bottom: float = 0.0
    blend: str = "normal"
    text: TextStyle | None = None
    targets: tuple[Target, ...] = ()
    steady: Steady = Steady()
    follow: Follow | None = None
    link: Link | None = None
    effects: tuple[Effect, ...] = ()  # the first one is applied first
    roto: Roto | None = None
    mask_feather: float = 0.0  # the edge of the Roto Brush, in pixels of the layer
    mask_smooth: float = 0.0
    mask_grow: float = 0.0
    mask_steady: float = 0.0  # percent
    mask_clean: float = 0.0
    moves: tuple[tuple[str, tuple[Key, ...]], ...] = ()  # keyframes of the names in MOVES, in source time
    comp: int = 0  # the comp that it shows
    motion_blur: bool = False  # while its keyframes move it
    remap: tuple[Key, ...] = ()  # time remap: which moment of the file is seen when
    deep: bool = False  # in 3D space
    z: float = 0.0  # away from the viewer
    turn_x: float = 0.0
    turn_y: float = 0.0
    anchor_x: float = 0.0  # what it turns around, from its middle
    anchor_y: float = 0.0
    anchor_z: float = 0.0
    matter: Matter = Matter()
    shine: float = 0.0
    metal: float = 0.0
    lit_up: float = 0.0
    clear: float = 0.0
    form: str = ""  # of a model without a file, a name in FORMS
    depth: float = 0.0  # of a model, in pixels
    camera: Camera | None = None
    light: Light | None = None
    aim_x: float = 0.0  # where a camera or light looks, like a position
    aim_y: float = 0.0
    aim_z: float = 0.0
    cam_zoom: float = 2666.7  # at this distance a layer has its normal size
    focus: float = 2666.7
    aperture: float = 40.0
    power: float = 100.0
    range: float = 1500.0
    cone: float = 60.0
    cone_soft: float = 50.0
    shade: float = 70.0
    shade_soft: float = 40.0
    flicker: float = 0.0
    flicker_rate: float = 8.0
    flare: float = 0.0
    flare_size: float = 250.0
    rays: float = 0.0
    rays_size: float = 900.0
    solid: Solid | None = None
    edge_soft: float = 0.0
    round: float = 0.0
    inner: float = 60.0
    paint_turn: float = 90.0

    def target(self, target_id: int) -> Target | None:
        return next((target for target in self.targets if target.id == target_id), None)

    @property
    def linked_names(self) -> tuple[str, ...]:
        """The numbers that only another layer decides."""
        return tuple(name for part, _, names in LINK_PARTS if getattr(self.link, part)
                     and not (self.link.rest and part in ("place", "size", "turn")) for name in names) if self.link else ()

    # --- keyframes of its own numbers ---

    def move_keys(self, name: str) -> tuple[Key, ...]:
        return next((keys for key, keys in self.moves if key == name), ())

    def with_move(self, name: str, keys: tuple[Key, ...], value: float | None = None) -> "Layer":
        """Other keyframes for a number. Without any, it keeps one value."""
        moves = {**dict(self.moves), name: keys}
        rest = tuple((key, moves[key]) for key in MOVES if moves.get(key))
        return self.change(moves=rest) if value is None else self.change(moves=rest, **{name: value})

    @property
    def flip(self) -> float:
        """-1 if it is mirrored one way."""
        return math.copysign(1.0, self.scale_x) * math.copysign(1.0, self.scale_y)

    def with_scale(self, keys: tuple[Key, ...], value: float | None = None, flip: float | None = None) -> "Layer":
        """One scale for both directions, with the same keyframes."""
        flip, value = self.flip if flip is None else flip, self.scale_x if value is None else value
        return self.with_move("scale_x", keys, value).with_move(
            "scale_y", tuple(dataclasses.replace(key, value=key.value * flip) for key in keys), value * flip)

    def evened(self, seconds: float) -> "Layer":
        """Keeps its proportions from now on. Stretching goes away: the height follows the width."""
        across, down = self.move_keys("scale_x"), self.move_keys("scale_y")
        flip = self.at(seconds).flip
        if down and not across:
            across = tuple(dataclasses.replace(key, value=key.value * flip) for key in down)
        return self.change(even=True).with_scale(across, flip=flip)

    def settled(self) -> "Layer":
        """After both directions were set on their own: one scale again if they
        are the same but for rounding, or else it is stretched from now on."""
        if not self.even:
            return self
        across, down = self.move_keys("scale_x"), self.move_keys("scale_y")
        times = sorted({key.time for key in across + down}) or [0.0]
        times += [a + (b - a) * part for a, b in zip(times, times[1:]) for part in (0.25, 0.5, 0.75)]
        pairs = [(value_at(across, time) if across else self.scale_x, value_at(down, time) if down else self.scale_y)
                 for time in times]
        for flip in (1.0, -1.0):
            if all(abs(one * flip - two) <= _SAME_SCALE for one, two in pairs):
                return self.with_scale(across, None if across else pairs[0][0], flip)
        return self.change(even=False)

    def at(self, seconds: float) -> "Layer":
        """As it is at a moment of the project: the same layer without keyframes."""
        if not self.moves:
            return self
        time = self.source_at(seconds)
        return self.change(moves=(), **{
            name: min(max(value_at(keys, time), MOVES[name][1]), MOVES[name][2]) for name, keys in self.moves})

    def over(self, name: str, seconds: np.ndarray) -> np.ndarray:
        """One number at many moments of the project."""
        keys = self.move_keys(name)
        values = values_over(keys, self.source_at(seconds)) if keys else np.full(len(seconds), getattr(self, name))
        return np.clip(values, *MOVES[name][1:3])

    def most(self, name: str) -> float:
        """The largest size of a number, over time. A little more with handles that go too far."""
        keys = self.move_keys(name)
        if not keys:
            return abs(getattr(self, name))
        values = [key.value for key in keys]
        for one, two in zip(keys, keys[1:]):
            values += [one.value + (two.value - one.value) * part for part in one.bend[1::2]]
        return max(abs(value) for value in values)

    @property
    def loud(self) -> bool:
        return self.most("volume") > 0

    def moment(self, seconds: float, frame: float) -> tuple[float, float]:
        """A moment inside the clip in source time, and how close counts as the same."""
        seconds = min(max(seconds, self.start), max(self.start, self.end - frame))
        reach = (self.source_at(seconds + frame / 2) - self.source_at(seconds - frame / 2)) / 2 * 0.98
        return self.source_at(seconds), max(reach, 1e-4)

    def put(self, seconds: float, frame: float, **values) -> "Layer":
        """Sets numbers: in the keyframe at this moment where there are keyframes."""
        time, reach = self.moment(seconds, frame)
        if self.even and ("scale_x" in values or "scale_y" in values):
            values = dict(values)
            across, down = values.pop("scale_x", None), values.pop("scale_y", None)
            flip = self.flip if across is None or down is None else math.copysign(1.0, across) * math.copysign(1.0, down)
            value = float(min(max(down * flip if across is None else across, MOVES["scale_x"][1]), MOVES["scale_x"][2]))
            keys = self.move_keys("scale_x")
            self = self.with_scale(put_key(keys, time, value, reach) if keys else (), None if keys else value, flip)
        result = self.change(**{name: value for name, value in values.items() if not self.move_keys(name)})
        for name, value in values.items():
            keys = self.move_keys(name)
            if keys:
                value = float(min(max(value, MOVES[name][1]), MOVES[name][2]))
                result = result.with_move(name, put_key(keys, time, value, reach))
        return result

    # --- time ---

    @property
    def endless(self) -> bool:
        return self.media_length <= 0

    @property
    def has_picture(self) -> bool:
        return self.kind != "audio"

    @property
    def in_space(self) -> bool:
        """Is it in 3D space?"""
        return self.deep or self.kind in ("model", "camera", "light")

    @property
    def drawn(self) -> bool:
        """Is it something to look at? Cameras and lights only change how other layers look."""
        return self.kind not in ("audio", "camera", "light")

    @property
    def even_fill(self) -> bool:
        """A solid without any edge of its own."""
        return bool(self.solid and self.solid.shape == "full" and not self.solid.invert)

    @property
    def cut_out(self) -> bool:
        """Does the Roto Brush decide what is seen?"""
        return bool(self.roto and self.roto.on and self.roto.masks.times)

    @property
    def curve(self) -> SpeedCurve:
        if self.endless:
            return SpeedCurve()
        return SpeedCurve(self.speed, self.keys if self.ramp else ())

    @property
    def time_table(self) -> tuple[tuple[float, ...], tuple[float, ...]]:
        """Moments of the original and when they come, for clips that have a speed."""
        return _plain_table(self.curve, self.reach)

    @property
    def reach(self) -> float:
        """How long its own time goes on. With a time remap, the clip can be longer than its file."""
        return self.media_length + (_LONGER if self.remap else 0.0)

    def footage_of(self, time):
        """Source time to footage time; also for arrays."""
        if not self.remap:
            return time
        high = max(0.0, self.media_length - (0.5 / self.rate if self.rate > 0 else 0.0))  # the last frame stays
        if np.ndim(time) == 0:
            return float(min(max(value_at(self.remap, time), 0.0), high))
        return np.clip(values_over(self.remap, np.asarray(time, float)), 0.0, high)

    def footage_at(self, seconds):
        """Project time to footage time; also for arrays."""
        return self.footage_of(self.source_at(seconds))

    @cached_property
    def _samples(self) -> tuple[np.ndarray, np.ndarray]:
        """Moments of the project in the clip, and the footage that is seen then."""
        seconds = np.linspace(self.start, self.end, min(max(int(self.length * 120), 2), 200_000))
        keys = [self.time_of(key.time) for key in self.remap]
        seconds = np.unique(np.concatenate([seconds, [time for time in keys if self.start <= time <= self.end]]))
        return seconds, self.footage_at(seconds)

    @cached_property
    def footage(self) -> tuple[float, float]:
        """The first and the last moment of the file that it uses."""
        if not self.remap:
            return self.first, self.last
        low, high = float(self._samples[1].min()), float(self._samples[1].max())
        return low, min(high + (1 / self.rate if self.rate > 0 else 0.04), max(self.media_length, low + TINY))

    @cached_property
    def slowest(self) -> float:
        """How slowly the footage goes by at its slowest, apart from standing still."""
        if not self.remap:
            return self.curve.slowest
        seconds, places = self._samples
        speeds = np.abs(np.diff(places)) / np.maximum(np.diff(seconds), 1e-9)
        speeds = speeds[speeds > 0.02]
        return float(np.clip(np.percentile(speeds, 10), 0.1, MAX_SPEED)) if len(speeds) else 1.0

    def time_showing(self, moment: float) -> float:
        """Footage time to project time. With a time remap the first time that it is seen, or comes closest."""
        if not self.remap:
            return self.time_of(moment)
        seconds, places = self._samples
        away = np.abs(places - moment)
        return float(seconds[int(np.argmax(away <= away.min() + 1e-3))])

    def with_remap(self, keys: tuple[Key, ...]) -> "Layer":
        """Without keyframes it is off, and the clip can't be longer than its file."""
        if keys or not self.remap:
            return self.change(remap=keys)
        last = min(self.last, self.media_length)
        return self.change(remap=(), last=last, first=max(0.0, min(self.first, last - 0.04)))

    def remapped(self, frame: float) -> "Layer":
        """Time remap on. With a keyframe at both ends nothing looks different yet."""
        if self.endless or self.remap:
            return self
        last = max(self.source_at(self.end - frame), self.first)
        return self.change(remap=(Key(self.first, self.first), *((Key(last, last),) if last > self.first else ())))

    def source_at(self, seconds):
        """Project time to source time; also for arrays."""
        if self.endless:
            return self.first + (seconds - self.start)
        source, output = _table(self.curve, self.reach)
        base = np.interp(self.first, source, output)
        result = np.interp(base + (seconds - self.start), output, source)
        return float(result) if np.ndim(result) == 0 else result

    def time_of(self, source_time: float) -> float:
        """Source time to project time."""
        if self.endless:
            return self.start + source_time - self.first
        source, output = _table(self.curve, self.reach)
        return self.start + float(np.interp(source_time, source, output) - np.interp(self.first, source, output))

    @property
    def end(self) -> float:
        return self.time_of(self.last)

    @property
    def length(self) -> float:
        return self.end - self.start

    @property
    def extent(self) -> tuple[float, float]:
        """Where the whole file would be on the timeline, cut parts included."""
        if self.endless:
            return float("-inf"), float("inf")
        return self.time_of(0.0), self.time_of(self.reach)

    def active(self, seconds: float) -> bool:
        return self.start - TINY <= seconds < self.end - TINY

    # --- edits; each returns a new layer ---

    def change(self, **values) -> "Layer":
        return dataclasses.replace(self, **values)

    def trim_start(self, seconds: float, frame: float) -> "Layer":
        """The footage stays where it is; only the edge moves."""
        seconds = min(max(seconds, self.extent[0], 0.0), self.end - frame)
        return self.change(first=self.source_at(seconds), start=seconds)

    def trim_end(self, seconds: float, frame: float) -> "Layer":
        seconds = max(min(seconds, self.extent[1]), self.start + frame)
        return self.change(last=self.source_at(seconds))

    def slip(self, seconds: float) -> "Layer":
        """Slides other footage into view; the edges stay. Keyframes stay where
        they are on the timeline."""
        if self.endless:
            return self
        if self.remap:
            values = [key.value for key in self.remap]
            move = min(max(-seconds, -min(values)), max(self.media_length - max(values), 0.0))
            return self.change(remap=tuple(dataclasses.replace(key, value=key.value + move) for key in self.remap))
        move = -seconds * (self.last - self.first) / max(self.length, TINY)
        move = min(max(move, -self.first), self.media_length - self.last)
        keys = tuple(dataclasses.replace(key, time=key.time + move) for key in self.keys)
        return self.change(first=self.first + move, last=self.last + move, keys=keys,
                           effects=tuple(effect.moved(move) for effect in self.effects),
                           moves=tuple((name, tuple(dataclasses.replace(key, time=key.time + move) for key in old))
                                       for name, old in self.moves))

    def split(self, seconds: float, new_id: int) -> tuple["Layer", "Layer"]:
        """Both halves keep all keyframes, so nothing changes in how it plays.
        What happens when a clip begins or ends doesn't happen at the new cut."""
        place = self.source_at(seconds)
        left, right = (tuple(effect.with_value(side, False) for effect in self.effects) for side in ("at_end", "at_start"))
        texts = [self.text and dataclasses.replace(self.text, **{side: ""}) for side in ("vanish", "appear")]
        link = self.link and dataclasses.replace(self.link, after=self.link.after + seconds - self.start)
        return (self.change(last=place, effects=left, text=texts[0]),
                self.change(id=new_id, first=place, start=seconds, effects=right, text=texts[1], link=link))


@dataclass(frozen=True)
class Comp:
    """A timeline that isn't open at the moment. The main one has the number 0."""
    id: int
    name: str
    width: int
    height: int
    layers: tuple[Layer, ...] = ()


@dataclass(frozen=True)
class Project:
    """Its size and layers are those of the timeline that is open."""
    width: int = 1920
    height: int = 1080
    rate: float = 30.0
    layers: tuple[Layer, ...] = ()  # the first one is on top
    media: tuple[str, ...] = ()
    next_id: int = field(default=1, compare=False)
    comps: tuple[Comp, ...] = ()  # the other timelines, by number
    open: int = 0  # the number of this one
    title: str = "Main"  # its name

    @cached_property
    def _views(self) -> dict[int, "Project"]:
        return {}

    def opened(self, comp_id: int) -> "Project":
        """The same project with another of its timelines open."""
        if comp_id == self.open:
            return self
        if comp_id not in self._views:
            comp = next(comp for comp in self.comps if comp.id == comp_id)
            here = Comp(self.open, self.title, self.width, self.height, self.layers)
            others = sorted((here, *(one for one in self.comps if one is not comp)), key=lambda one: one.id)
            self._views[comp_id] = self.change(width=comp.width, height=comp.height, layers=comp.layers, title=comp.name,
                                               comps=tuple(others), open=comp_id)
        return self._views[comp_id]

    @property
    def frame(self) -> float:
        return 1 / self.rate

    @property
    def duration(self) -> float:
        return max((layer.end for layer in self.layers), default=0.0)

    @property
    def last_frame(self) -> float:
        """Time of the last picture."""
        return max(0.0, self.frames - 1) / self.rate

    @property
    def frames(self) -> int:
        return max(0, int(np.ceil(self.duration * self.rate - 0.01)))

    def snap(self, seconds: float) -> float:
        return round(seconds * self.rate) / self.rate

    def layer(self, layer_id: int) -> Layer | None:
        return next((layer for layer in self.layers if layer.id == layer_id), None)

    def change(self, **values) -> "Project":
        return dataclasses.replace(self, **values)

    def with_size(self, width: int, height: int) -> "Project":
        """Adjustment layers and full solids are as large as the picture, so they follow."""
        return self.change(width=width, height=height, layers=tuple(
            layer.change(width=width, height=height) if layer.kind == "adjust" or layer.even_fill and (
                layer.width, layer.height) == (self.width, self.height) else layer for layer in self.layers))

    def with_layer(self, layer: Layer) -> "Project":
        """Replaces the layer with the same id."""
        return self.change(layers=tuple(layer if old.id == layer.id else old for old in self.layers))

    def add_layer(self, layer: Layer, index: int = 0) -> tuple["Project", Layer]:
        layer = layer.change(id=self.next_id)
        layers = (*self.layers[:index], layer, *self.layers[index:])
        return self.change(layers=layers, next_id=self.next_id + 1), layer
