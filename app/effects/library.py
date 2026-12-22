"""The effects there are, and their settings. How they are drawn is in draw.py.

Lengths are in pixels of the layer, places in percent of it, and angles like on
a clock: 0 is up, 90 is right."""
from app.effects.model import Effect, Kind, Param
from app.effects.shapes import Mesh, box

EDGES = (("mirror", "Mirror"), ("repeat", "Stretch"), ("off", "Transparent"))
_FAR = 36_000_000
_PART = "Compared with the frequency at the top"
_COUNT = "About how many there are. 0 uses the probability at the top"
_EDGE_TIP = "What fills the places where the picture has moved away"


def _n(key, name, default, low, high, suffix="", group="", decimals=1, slider=None, tip="") -> Param:
    return Param(key, name, "number", float(default), float(low), float(high),
                 tuple(map(float, slider or (low, high))), suffix, decimals, (), group, tip)


def _angle(key, name, default, group="", tip="") -> Param:
    return _n(key, name, default, -36000, 36000, "°", group, 1, (-360, 360), tip)


def _evolution(group="", tip="") -> Param:
    """Goes far: a preset that is used late in a long clip has to go back to where it was."""
    return _n("evolution", "Evolution", 0, -_FAR, _FAR, "°", group, 1, (-360, 360), tip)


def _pick(key, name, options, group="", tip="") -> Param:
    """The first one is the standard."""
    return Param(key, name, "choice", options[0][0], options=options, group=group, tip=tip)


def _check(key, name, default, group="", tip="") -> Param:
    return Param(key, name, "check", default, group=group, tip=tip)


def _color(key, name, default, group="") -> Param:
    return Param(key, name, "color", default, group=group)


def _seed(group="") -> Param:
    return _n("seed", "Random seed", 1, 0, 9999, "", group, 0, (0, 100), "Another number gives another pattern")


def _center(group="Center", x=50, y=50) -> tuple[Param, Param]:
    tip = "Or drag the crosshair in the preview"
    return (_n("x", "Center X", x, -500, 600, " %", group, 1, (0, 100), tip),
            _n("y", "Center Y", y, -500, 600, " %", group, 1, (0, 100), tip))


def _chosen(name: str) -> tuple[Param, ...]:
    """Which cells or tiles take part."""
    return (_n("share", f"Part of the {name}", 100, 0, 100, " %", "Which ones", tip="The rest shows the picture"),
            _n("swap", "Refresh frequency", 0, 0, 60, " Hz", "Which ones", 1, (0, 20),
               "Others take part, and the glimmer gets faster"),
            _n("bright", "Only brighter than", 0, 0, 100, " %", "Which ones"),
            _n("dark", "Only darker than", 100, 0, 100, " %", "Which ones"))


def _drifting() -> tuple[Param, ...]:
    return (_n("drift_x", "Drift X", 0, -5000, 5000, " px/s", "Movement", slider=(-200, 200)),
            _n("drift_y", "Drift Y", 0, -5000, 5000, " px/s", "Movement", slider=(-200, 200)),
            _n("place_x", "Offset X", 0, -50000, 50000, " px", "Movement", slider=(-500, 500)),
            _n("place_y", "Offset Y", 0, -50000, 50000, " px", "Movement", slider=(-500, 500)))


_MIX = _n("mix", "Blend with original", 0, 0, 100, " %", "Result", tip="0 % is the full effect, 100 % none of it")

_KINDS = (
    Kind("shake", "Shake", "Motion", "Camera shake with motion blur, like wiggle", (
        _n("amount", "Amplitude", 100, 0, 1000, " %", slider=(0, 300), tip="How strong, for everything at once"),
        _n("speed", "Frequency", 8, 0, 60, " Hz", slider=(0, 30), tip="Shakes per second. Can be animated smoothly"),
        _n("rough", "Complexity", 30, 0, 100, " %", tip="Adds smaller, faster shakes, like octaves in wiggle"),
        _pick("style", "Wiggle type", (("smooth", "Smooth"), ("jerky", "Jagged"), ("wave", "Regular wave"))),
        _evolution(tip="Another moment of the same shake. 360 is one shake further"),
        _n("move_x", "X amplitude", 25, 0, 5000, " px", "Position", slider=(0, 300)),
        _n("rate_x", "X frequency", 100, 0, 1000, " %", "Position", slider=(0, 300), tip=_PART),
        _n("move_y", "Y amplitude", 25, 0, 5000, " px", "Position", slider=(0, 300)),
        _n("rate_y", "Y frequency", 100, 0, 1000, " %", "Position", slider=(0, 300), tip=_PART),
        _n("turn", "Rotation amplitude", 1, 0, 180, "°", "Rotation", 2, (0, 20)),
        _n("rate_turn", "Rotation frequency", 100, 0, 1000, " %", "Rotation", slider=(0, 300), tip=_PART),
        _n("zoom", "Scale amplitude", 2, 0, 100, " %", "Scale", slider=(0, 50)),
        _n("rate_zoom", "Scale frequency", 100, 0, 1000, " %", "Scale", slider=(0, 300), tip=_PART),
        _n("size", "Scale", 100, 10, 500, " %", "Scale", slider=(100, 200), tip="Zoom in to keep edges out of sight"),
        _n("blur", "Motion blur", 50, 0, 400, " %", "Finish", slider=(0, 200)),
        _pick("edges", "Edges", EDGES, "Finish", _EDGE_TIP), _seed("Finish"))),
    Kind("twitch", "Twitch", "Motion", "Random bursts of slides, zooms, flashes, color splits and blur", (
        _n("amount", "Amplitude", 100, 0, 1000, " %", slider=(0, 300), tip="How strong, for everything at once"),
        _n("speed", "Frequency", 10, 0, 60, " Hz", slider=(0, 30), tip="Chances for a twitch per second"),
        _n("often", "Probability", 55, 0, 100, " %", tip="How many of those chances are used"),
        _n("decay", "Decay", 50, 0, 100, " %", tip="0 % holds each twitch, 100 % makes it a short kick"),
        _n("ease_in", "Ease in", 0, 0, 100, " %", tip="0 % begins at once"),
        _evolution(tip="Another moment of the same twitches. 360 is one further"),
        _check("slide_on", "Slide", True, "Slide"),
        _n("slide", "Amplitude", 60, 0, 5000, " px", "Slide", slider=(0, 500)),
        _n("slide_rate", "Frequency", 100, 0, 1000, " %", "Slide", slider=(0, 300), tip=_PART),
        _n("slide_count", "Twitches per second", 0, 0, 60, "", "Slide", 1, (0, 20), _COUNT),
        _angle("angle", "Direction", 90, "Slide"),
        _n("spread", "Spread", 20, 0, 100, " %", "Slide", tip="100 % goes in all directions"),
        _n("smear", "Motion blur", 60, 0, 400, " %", "Slide", slider=(0, 200)),
        _n("split", "RGB split", 25, 0, 2000, " px", "Slide", slider=(0, 200)),
        _check("zoom_on", "Scale", True, "Scale"),
        _n("zoom", "Amplitude", 8, 0, 300, " %", "Scale", slider=(0, 100)),
        _n("zoom_rate", "Frequency", 100, 0, 1000, " %", "Scale", slider=(0, 300), tip=_PART),
        _n("zoom_count", "Twitches per second", 0, 0, 60, "", "Scale", 1, (0, 20), _COUNT),
        _check("light_on", "Light", True, "Light"),
        _n("light", "Amplitude", 60, 0, 1000, " %", "Light", slider=(0, 300)),
        _n("light_rate", "Frequency", 100, 0, 1000, " %", "Light", slider=(0, 300), tip=_PART),
        _n("light_count", "Twitches per second", 0, 0, 60, "", "Light", 1, (0, 20), _COUNT),
        _pick("light_way", "Behavior", (("both", "Darker and brighter"), ("bright", "Brighter"), ("dark", "Darker")), "Light"),
        _check("color_on", "Color", True, "Color"),
        _n("color", "Amplitude", 0, 0, 100, " %", "Color", tip="Shifts the colors"),
        _n("color_rate", "Frequency", 100, 0, 1000, " %", "Color", slider=(0, 300), tip=_PART),
        _n("color_count", "Twitches per second", 0, 0, 60, "", "Color", 1, (0, 20), _COUNT),
        _check("blur_on", "Blur", True, "Blur"),
        _n("blur", "Amplitude", 10, 0, 500, " px", "Blur", slider=(0, 100)),
        _n("blur_rate", "Frequency", 100, 0, 1000, " %", "Blur", slider=(0, 300), tip=_PART),
        _n("blur_count", "Twitches per second", 0, 0, 60, "", "Blur", 1, (0, 20), _COUNT),
        _pick("edges", "Edges", EDGES, "Finish", _EDGE_TIP), _seed("Finish"))),
    Kind("flicker", "Flicker", "Motion", "Flickering light, strobe and pulses", (
        _pick("style", "Style", (("random", "Random"), ("smooth", "Smooth random"), ("wave", "Pulse"),
                                 ("strobe", "Strobe"))),
        _n("amount", "Amplitude", 40, 0, 400, " %", slider=(0, 200)),
        _n("speed", "Frequency", 12, 0, 60, " Hz", slider=(0, 30), tip="Flickers per second"),
        _n("share", "Strobe duration", 50, 1, 99, " %", tip="How much of each strobe is lit"),
        _n("phase", "Phase", 0, -_FAR, _FAR, "°", slider=(0, 360), tip="Shifts the rhythm"),
        _n("wave", "Wave amplitude", 0, 0, 400, " %", "Wave", slider=(0, 200), tip="A regular wave on top"),
        _n("wave_speed", "Wave frequency", 7, 0, 60, " Hz", "Wave", slider=(0, 30)),
        _pick("way", "Direction", (("both", "Darker and brighter"), ("dark", "Darker"), ("bright", "Brighter")), "Look"),
        _pick("what", "Affects", (("light", "Brightness"), ("alpha", "Opacity"), ("color", "Color")), "Look",
              "Color fades to the color below"),
        _color("color", "Color", "#ffffff", "Look"), _seed("Look"))),

    Kind("hsb", "Hue / Saturation / Brightness", "Color", "Change or replace colors, all or only some", (
        _pick("range", "Change", (("all", "All colors"), ("0", "Reds"), ("60", "Yellows"), ("120", "Greens"),
                                  ("180", "Cyans"), ("240", "Blues"), ("300", "Magentas"))),
        _angle("hue", "Hue", 0),
        _n("saturation", "Saturation", 0, -100, 400, "", slider=(-100, 100)),
        _n("brightness", "Brightness", 0, -100, 100),
        _n("width", "Width", 60, 1, 360, "°", "Color range", slider=(10, 180), tip="How many neighboring colors take part"),
        _n("soft", "Softness", 50, 0, 100, " %", "Color range"),
        _check("colorize", "Colorize", False, "Colorize", "Everything in one color"),
        _angle("c_hue", "Color", 210, "Colorize"),
        _n("c_saturation", "Strength", 40, 0, 100, " %", "Colorize"))),
    Kind("correct", "Color Correction", "Color", "Light, contrast, white balance and color grading", (
        _n("exposure", "Exposure", 0, -10, 10, "", "Light", 2, (-3, 3)),
        _n("contrast", "Contrast", 0, -100, 300, "", "Light", slider=(-100, 100)),
        _n("highlights", "Highlights", 0, -100, 100, "", "Light"),
        _n("shadows", "Shadows", 0, -100, 100, "", "Light"),
        _n("whites", "Whites", 0, -100, 100, "", "Light"),
        _n("blacks", "Blacks", 0, -100, 100, "", "Light"),
        _n("gamma", "Gamma", 1, 0.1, 10, "", "Light", 2, (0.2, 3)),
        _n("temperature", "Temperature", 0, -100, 100, "", "Color", tip="Colder or warmer"),
        _n("tint", "Tint", 0, -100, 100, "", "Color", tip="Greener or pinker"),
        _n("vibrance", "Vibrance", 0, -100, 200, "", "Color", slider=(-100, 100), tip="Mostly pale colors"),
        _n("saturation", "Saturation", 0, -100, 400, "", "Color", slider=(-100, 100)),
        _color("low_color", "Shadow color", "#1f5f8f", "Grading"),
        _n("low", "Strength", 0, 0, 100, " %", "Grading"),
        _color("mid_color", "Midtone color", "#b08050", "Grading"),
        _n("mid", "Strength", 0, 0, 100, " %", "Grading"),
        _color("high_color", "Highlight color", "#ffb060", "Grading"),
        _n("high", "Strength", 0, 0, 100, " %", "Grading"),
        _n("fade", "Faded film", 0, 0, 100, " %", "Grading", tip="Lifts the blacks"))),

    Kind("tint", "Two Colors", "Color", "Shadows in one color, light in another", (
        _color("low", "Shadows", "#07141a"), _color("high", "Light", "#f4f2f0"),
        _check("use_mid", "Own color for the middle", False), _color("mid", "Middle", "#c01020"),
        _n("contrast", "Contrast", 0, 0, 300, "", slider=(0, 100)),
        _n("balance", "Balance", 0, -100, 100, "", tip="Below 0 more shadows, above 0 more light"))),
    Kind("invert", "Invert", "Color", "A negative of the picture", (
        _pick("what", "Invert", (("all", "All colors"), ("light", "Brightness, colors stay"),
                                 ("gray", "To a gray negative"), ("red", "Red"), ("green", "Green"), ("blue", "Blue"))),)),
    Kind("split", "RGB Split", "Color", "Colors drift apart", (
        _n("amount", "Amount", 12, -5000, 5000, " px", slider=(0, 100)),
        _pick("style", "Type", (("way", "In one direction"), ("out", "Away from a point"), ("turn", "Around a point"))),
        _angle("angle", "Direction", 90),
        _pick("colors", "Colors", (("red", "Red and cyan"), ("three", "Red, green, blue"),
                                   ("green", "Green and magenta"), ("blue", "Blue and yellow"))),
        _n("smear", "Smear", 0, 0, 100, " %"),
        *_center(),
        _n("shake", "Shake amplitude", 0, 0, 300, " %", "Movement", slider=(0, 100)),
        _n("speed", "Shake frequency", 8, 0, 60, " Hz", "Movement", slider=(0, 30)),
        _pick("edges", "Edges", EDGES, "Finish", _EDGE_TIP), _seed("Finish")), ("x", "y")),
    Kind("detail", "Sharpen and Grain", "Color", "Crisp, gritty detail and film grain", (
        _n("amount", "Sharpen", 80, 0, 1000, " %", slider=(0, 300)),
        _n("radius", "Radius", 1.5, 0.2, 200, " px", slider=(0.2, 10)),
        _n("threshold", "Threshold", 0, 0, 100, " %", slider=(0, 20), tip="Leaves weak detail such as noise alone"),
        _n("clarity", "Clarity", 30, 0, 500, " %", "Clarity", slider=(0, 150), tip="More depth in large shapes"),
        _n("clarity_radius", "Radius", 40, 2, 1000, " px", "Clarity", slider=(5, 200)),
        _n("grain", "Grain amplitude", 0, 0, 200, " %", "Grain", slider=(0, 60)),
        _n("grain_size", "Grain size", 2, 0.5, 100, " px", "Grain", slider=(0.5, 10)),
        _n("grain_speed", "Grain frequency", 24, 0, 60, " Hz", "Grain", 0),
        _check("grain_color", "Colored grain", False, "Grain"), _seed("Grain"))),

    Kind("key", "Luma Key", "Keying", "Makes one color, black or white see-through: green screens, black backgrounds", (
        _pick("what", "Remove", (("color", "The key color"), ("dark", "Black and dark parts"), ("light", "White and bright parts"))),
        _color("color", "Key color", "#20b040"),
        _n("tolerance", "Tolerance", 20, 0, 100, " %", tip="How different a color may be and still go away"),
        _n("soft", "Edge softness", 10, 0, 100, " %", tip="The step from see-through to solid"),
        _n("shade", "Brightness matters", 20, 0, 100, " %", tip="For colors like green: 0 % removes dark and light shades alike. "
           "Black, white and gray always count their brightness"),
        _check("invert", "Keep only this", False, tip="Removes everything else instead"),
        _n("thin", "Edge thin", 0, -100, 100, " px", "Edge", slider=(-10, 10), tip="Above 0 cuts into the edge, below 0 gives some back"),
        _n("feather", "Edge feather", 0, 0, 500, " px", "Edge", slider=(0, 40), tip="Fades out toward the edge"),
        _n("clean", "Clean edge color", 50, 0, 100, " %", "Edge", tip="Takes the old background out of half see-through places"),
        _n("spill", "Remove color cast", 50, 0, 100, " %", "Edge", tip="Takes the key color's glow off the subject"),
        _pick("view", "Show", (("result", "The result"), ("matte", "Mask: white stays, black goes")), "Edge")),
         hint="Click the eyedropper beside Key Color, then the color in the preview."),

    Kind("turbulent", "Turbulent Displace", "Distort", "Flowing, liquid or heat-haze distortion", (
        _pick("style", "Displacement", (("turbulent", "Turbulent"), ("twist", "Twist"), ("bulge", "Bulge"),
                                        ("across", "Horizontal"), ("down", "Vertical"))),
        _n("amount", "Amount", 50, -5000, 5000, "", slider=(0, 300)),
        _n("size", "Size", 100, 2, 5000, " px", slider=(5, 600)),
        _n("detail", "Complexity", 2, 1, 8, "", tip="Adds finer turbulence"),
        _n("speed", "Evolution speed", 0.5, 0, 50, "", "Evolution", 2, (0, 5), "It moves by itself. 0 stands still"),
        _evolution("Evolution"),
        _n("drift_x", "Offset turbulence X", 0, -50000, 50000, " px", "Evolution", slider=(-1000, 1000)),
        _n("drift_y", "Offset turbulence Y", 0, -50000, 50000, " px", "Evolution", slider=(-1000, 1000)),
        _n("pin", "Pin the edges", 0, 0, 100, " %", "Edges", tip="Keeps the borders of the picture in place"),
        _pick("edges", "Edges", EDGES, "Edges", _EDGE_TIP), _seed("Edges"))),
    Kind("wave", "Wave Warp", "Distort", "Waves that run through the picture", (
        _pick("style", "Wave type", (("sine", "Sine"), ("triangle", "Triangle"), ("square", "Square"),
                                     ("saw", "Sawtooth"), ("noise", "Noise"), ("glitch", "Random strips"))),
        _n("height", "Wave height", 20, -5000, 5000, " px", slider=(0, 200), tip="The amplitude"),
        _n("width", "Wave width", 150, 1, 10000, " px", slider=(2, 1000)),
        _angle("angle", "Direction", 90, tip="Where the waves run to"),
        _n("speed", "Wave speed", 1, -100, 100, "", slider=(-5, 5), decimals=2, tip="Waves per second"),
        _angle("phase", "Phase", 0),
        _n("pin", "Pin the edges", 0, 0, 100, " %", "Edges", tip="Keeps the borders of the picture in place"),
        _pick("edges", "Edges", EDGES, "Edges", _EDGE_TIP), _seed("Edges"))),
    Kind("lens", "Lens Warp", "Distort", "Fisheye, bulge, twirl and ripples", (
        _pick("style", "Type", (("lens", "Lens / Fisheye"), ("bulge", "Bulge or pinch"), ("twirl", "Twirl"),
                                ("ripple", "Ripples"))),
        _n("amount", "Amount", 40, -1000, 1000, "", slider=(-100, 100)),
        _n("radius", "Radius", 60, 1, 1000, " %", slider=(1, 200), tip="In percent of the picture's height"),
        _n("rings", "Wave width", 60, 2, 5000, " px", "Ripples", slider=(5, 500)),
        _n("speed", "Wave speed", 1, -100, 100, "", "Ripples", 2, (-5, 5)),
        _angle("phase", "Phase", 0, "Ripples"),
        *_center(),
        _n("fringe", "Color fringes", 0, 0, 100, " %", "Finish", tip="Splits the colors like a cheap lens"),
        _n("size", "Scale", 100, 10, 500, " %", "Finish", slider=(50, 200)),
        _pick("edges", "Edges", EDGES, "Finish", _EDGE_TIP)), ("x", "y")),
    Kind("jaws", "Jaws", "Distort", "Teeth or black bars that open and close. For transitions, letterboxes and frames", (
        _n("done", "Completion", 30, 0, 100, " %", tip="How far it is open. 0 % is closed"),
        _pick("style", "Shape", (("spikes", "Spikes"), ("robo", "RoboJaw"), ("block", "Block"), ("waves", "Waves"))),
        _angle("angle", "Direction", 0, tip="0 opens up and down, 90 left and right"),
        _n("height", "Height", 120, 0, 10000, " px", "Teeth", slider=(0, 600), tip="0 gives straight bars"),
        _n("width", "Width", 120, 2, 10000, " px", "Teeth", slider=(5, 600)),
        _pick("teeth", "Teeth show", (("picture", "This picture"), ("color", "A color"), ("below", "See-through")), "What is seen"),
        _pick("middle", "Opening shows", (("below", "See-through"), ("picture", "This picture"), ("color", "A color")),
              "What is seen", "See-through shows the layers below this one"),
        _color("color", "Color", "#000000", "What is seen"),
        _check("invert", "Invert", False, "What is seen", "Swaps the teeth and the opening"),
        *_center(),
        _check("slide", "Halves move apart", False, "Finish", "Otherwise they stay and are eaten away"),
        _n("soft", "Softness", 0, 0, 1000, " px", "Finish", slider=(0, 100))),
         ("x", "y"), "Black bars: choose A Color for the teeth, or a preset. For a transition, click the stopwatch at Completion "
                     "and give it a second keyframe."),

    Kind("liquify", "Liquify", "Distort", "Push, twirl, shrink and swell parts of the picture with a brush", (
        Param("mesh", "Distortion mesh", "mesh", Mesh(), tip="Everything that was painted. With keyframes it moves from one shape to the next"),
        _n("shift_x", "Mesh offset X", 0, -30000, 30000, " px", slider=(-500, 500), tip="Moves the distortion to another place"),
        _n("shift_y", "Mesh offset Y", 0, -30000, 30000, " px", slider=(-500, 500), tip="Moves the distortion to another place"),
        _n("percent", "Distortion percentage", 100, -400, 400, " %", slider=(0, 100), tip="With keyframes, the picture melts into its new shape"),
        _pick("freeze", "Freeze area mask", (("none", "None"), *((str(i), f"Mask {i}") for i in range(1, 9))),
              tip="What is inside of this mask of the layer stays as it is. Set the mask's mode to None if it should not cut anything out"),
        _pick("edges", "Edges", (EDGES[1], EDGES[0], EDGES[2]), "", _EDGE_TIP))),

    Kind("glow", "Deep Glow", "Light", "Soft, natural glow around bright parts", (
        _n("radius", "Radius", 250, 1, 5000, " px", slider=(1, 1000)),
        _n("exposure", "Exposure", 1, 0, 50, "", "", 2, (0, 5)),
        _n("threshold", "Threshold", 60, 0, 100, " %", tip="Only what is brighter than this glows"),
        _n("smooth", "Threshold smooth", 40, 0, 100, " %"),
        _n("falloff", "Falloff", 50, 0, 100, " %", "Shape", tip="Low: even and wide. High: tight around the light"),
        _n("aspect", "Aspect", 0, -100, 100, "", "Shape", tip="Below 0 stretches it upward, above 0 sideways"),
        _n("fringe", "Chromatic aberration", 0, 0, 100, " %", "Shape", tip="Colored outer edges"),
        _n("tint", "Tint", 0, 0, 100, " %", "Color"),
        _color("color", "Tint color", "#4aa0ff", "Color"),
        _n("saturation", "Glow saturation", 100, 0, 400, " %", "Color", slider=(0, 200)),
        _pick("blend", "Blend mode", (("screen", "Screen"), ("add", "Add"), ("lighten", "Lighten")), "Result"),
        _n("source", "Source opacity", 100, 0, 100, " %", "Result", tip="0 % leaves only the glow"))),
    Kind("rays", "God Rays", "Light", "Rays of light from a point", (
        *_center("", 50, 20),
        _n("length", "Ray length", 60, 0, 99, " %"),
        _n("exposure", "Brightness", 1, 0, 50, "", "", 2, (0, 5)),
        _n("threshold", "Threshold", 65, 0, 100, " %", tip="Only what is brighter than this gives light"),
        _n("smooth", "Threshold smooth", 30, 0, 100, " %"),
        _n("decay", "Decay", 50, 0, 100, " %", tip="How much the rays fade on their way"),
        _n("shimmer", "Shimmer amplitude", 0, 0, 100, " %", "Shimmer", tip="Uneven rays that move"),
        _n("detail", "Number of rays", 30, 1, 500, "", "Shimmer", 0, (5, 150)),
        _n("speed", "Shimmer speed", 1, 0, 50, "", "Shimmer", 2, (0, 5)),
        _angle("evolution", "Evolution", 0, "Shimmer"), _seed("Shimmer"),
        _n("tint", "Tint", 30, 0, 100, " %", "Color"),
        _color("color", "Tint color", "#ffd9a0", "Color"),
        _pick("blend", "Blend mode", (("screen", "Screen"), ("add", "Add"), ("lighten", "Lighten")), "Result"),
        _n("source", "Source opacity", 100, 0, 100, " %", "Result", tip="0 % leaves only the rays")), ("x", "y")),
    Kind("halo", "Edge Glow", "Light", "A glowing outline around cut-outs, text and pictures without background", (
        _n("radius", "Size", 40, 0, 2000, " px", slider=(0, 200)),
        _n("strength", "Strength", 100, 0, 1000, " %", slider=(0, 300)),
        _n("falloff", "Falloff", 50, 0, 100, " %", tip="High: tight around the edge"),
        _pick("where", "Glows", (("out", "Outside"), ("in", "Inside"), ("both", "Both"))),
        _n("line", "Line width", 2, 0, 500, " px", "Line", slider=(0, 30), tip="A solid line right at the edge"),
        _n("line_part", "Line strength", 80, 0, 100, " %", "Line"),
        _color("one", "Color", "#ffffff", "Colors"), _color("two", "Color of the other side", "#ff2020", "Colors"),
        _angle("angle", "First color from", 300, "Colors"),
        _n("sided", "Only from that side", 0, 0, 100, " %", "Colors", tip="Like a lamp beside the subject"),
        _n("pulse", "Flicker amplitude", 0, 0, 200, " %", "Movement", slider=(0, 100)),
        _n("speed", "Flicker frequency", 6, 0, 60, " Hz", "Movement", slider=(0, 30)), _seed("Movement")),
         hint="Cut the subject out with the Roto Brush first. A full picture has no edge to glow."),
    Kind("edgelight", "Edge Lighting", "Light", "An exact line around cut-outs and text: a stroke or a rim light, with feathering on each side", (
        _pick("show", "Show", (("both", "Subject and edge"), ("edge", "Only the edge")), tip="Only the edge leaves the rest see-through"),
        _pick("where", "Position", (("out", "Outside"), ("in", "Inside"), ("both", "On the edge"))),
        _n("width", "Expand", 6, 0, 2000, " px", slider=(0, 100), decimals=2, tip="How far the stroke goes from where it starts"),
        _n("gap", "Start", 0, -2000, 2000, " px", slider=(-50, 100), decimals=2,
           tip="Where the stroke starts. 0 is the edge of the cut-out, higher leaves a gap, below 0 begins on the other side of the edge"),
        _n("strength", "Opacity", 100, 0, 100, " %"),
        _pick("blend", "Blend mode", (("normal", "Normal"), ("add", "Add"), ("screen", "Screen"), ("overlay", "Overlay"),
                                      ("multiply", "Multiply")), tip="For where it lies on the subject. Normal is a plain stroke"),
        _n("feather_out", "Feather outward", 0, 0, 2000, " px", "Feather", slider=(0, 60), decimals=2, tip="Fades out away from the subject"),
        _n("feather_in", "Feather inward", 0, 0, 2000, " px", "Feather", slider=(0, 60), decimals=2,
           tip="Fades out toward the middle of the subject"),
        _n("falloff", "Falloff", 50, 0, 100, " %", "Feather", tip="High: tight at the line with a long weak end. Low: full for longer"),
        _n("smooth", "Smooth outline", 0, 0, 200, " px", "Feather", slider=(0, 20), decimals=2,
           tip="Calms a rough or jumping roto edge. Only the line changes, not the subject"),
        _n("level", "Edge threshold", 50, 1, 99, " %", "Feather", tip="For cut-outs with a soft edge: where in it the line begins"),
        _pick("paint", "Color from", (("color", "One color"), ("out", "Gradient from start to end"),
                                  ("across", "Gradient across the picture"), ("around", "Gradient around the subject"),
                                  ("two", "One color for each side"), ("own", "The subject")), "Color"),
        _color("one", "Color", "#ffffff", "Color"), _color("two", "Second color", "#ff2020", "Color"),
        _check("use_mid", "Third color in between", False, "Color"), _color("mid", "Third color", "#ff9020", "Color"),
        _angle("grad_angle", "Gradient direction", 180, "Color"),
        _n("grad_size", "Gradient size", 100, 1, 1000, " %", "Color", slider=(10, 200), tip="Small sizes repeat the colors"),
        _n("grad_shift", "Gradient shift", 0, -100000, 100000, " %", "Color", slider=(-200, 200)),
        _n("grad_speed", "Gradient speed", 0, -50, 50, "", "Color", 2, (-3, 3), "The colors run by themselves"),
        _n("gain", "Brightness", 100, 0, 1000, " %", "Color", slider=(0, 300)),
        _n("glow", "Glow", 0, 0, 1000, " %", "Glow", slider=(0, 200), tip="Light around the stroke. 0 is off"),
        _n("glow_size", "Glow size", 60, 1, 3000, " px", "Glow", slider=(1, 300)),
        _n("glow_fall", "Glow falloff", 50, 0, 100, " %", "Glow", tip="High: tight around the stroke"),
        _pick("glow_where", "Glows", (("out", "Outside"), ("in", "On the subject"), ("both", "Both")), "Glow"),
        _pick("glow_paint", "Glow colors", (("line", "Like the stroke"), ("color", "One color"), ("grad", "Gradient")), "Glow"),
        _color("glow_one", "Glow color", "#ff3030", "Glow"),
        _color("glow_two", "Outer glow color", "#5020ff", "Glow"),
        _n("flicker", "Flicker amplitude", 0, 0, 200, " %", "Glow", slider=(0, 100), tip="Glow and texture get brighter and darker"),
        _n("speed", "Flicker frequency", 8, 0, 60, " Hz", "Glow", slider=(0, 30)),
        _pick("texture", "Made of", (("none", "Nothing more"), ("fire", "Fire"), ("water", "Water"), ("energy", "Energy"),
                                     ("smoke", "Smoke")), "Texture", "Detailed, moving material that comes from the stroke"),
        _n("tex_amount", "Texture strength", 100, 0, 400, " %", "Texture", slider=(0, 200)),
        _n("tex_reach", "Texture reach", 90, 0, 3000, " px", "Texture", slider=(0, 300), tip="How far it goes from the stroke"),
        _n("tex_size", "Texture size", 70, 4, 3000, " px", "Texture", slider=(10, 300)),
        _n("tex_detail", "Texture detail", 5, 1, 7, "", "Texture", 0),
        _n("tex_contrast", "Texture contrast", 100, 0, 300, " %", "Texture", slider=(0, 200), tip="Fire: higher eats more holes into it"),
        _n("tex_speed", "Texture speed", 1, -50, 50, "", "Texture", 2, (0, 5), "It moves by itself. 0 stands still"),
        _angle("tex_angle", "Flows to", 0, "Texture", "0 is up, 180 down"),
        _pick("tex_where", "Seen", (("out", "Behind the subject"), ("in", "On the subject"), ("both", "Both")), "Texture"),
        _color("tex_hot", "Hot color", "#fff2b0", "Texture"), _color("tex_warm", "Middle color", "#ff7a10", "Texture"),
        _color("tex_cool", "Cool color", "#b01000", "Texture"),
        _n("wave", "Wave height", 0, 0, 2000, " px", "Waves", slider=(0, 60), decimals=2, tip="Distorts the outline. 0 is a regular one"),
        _pick("wave_kind", "Wave type", (("smooth", "Smooth"), ("jagged", "Jagged, electric"), ("regular", "Regular waves")), "Waves"),
        _pick("wave_on", "What waves", (("free", "The far side, it stays attached"), ("line", "The whole stroke")), "Waves"),
        _n("wave_size", "Wave size", 50, 2, 5000, " px", "Waves", slider=(5, 300)),
        _n("wave_detail", "Complexity", 2, 1, 5, "", "Waves", tip="Adds finer waves"),
        _n("wave_speed", "Wave speed", 1, -100, 100, "", "Waves", 2, (0, 10), "It moves by itself. 0 stands still"),
        _evolution("Waves"), _seed("Waves"),
        _n("sided", "Only from one side", 0, 0, 100, " %", "Light", tip="0 % is an even line all around, 100 % a lamp beside the subject"),
        _angle("angle", "Light direction", 315, "Light", "Where the light comes from"),
        _n("wide", "Light spread", 50, 0, 100, " %", "Light", tip="How far it reaches around the subject")),
         hint="Cut the subject out with the Roto Brush first. A full picture has no edge to light."),
    Kind("shadow", "Drop Shadow", "Stylize", "A shadow behind cut-outs, text and small pictures", (
        _color("color", "Shadow color", "#000000"),
        _n("strength", "Opacity", 60, 0, 100, " %"),
        _angle("angle", "Direction", 135, tip="Where it falls to"),
        _n("distance", "Distance", 16, 0, 20000, " px", slider=(0, 200)),
        _n("soft", "Softness", 20, 0, 2000, " px", slider=(0, 200)),
        _n("spread", "Spread", 0, 0, 2000, " px", slider=(0, 60), tip="Makes the shadow larger than the subject"),
        _check("alone", "Shadow only", False)),
         hint="Cut the subject out with the Roto Brush first. A full picture has no room for a shadow."),
    Kind("tile", "Motion Tile", "Stylize", "Repeats the picture around itself. Hides the edges of a clip that moves, shakes or gets smaller", (
        _n("x", "Tile center X", 50, -500, 600, " %", slider=(0, 100), tip="Or drag the crosshair in the preview"),
        _n("y", "Tile center Y", 50, -500, 600, " %", slider=(0, 100), tip="Or drag the crosshair in the preview"),
        _n("tile_w", "Tile width", 100, 1, 1000, " %", slider=(5, 200)),
        _n("tile_h", "Tile height", 100, 1, 1000, " %", slider=(5, 200)),
        _n("out_w", "Output width", 100, 0, 3000, " %", slider=(0, 500), tip="300 % adds a whole picture at the left and the right"),
        _n("out_h", "Output height", 100, 0, 3000, " %", slider=(0, 500), tip="300 % adds a whole picture above and below"),
        _check("mirror", "Mirror edges", False, tip="Neighbors are mirrored, so no seams show"),
        _angle("phase", "Phase", 0, tip="Moves every second column. 180 is half a tile"),
        _check("rows", "Horizontal phase shift", False, tip="Phase moves every second row instead")), ("x", "y"),
         "To hide edges, choose the preset Hide Edges and put it above effects like Shake."),
    Kind("edges", "Edge Detection", "Stylize", "Outlines, neon lines and sketch looks", (
        _pick("style", "Look", (("lines", "Lines on a color"), ("over", "Lines over the picture"),
                                ("alpha", "Lines only, transparent"))),
        _n("width", "Line width", 2, 0.5, 100, " px", "", 1, (0.5, 20)),
        _n("strength", "Sensitivity", 100, 0, 2000, " %", slider=(0, 500)),
        _n("threshold", "Threshold", 15, 0, 100, " %", tip="Weaker edges are left out"),
        _n("soft", "Softness", 30, 0, 100, " %"),
        _n("clean", "Noise reduction", 1, 0, 100, " px", "", 1, (0, 10), "Blurs the picture before looking for edges"),
        _check("own", "Use the picture's colors", False, "Color", "Neon look"),
        _color("color", "Line color", "#ffffff", "Color"),
        _color("back", "Background", "#000000", "Color"),
        _check("invert", "Invert", False, "Color"))),

    Kind("blur", "Gaussian Blur", "Blur", "Soft, even blur", (
        _n("amount", "Blurriness", 20, 0, 2000, " px", slider=(0, 200)),
        _pick("ways", "Dimensions", (("both", "Horizontal and vertical"), ("across", "Horizontal"), ("down", "Vertical"))),
        _check("repeat", "Repeat edge pixels", True, tip="Keeps the borders of a video from fading"))),
    Kind("directional", "Directional Blur", "Blur", "Blur in one direction, like fast movement", (
        _angle("angle", "Direction", 90),
        _n("amount", "Blur length", 60, 0, 5000, " px", slider=(0, 500)),
        _check("repeat", "Repeat edge pixels", True, tip="Keeps the borders of a video from fading"))),
    Kind("radial", "Radial Blur", "Blur", "Zoom or spin blur around a point", (
        _pick("style", "Type", (("zoom", "Zoom"), ("spin", "Spin"))),
        _n("amount", "Amount", 20, 0, 500, "", slider=(0, 100)),
        *_center(),
        _n("clear", "Sharp middle", 0, 0, 200, " %", "Center", slider=(0, 100), tip="Keeps a circle around the center sharp"),
        _check("repeat", "Repeat edge pixels", True, "Center")), ("x", "y")),

    Kind("cells", "Cells", "Pattern", "Broken glass, cracks, crystals, drops, scales and rings", (
        _pick("style", "Cells show", (("glass", "Glass: the picture, shifted"), ("flat", "One color of the picture"),
                                      ("drops", "Drops: small lenses"), ("colors", "Two colors, mixed by chance"),
                                      ("lines", "Only lines over the picture"))),
        _n("size", "Cell size", 110, 4, 5000, " px", slider=(10, 500)),
        _n("stretch", "Stretch", 100, 5, 2000, " %", "Shape", slider=(20, 400), tip="Long shards instead of round cells"),
        _angle("angle", "Rotation", 0, "Shape"),
        _n("loose", "Irregularity", 85, 0, 100, " %", "Shape", tip="0 % is a regular grid"),
        _pick("grid", "Grid", (("honey", "Honeycomb"), ("square", "Squares")), "Shape", "Shows when irregularity is low"),
        _n("fine", "Fine cracks", 0, 0, 100, " %", "Shape", tip="Smaller cells inside the large ones"),
        _n("rings", "Rings", 0, 0, 30, "", "Shape", tip="Contour lines inside of every cell"),
        _n("filled", "Cell strength", 100, 0, 100, " %", "Surface", tip="How much the cells cover the picture"),
        _n("push", "Shift", 25, 0, 2000, " px", "Surface", slider=(0, 200), tip="Every cell shows another part of the picture"),
        _n("relief", "Relief", 30, 0, 300, " %", "Surface", slider=(0, 150), tip="Cells look curved"),
        _angle("light", "Light from", 315, "Surface"),
        _n("vary", "Uneven brightness", 20, 0, 200, " %", "Surface", slider=(0, 100)),
        _n("hues", "Uneven colors", 0, 0, 100, " %", "Surface"),
        _n("shimmer", "Shimmer amplitude", 0, 0, 300, " %", "Surface", slider=(0, 100), tip="Cells light up by chance"),
        _color("one", "First color", "#12090a", "Surface"), _color("two", "Second color", "#e01822", "Surface"),
        _n("width", "Width", 3, 0, 500, " px", "Lines", slider=(0, 30)),
        _color("line", "Color", "#ffffff", "Lines"),
        _n("strength", "Strength", 80, 0, 100, " %", "Lines"),
        _n("soft", "Softness", 20, 0, 100, " %", "Lines"),
        _n("rough", "Uneven width", 30, 0, 100, " %", "Lines"),
        _n("shine", "Glow", 0, 0, 100, " %", "Lines"),
        _n("reach", "Glow size", 14, 0.5, 1000, " px", "Lines", slider=(1, 100)),
        _check("holes", "Lines are see-through", False, "Lines", "What is below the layer shows in them"),
        *_chosen("cells"),
        _n("walk", "Evolution speed", 0, 0, 100, "", "Movement", 2, (0, 5), "How fast the shapes change"),
        _angle("evolution", "Evolution", 0, "Movement", "Other shapes, for keyframes"),
        *_drifting(), _pick("edges", "Edges", EDGES, "Movement", _EDGE_TIP), _seed("Movement"))),
    Kind("mosaic", "Mosaic", "Pattern", "Blocks, bricks, honeycomb, triangles, diamonds, dots and mixed sizes", (
        _pick("style", "Tiles", (("blocks", "Blocks"), ("bricks", "Bricks"), ("hex", "Honeycomb"),
                                 ("triangles", "Triangles"), ("diamonds", "Diamonds"), ("dots", "Dots"),
                                 ("mixed", "Mixed sizes"))),
        _n("size", "Tile size", 48, 2, 5000, " px", slider=(4, 300)),
        _n("aspect", "Height", 100, 5, 2000, " %", "Shape", slider=(20, 400), tip="Compared with the width"),
        _angle("angle", "Rotation", 0, "Shape"),
        _n("rounded", "Round corners", 0, 0, 100, " %", "Shape", tip="For blocks, bricks, diamonds and mixed sizes"),
        _n("by_light", "Size by brightness", 0, -100, 100, " %", "Shape",
           tip="Above 0 dark tiles get smaller, below 0 the light ones, like in a newspaper"),
        _n("filled", "One color per tile", 100, 0, 100, " %", "Surface", tip="0 % shows the picture inside the tiles"),
        _n("push", "Shift", 0, 0, 2000, " px", "Surface", slider=(0, 300), tip="Every tile shows another part of the picture"),
        _n("relief", "Relief", 0, 0, 300, " %", "Surface", slider=(0, 150), tip="Raised edges"),
        _angle("light", "Light from", 315, "Surface"),
        _n("vary", "Uneven brightness", 0, 0, 200, " %", "Surface", slider=(0, 100)),
        _n("hues", "Uneven colors", 0, 0, 100, " %", "Surface"),
        _n("shimmer", "Shimmer amplitude", 0, 0, 300, " %", "Surface", slider=(0, 100), tip="Tiles light up by chance"),
        _n("levels", "Number of shades", 0, 0, 64, "", "Colors", 0, (0, 16), "Few shades look like an old game. 0 is off"),
        _n("saturation", "Saturation", 0, -100, 400, "", "Colors", slider=(-100, 100)),
        _n("duo", "Two colors", 0, 0, 100, " %", "Colors", tip="The first color in the dark, the second in the light"),
        _color("one", "First color", "#0a0406", "Colors"), _color("two", "Second color", "#ff2a2a", "Colors"),
        _n("gap", "Width", 0, 0, 1000, " px", "Gaps", slider=(0, 40)),
        _color("gap_color", "Color", "#000000", "Gaps"),
        _n("gap_part", "Strength", 100, 0, 100, " %", "Gaps", tip="0 % shows the picture in the gaps"),
        _check("holes", "Gaps are see-through", False, "Gaps", "What is below the layer shows in them"),
        *_chosen("tiles"), *_drifting(), _seed("Movement"))),
    Kind("contours", "Contour Lines", "Pattern", "Flowing lines like on a map, along the brightness of the picture", (
        _pick("style", "Look", (("plain", "Lines on a color"), ("over", "Lines over the picture"),
                                ("holes", "Lines only, transparent"))),
        _n("count", "Number of lines", 16, 0.5, 200, "", slider=(1, 60)),
        _n("width", "Line width", 2.5, 0.2, 200, " px", slider=(0.5, 15)),
        _n("uneven", "Uneven width", 40, 0, 100, " %"),
        _n("soft", "Softness", 20, 0, 100, " %"),
        _color("color", "Line color", "#f4f4f4"), _color("back", "Background", "#060a0b"),
        _n("light", "From the picture", 60, 0, 500, " %", "Shape", slider=(0, 200), tip="How much the lines follow the picture"),
        _n("smooth", "Smooth picture", 18, 0, 500, " px", "Shape", slider=(0, 80), tip="Fewer, calmer lines"),
        _n("waves", "Wave amplitude", 40, 0, 500, " %", "Shape", slider=(0, 200), tip="Shapes that don't come from the picture"),
        _n("size", "Wave size", 260, 4, 5000, " px", "Shape", slider=(20, 1000)),
        _n("detail", "Wave complexity", 2, 1, 8, "", "Shape"),
        _n("speed", "Evolution speed", 0.3, 0, 50, "", "Movement", 2, (0, 3)),
        _angle("evolution", "Evolution", 0, "Movement"), _seed("Movement"))),
    Kind("lines", "Scan Lines", "Pattern", "Screen lines, blinds, combed edges and rolling bands", (
        _pick("style", "Lines", (("dark", "Dark"), ("holes", "See-through"), ("color", "In a color"), ("light", "Light"))),
        _n("spacing", "Spacing", 8, 1, 2000, " px", slider=(2, 60)),
        _n("thick", "Thickness", 50, 0, 100, " %"),
        _n("strength", "Strength", 60, 0, 100, " %"),
        _n("soft", "Softness", 30, 0, 100, " %"),
        _angle("angle", "Direction", 0, tip="0 gives lines from left to right, 90 from top to bottom"),
        _color("color", "Color", "#ff2020"),
        _n("speed", "Speed", 0, -5000, 5000, " px/s", "Movement", slider=(-200, 200)),
        _n("offset", "Offset", 0, -50000, 50000, " px", "Movement", slider=(-60, 60)),
        _n("flicker", "Flicker amplitude", 0, 0, 200, " %", "Movement", slider=(0, 100)),
        _n("comb", "Combed edges", 0, -2000, 2000, " px", "Shifted lines", slider=(0, 60), tip="Every second line is shifted"),
        _n("jitter", "Jitter amplitude", 0, 0, 2000, " px", "Shifted lines", slider=(0, 60), tip="Every line is shifted by chance"),
        _n("rate", "Jitter frequency", 12, 0, 60, " Hz", "Shifted lines", slider=(0, 30)),
        _n("band", "Brightness", 0, -100, 400, " %", "Rolling band", slider=(-100, 200)),
        _n("band_size", "Height", 20, 1, 200, " %", "Rolling band", slider=(2, 100)),
        _n("band_speed", "Speed", 0.4, -20, 20, "", "Rolling band", 2, (-2, 2)),
        _pick("edges", "Edges", EDGES, "Finish", _EDGE_TIP), _seed("Finish"))),

    Kind("whip", "Whip Transition", "Transition", "A fast, blurred move when a clip begins and ends", (
        _pick("style", "Movement", (("turns", "Sideways, tilt, up and down"), ("once", "One move"))),
        _n("distance", "Amplitude", 900, 0, 20000, " px", slider=(0, 3000)),
        _angle("angle", "Direction", 90),
        _n("turn", "Rotation", 25, -3600, 3600, "°", slider=(-180, 180)),
        _n("zoom", "Zoom", 12, -90, 2000, " %", slider=(-50, 200)),
        _check("at_start", "When the clip begins", True, "When"),
        _n("length", "Duration", 170, 10, 10000, " ms", "When", 0, (30, 1000)),
        _check("at_end", "When the clip ends", True, "When"),
        _n("end_length", "Duration at the end", 100, 10, 10000, " ms", "When", 0, (30, 1000)),
        _n("blur", "Motion blur", 100, 0, 1000, " %", "Finish", slider=(0, 300)),
        _n("bounce", "Bounce", 0, 0, 300, " %", "Finish", slider=(0, 100), tip="Swings past its place first"),
        _n("flash", "Flash", 0, 0, 500, " %", "Finish", slider=(0, 200), tip="Extra light at the cut"),
        _pick("edges", "Edges", EDGES, "Finish", _EDGE_TIP)),
         hint="Moves by itself at the cuts, without keyframes, and stays right when you trim."),
    Kind("flash", "Flash", "Transition", "A short flash of color, light or a negative", (
        _pick("what", "Flash", (("color", "Color"), ("burn", "Overexposed"), ("invert", "Negative"))),
        _color("color", "Color", "#ffffff"),
        _n("amount", "Amplitude", 100, 0, 500, " %", slider=(0, 200)),
        _n("length", "Duration", 130, 5, 10000, " ms", decimals=0, slider=(10, 1000), tip="33 ms is one frame at 30 per second"),
        _n("fade", "Decay", 50, 0, 100, " %", tip="0 % stays full until it ends"),
        _check("at_start", "When the clip begins", True, "When"),
        _check("at_end", "When the clip ends", False, "When"),
        _n("every", "Again every", 0, 0, 600, " s", "When", 3, (0, 4), "For the beat. 0 is off"))),

    Kind("mask", "Mask", "Mask", "Crops the layer or cuts something out", (
        Param("path", "Mask path", "path", box(), tip="Drag its points in the preview. With keyframes it follows what moves"),
        _pick("mode", "Mode", (("add", "Add"), ("subtract", "Subtract"), ("intersect", "Intersect"), ("difference", "Difference"), ("none", "None")),
              tip="How it works together with the masks above it. None: the mask cuts nothing"),
        _check("invert", "Inverted", False, tip="Keeps what is outside"),
        _n("feather", "Mask feather", 0, 0, 5000, " px", slider=(0, 300), tip="Soft edges"),
        _n("opacity", "Mask opacity", 100, 0, 100, " %"),
        _n("grow", "Mask expansion", 0, -5000, 5000, " px", slider=(-200, 200), tip="Moves the edge outward, or below 0 inward"))),
)
_SMALL = {"a", "an", "the", "of", "by", "to", "from", "with", "in", "at", "for", "and", "are", "is", "per", "than", "when"}


def _title(name: str) -> str:
    """Names are written like in After Effects: Wave Height, Blend with Original."""
    words = name.split(" ")
    return " ".join(word if 0 < i < len(words) - 1 and word in _SMALL else word[:1].upper() + word[1:] for i, word in enumerate(words))


KINDS = {kind.key: kind._replace(params=tuple(param._replace(name=_title(param.name)) for param in (*kind.params, *(() if kind.key == "mask" else (_MIX,)))))
         for kind in _KINDS}
GROUPS = tuple(dict.fromkeys(("Mask", *(kind.group for kind in _KINDS))))


def make(kind: str, effect_id: int) -> Effect:
    return Effect(effect_id, kind, True, tuple((param.key, param.default) for param in KINDS[kind].params))
