# FX Editor

A video editor for Windows 11 with layers, text, effects, blend modes, speed graphs, AI Optical Flow and export. The project
folder and the folders for settings, cache and log still have the app's first name, VideoPlayer, so that nothing gets lost.

## Installing it

Download `FXEditor-Setup-1.0.exe` from **Releases** (on the right of the GitHub page), open it and click **Install**. It needs no administrator and no internet. The setup shows which graphics card
it found, puts FX Editor on the desktop and in the Start menu, and opens it. A newer setup file replaces the older version.
Settings, presets and projects stay. Remove it under Windows **Settings > Apps**.

**Windows says "Windows protected your PC"?** That is because the setup isn't signed. Choose **More info > Run anyway**.

### What it needs

| | Minimum | Recommended | More than enough |
|---|---|---|---|
| Windows (64-bit) | 10 (version 1809) | 11 | 11 |
| Graphics card | 4 GB: GTX 1650, RX 570 | 8 GB: RTX 3060, RX 6600 XT | 16 GB: RTX 4080, RX 9070 XT |
| Processor | 6 cores | 8 cores | 8 fast cores or more |
| Memory | 8 GB | 16 GB | 32 GB or more |
| Free disk space | 2 GB | 25 GB on an SSD, for the cache | 100 GB on an NVMe SSD |

These are estimates: only a PC with an RX 9070 XT was tested.

### AMD and NVIDIA

One setup file has everything for both. The app looks at the hardware at every start, so it also fits after a new graphics card.

| | NVIDIA | AMD |
|---|---|---|
| Export H.264, HEVC, AV1 | NVENC (AV1 from RTX 40), driver 570 or newer | AMF (AV1 from RX 7000) |
| Optical Flow | Vulkan | Vulkan |
| Roto Brush | DirectML | DirectML |
| Preview and effects | OpenGL | OpenGL |
| Reading videos | D3D11 | D3D11 |

With two graphics cards, as in many laptops, the separate one is used. If an encoder doesn't work, the processor takes over.

## Using the app from this folder

1. Double-click `scripts\build.bat` if there is no `dist\FXEditor` folder yet.
2. Double-click `scripts\create_shortcut.bat` for a desktop shortcut.
3. Optional: double-click `scripts\add_open_with.bat`. FX Editor is then listed when you right-click a video and choose
   **Open with**. Your default player stays the same. `scripts\remove_open_with.bat` undoes it.

The app itself is `dist\FXEditor\FXEditor.exe`. It needs the whole `dist\FXEditor` folder. If you move the
project, run the shortcut script (and `add_open_with.bat`) again.

### The panels

| Panel | What it is for |
|---|---|
| Project | Your imported files. Drag one to the timeline, or double-click it to add it there. |
| Effects (tab next to Project) | The effects of the selected layer and their settings |
| Preview | The picture. Drag a layer to move it, its corners to resize it, the round handle to turn it. |
| Inspector | Position, size, rotation, opacity, speed, blend mode, crop, volume and text of the selected layer |
| Tracking, Roto (tabs next to Inspector) | Motion tracking, and cutting something out with the Roto Brush |
| Graph Editor (tab next to Inspector) | Every keyframed property of the selected layer. Double-click to add a keyframe, drag to move it. |
| Timeline | One row per layer. Higher rows are in front. The project's frame rate and **Export** are at the top right. |

- **Tabs:** click a name to open that panel in the same place. Commands open the tab they need, for example Alt+W opens Roto.
- **More room for the graph:** **Window > Big Graph Workspace** puts it below the timeline, with the same times above each other.
- **Move a panel:** drag its title. Drop it on another panel to stack them as tabs.
- **Pop it out:** use the small arrow in its title. The same button puts it back.
- **Closed a panel?** Bring it back in the **Window** menu. **Standard Workspace** resets everything.
- **Keep your own arrangement:** **Window > Save as My Workspace**.

### The Add tab and the Add menu

Everything that can be added is in the **Add** tab, next to Project and Effects. The same list opens with the right mouse button on the
timeline: Tools, Solids, Media and 3D. Files that were imported show up there too. On a clip, it is the first entry of its menu.

- Right mouse button, or a shortcut with the mouse over the timeline: it goes into the row and to the time under the mouse.
- Drag something from the Add tab to the place where you want it. Double-click: above the selected layer, at the playhead.
- Adjustment layers, full-frame solids, cameras and lights last as long as the whole project.

**Solids** are shapes with their own section in the Inspector: shape, color or gradient, size, feather and **Invert**, which turns a
circle into a full frame with a round hole.

### 3D

Click the cube next to a layer's name, or tick **3D layer** in the Inspector. Nothing changes until it is moved. Then it has a depth
(Position Z), three rotations and an anchor point. Arrows in the preview move it: red is X, green is Y, blue is depth.

- **Camera:** select it and drag in the preview to fly around, with Shift to slide, and turn the mouse wheel to get closer. The top
  camera in the timeline counts. "Depth of field" makes blurry what isn't at the focus distance.
- **Light Source:** point, spot, sun or ambient, with color, intensity, falloff, shadows, flicker, glow and light rays. As soon as there
  is a light, 3D layers and models are only as bright as it makes them. 2D layers don't change.
- **Models:** cube, sphere, cylinder, plane, or import your own as GLB, glTF or OBJ. The Material section has color, shine, metal,
  own light and see-through. FBX files can't be opened yet; export them as GLB, for example with Blender. Animations inside model
  files are not played yet.
- **Links** work as always, also between layers, models, lights, cameras and adjustment layers. Linked to an adjustment layer
  with 3D ticked, a camera follows its keyframes.
- 2D layers are never in front of or behind 3D ones by depth: the order in the timeline counts. 3D layers directly next to each
  other in the timeline hide each other by depth.

### Layers on the timeline

| Action | What it does |
|---|---|
| Drag a clip | Move it in time. Up or down changes what is in front. |
| Drag the left or right edge | Trim |
| Drag the faded part beside a trimmed clip, or Alt + drag the clip | Slip: other footage slides into the same place |
| S | Split at the playhead |
| Ctrl + click | Select several |
| Click the eye or the speaker | Hide or mute the layer |
| Click the box with the waves, left of the link icon | Optical Flow for that video on or off. It is filled while on. With several videos selected, it changes all of them. |
| Right-click | All other actions |

Clips stick to each other and to the playhead. The magnet button or N turns that off.

### Numbers and keyframes

- **Number boxes:** press and drag left or right to change them (Shift: faster, Ctrl: finer, Esc: back). Click to type.
- **Keyframes:** click the stopwatch beside Position, Scale, Rotation, Opacity, Crop, Volume or an effect setting. Move the
  playhead and change the number, or drag the layer in the preview: the next keyframe is set by itself.
- **Scale** is one number with one keyframe at a time, so a clip can't be stretched. To scale width and height separately, turn
  off **Keep proportions** below it. Turning it on again takes the stretching out.
- **Graph Editor:** the list at its left shows everything that is animated. Click one to see its curve, Ctrl + click for
  several. Drag the handles of a selected keyframe to bend the curve; Alt + drag moves one handle alone.
- **Five presets** (Easy Ease, Ease In, Ease Out, Sharp, Overshoot), Linear and Hold are buttons over the graph. They change
  the selected keyframes, or the two around the playhead.

### Keyframes below the clips (U)

Select a clip and press **U**, or click the small triangle before its name. Everything that is animated gets a row below the clip,
with its name at the left. Without a selection, U shows those of all clips. Press U again to hide them.

- **Drag** a keyframe to slide it in time. Its value stays, and the Graph Editor moves along. It sticks to the playhead and to the
  ends of clips; hold Ctrl for no sticking.
- **Several:** Ctrl + click, or drag a box over them in the rows. Click a name to select all of that row and to see its curve.
- **Double-click** an empty place in a row to add a keyframe, **Delete** to delete the selected ones, right-click for the curve.

### Time Remap (Alt+T)

Select a video, a sound or a pre-comp and press **Alt+T**, or use **Time Remap** in the Inspector under Speed. The clip gets
a curve that says which second of the footage is seen when, with a keyframe at both ends. At first nothing looks different.

- **Freeze:** two keyframes with the same value. **Backward:** the curve goes down. **Faster:** it gets steeper.
- The clip can be pulled longer than its file; the last keyframe's picture stays. Other keyframes don't move.
- Sound follows along, higher or lower with the speed. Where the picture stands still it is silent.
- It works together with the Speed Ramp. Alt+T again removes it.

### Linking clips

A linked layer moves, grows and turns along with another one, like a child with its parent in After Effects. It keeps a
position, size and keyframes of its own on top of that, so it can still be dragged where you want.

- **Link:** drag the link icon beside a layer's name onto another layer. Or select the leading clip, Ctrl+click the others and
  choose **Link Selected Clips** in the right-click menu.
- **Chain:** link a third layer to the second one, and so on.
- **See what is linked:** the timeline draws a line with an arrow to the leading layer and names it below the layer's own
  name. Point at the link icon for the whole chain. In the preview, dashed lines join the selected layer with the linked ones.
- **Onto the other clip:** "Put It on That Clip" in the Inspector, or "Link Selected Clips in the Same Place".
- **Movement:** "Exactly where that clip is" locks the layer to the other one. Its numbers are gray then.
- **What is linked:** the check boxes. Without Position, text only takes over the zoom and the rotation.
- **Timing:** "Same moment on the timeline" for clips above each other, "Both from their beginning" for clips that come one
  after the other. The app chooses the one that fits.
- **Unlink** leaves the layer where it is at the playhead. **Unlink and Keep the Movement** turns the movement into keyframes
  of its own. Deleting the leading clip does the same. The leading clip can be hidden with its eye.

### Motion blur

- **Turn it on for a clip:** tick **Motion Blur** in the Inspector, right below Link to Another Clip, or use **Layer > Motion
  Blur**. With several clips selected, all get it. The clip then says "blur" on the timeline.
- It only shows while keyframes change the **position, scale or rotation**, also those of a clip that it is linked to or a target
  that it follows. Hold keyframes jump without blur. What moves inside of a video, and the Shake and Twitch effects, are not
  changed by it. Adjustment layers have none.
- **Edit > Settings > Motion Blur** is for all clips, in preview and export. **Shutter angle** is the length of the blur: 360 is the
  smoothest and the standard, 180 is like most cameras, up to 720 is longer. **Shutter phase** moves it earlier or later; minus half
  the angle keeps it in the middle. **Quality** is the number of steps. One check box turns all motion blur off.

### Pre-comps: several layers as one

- **Make one:** select the layers (Ctrl + click) and press **Ctrl+Alt+C**, or right-click > **Pre-compose**. They become one clip
  that can be moved, trimmed, scaled, sped up, linked and have effects like a video. What is see-through stays see-through.
- **Open it:** double-click it on the timeline or in the preview (Alt+Down). You then see only its own layers and can change
  them. **Go back** with the bar over the timeline, for example **Main > Comp 1**, or Alt+Up.
- Comps can be inside of other comps. **Right-click > Add Comp** puts one on the timeline again. All of these, and copies made
  with Ctrl+D, show the same comp: a change inside shows up in each of them.
- The export is always the whole project, also while a comp is open.
- Inside a comp, an adjustment layer only changes what is in that comp.
- Links from a layer in the comp to one outside can't go on. The movement is kept as keyframes instead.

### Preview cache

While you are not playing, finished pictures with all their effects are kept in memory, from the playhead on.

- **Green** over the timeline: ready, plays smoothly. A change takes away only the parts where it is seen.
- **Blue:** Optical Flow or soft Roto Brush edges are ready, but not the whole picture yet.
- **Edit > Settings > Playback > Preview memory** sets how much memory it may use. Automatic is a quarter of the PC's memory,
  up to 8 GB. If a long project doesn't turn green everywhere, give it more. Closing the app empties it.

### Adjustment layers

**Layer > New Adjustment Layer** (Ctrl+Alt+Y) has no picture of its own. Its effects and its blend mode change everything in
the rows below it, for as long as it lasts. Size, position and crop limit it to a part of the picture.

### Roto Brush: cutting something out

Select a video or picture and press **Alt+W**, or open the **Roto** tab.

1. **Paint roughly over the subject.** The AI finds the outline. Paint what is missing, Alt + paint what is too much.
   Ctrl + drag changes the brush size, Esc leaves the tool.
2. **Track** carries the outline through the clip, both ways. The arrows go one way only. Stopping keeps what is done.
3. **Correct:** go to the first frame that is wrong, paint there, and track on from it. It goes on up to the next frame that
   you corrected and already tracked from.
4. **Touch-up** paints the mask exactly, without the AI: for this frame only, or with **Carry on to other frames** as a new
   start for tracking.
5. **Edge:** feather, smooth, grow, steady and clean color. They can have keyframes.
6. **Keep** the subject or the background. Effects then only touch what is left. For text behind a person: duplicate the
   clip, cut out the person in the upper one, and put the text between the two.
7. **Wait for the green bar** over the timeline after changing the edge: blue comes first (the soft edges), then green. The edges are part of the cache: purging it only means that they are made again.
8. **Freeze** locks the finished work and frees the graphics card's memory. It is not needed for speed: every mask is on the
   disk as soon as it is made.

A green line at the bottom of a clip shows where it has masks, small marks show the frames you corrected. Tracking takes
about 0.2 seconds per frame. Hair, smoke and strong motion blur stay difficult: use Feather and Clean color there.

### Masks: cropping and cutting out

Select a clip, picture, text or adjustment layer, then use the buttons at **Add Mask** in the **Effects** tab, **Layer > Mask**, or
the keys. The mask appears in the Effects tab, above the other effects, and in the preview.

- **Square** (Q), **Circle**, **Rectangle:** begin in the middle of the clip.
- **Pen Tool** (G): click around the subject, drag for a curve. Click the first point, double-click or press Enter to finish; then
  it is in the Effects tab. Backspace or Ctrl+Z takes a point back, Esc cancels. On a mask that is there already, a click on its
  line adds a point.
- **Change the shape:** drag a point. Shift + click chooses several. Double-click a point to make it round or sharp, and drag its
  handles. Double-click the line for a new point, Delete removes the chosen ones.
- **Move, resize, turn:** drag inside of it, or the frame around it. Shift keeps the proportions, Alt resizes from the middle, Ctrl
  switches sticking to the edges off. Click beside the mask, or press Esc, to have the clip's own handles again.
- **Settings:** feather, opacity, expansion, inverted. **Mode** says how it works with the masks above it: Add, Subtract, Intersect,
  Difference, or None (only a shape, for the freeze area of Liquify).
- **Something that moves:** click the stopwatch at Mask Path, move the playhead and change the shape again.
- **On an adjustment layer** a mask limits where its effects are seen.

For people and other hard shapes in a moving video, the Roto Brush is less work.

### Effects

Select a clip, picture or text, then choose an effect from the **Effects** menu, from the right-click menu of the clip, or
with **Add Effect** in the **Effects** tab. With several layers selected, all of them get it.

| Group | Effects |
|---|---|
| Motion | Shake, Twitch, Flicker |
| Color | Hue / Saturation / Brightness, Color Correction, Two Colors, Invert, RGB Split, Sharpen and Grain |
| Keying | Luma Key: removes black, white, green or any other color |
| Mask | Square, Circle, Rectangle, Pen Tool |
| Distort | Liquify, Turbulent Displace, Wave Warp, Lens Warp (fisheye, bulge, twirl, ripples), Jaws |
| Light | Deep Glow, God Rays, Edge Glow and Edge Lighting (for cut-outs) |
| Pattern | Cells, Mosaic, Contour Lines, Scan Lines |
| Transition | Whip Transition, Flash |
| Stylize | Motion Tile, Drop Shadow, Edge Detection |
| Blur | Gaussian Blur, Directional Blur, Radial Blur |

- **Change a number:** drag its slider or its name, or type it. Typing often goes further than the slider.
- **Presets:** the button beside Add Effect has ready-made looks, 11 kinds of cells, 13 of mosaic and 9 transitions. Cells,
  Mosaic, Whip, Flash, Jaws and Twitch also have a Preset list in their own settings. Everything can be changed afterward.
- **Transitions at cuts:** put two clips right after each other, move the playhead near the cut and choose **Effects > Whip at
  the Nearest Cut**. Whip and Flash need no keyframes and stay at the cut when you trim.
- **Removing a color (Luma Key):** put it on the clip itself, in a row over what should be seen behind it. **Remove** chooses
  black, white or the key color. For a color, click the **eyedropper** beside Key Color and then the color in the preview: the
  clip is shown without its key until you click (Esc cancels). Presets: Remove Black, Remove White, Green Screen, Blue Screen.
  - Too much or too little is gone: **Tolerance**. Hard edges: **Edge Softness** or **Edge Feather**. A thin line of the old
    color is left: **Edge Thin** 1 to 3 px, or more **Clean Edge Color**. Green light on the subject: **Remove Color Cast**.
  - **Show > Mask** shows what stays (white) and what goes (black). On an adjustment layer the removed parts are black.
- **Stroke around something cut out (Edge Lighting):** cut the subject out with the Roto Brush, then add Edge Lighting. Text works
  as it is.
  - **Start** is where the stroke begins (0 at the edge, higher leaves a gap, below 0 lies on the subject), **Expand** is how far it
    goes from there. With keyframes it grows outward, see the preset Expanding Line.
  - **Feather Outward** and **Feather Inward** fade each side on its own, to a hundredth of a pixel. **Falloff** changes how.
    **Smooth Outline** calms a rough roto edge without changing the subject.
  - **Show > Only the Edge** removes the subject. **Blend Mode** is for where the stroke lies on the subject; Normal is a plain stroke.
  - **Color From** has one color, gradients (outward, across, around), one color for each side, or the subject's own colors.
  - **Glow** has its own colors, also as a gradient. **Wave Height** above 0 makes the outline wavy or jagged.
  - **Made Of** adds detailed, moving fire, water, energy or smoke. The presets Lightsaber, Detailed Fire, Engulfed in Fire, Blue Fire,
    Water, Energy, Dark Energy and Smoke are good places to start.
- **Drop Shadow:** for cut-outs, text and small pictures, with direction, distance, softness and spread.
- **Glowing outline:** cut the subject out with the Roto Brush, then add Edge Glow. For another background, duplicate the clip,
  turn the cut-out of the lower one off and give it Red Cracks, Flowing Contours or Red Background.
- **Text letter by letter:** select the text and choose Appear and Disappear under **Text Animation** in the Inspector.
- **Order:** effects work from top to bottom. The arrows of an effect move it, the check box turns it off, the round arrow
  resets it.
- **Keyframes:** click the stopwatch beside a number, move the playhead and change the number. The buttons below it go from
  keyframe to keyframe, add or remove one, and choose Linear, Ease or Hold.
- **AGONY Twitch 1 to 5:** After Effects presets by AGONY, in the Preset list of Twitch and under Presets > Twitch. They begin at the
  playhead and bring Shake, Flicker and warps along. The twitch itself lasts 0.6 to 1 second, but Shake and Flicker go on for the
  whole clip, as in the files. For a short hit, put the preset on an adjustment layer and make that as long as the hit.
- **Agony Style, Hard Twitch, Wild Twitch:** groups under Presets for edits to music. Put the playhead on the beat first. They last
  0.1 to 1.2 seconds and leave the rest of the clip alone (**Blend with Original** has keyframes that turn them off). Only Slow Float
  goes on for the whole clip. Build-Up Slam hits 0.5 seconds after the playhead. Some flash, their tips say so.
- **Your own presets:** **Save as Custom Preset** in the Effects tab. Give it a name and tick the effects that belong to it. It is under
  **Custom Presets** in Add Effect, in Presets and in the Effects menu, for all projects. Its keyframes begin at the playhead. Rename and
  delete are in the same menu; a name that exists already is replaced.
- **Amplitude, Frequency, Random Seed:** how strong, how often, and which random pattern. **New** beside Random Seed tries
  another one. Frequencies and speeds can have keyframes.
- **Twitch, part by part:** Slide, Scale, Light, Color and Blur each have a check box, an amplitude, a frequency and Twitches per Second.
- **Hiding edges:** add Motion Tile with the preset **Hide Edges** and keep it above effects like Shake or Twitch. Output Width and
  Output Height say how far the copies go, Mirror Edges avoids seams.
- **Footage outside of the preview:** effects on an adjustment layer use it, and so do effects on a comp that fills
  the picture. Edges are mirrored only where the footage ends. A smaller or cropped comp keeps its borders.
- **An adjustment layer that other clips are linked to** has its effects everywhere, also when it moves out of the picture. To limit
  it to a part, make it smaller than the picture or crop it.
- **Black bars:** add Jaws and choose Black Bars or another preset. The center shows the layers below; Completion opens the bars.
  Teeth Show and Opening Show decide what is seen in each, Invert swaps them.
- **Liquify:** choose a tool in its settings and paint in the preview: Warp, Turbulence, Twirl (both ways), Pucker, Bloat, Shift
  Pixels, Reflection, Clone (Alt + click first on what to copy) and Reconstruction, which takes it back. Ctrl + drag changes the
  brush size, Alt turns most tools around, Esc leaves the brush. **View Mesh** shows the distortion. To let the picture melt into
  its new shape, give **Distortion Percentage** keyframes. **Freeze Area Mask** protects what is inside of a mask.
- **Center of an effect:** drag the crosshair in the preview (God Rays, Lens Warp, Jaws, Radial Blur).
- **Jaws as a transition:** put the new clip in the row below, where the upper one ends. Give Completion of the upper clip a
  keyframe with 0 % and, at its end, one with 100 %.
- **Use the same effects on other clips:** right-click a clip and choose **Copy Effects** (Ctrl+Shift+C), then right-click the
  other one and choose **Paste Effects** (Ctrl+Shift+V). Settings and keyframes come along. With several clips selected, all get
  them. **Paste and Replace Effects** removes the old ones first. The copy icon of an effect copies only that one. The same
  buttons are at the top of the Effects tab.

### Motion tracking

All of this is in the **Tracking** tab.

1. **Drop a target:** drag **Add Target** onto the preview, or press T and click. Keep the button down to find the exact
   place with the magnifying glass. Corners and small details work best; plain walls and straight edges slide.
2. **Track Clip** follows it through the clip, both ways from the playhead. The arrows beside it go one way only.
3. **Stabilize:** "Hold the target still" for a camera that should not move, "Smooth out the shaking" for one that should.
   With two or more targets, rotation and size can be stabilized as well.
4. **Follow:** select a text, picture or other clip and choose a target. It then moves along with it.

The inner box is what is looked for, the outer box is where. Drag their corners to change them; a larger outer box copes
with faster movement. If a target is lost, drag it back to its place in that frame and track on from there. Delete removes
the target you clicked last.

### Zoom, over the timeline or the graph

| Action | What it does |
|---|---|
| Alt + scroll | Zoom the timeline and the graph together, around the mouse |
| Scroll, or drag with the middle button | Move along the timeline. Over the layer names: up and down. |
| Alt + Shift + scroll, over the graph | Zoom the graph up and down |
| Drag the thin gray bar or its ends | Move or zoom. Double-click it to see everything. |

### Projects

Save with Ctrl+S. A project file (`.vfxproj`) holds your edits and where your files are, not the files themselves, so keep
the videos, pictures and sounds. If you used the Roto Brush, there is also a folder named after the project, ending in
"masks", beside it. **Keep both together when you move the project.** A safety copy is written every 30 seconds and offered after a crash.

The first video or picture decides the project's size, the first video its frame rate. Change both in
**File > Project Settings**.

### Keys

You can change all of these except Esc in **Edit > Settings > Controls**.

| Key | What it does |
|---|---|
| Space | Play or pause |
| Left / Right | One frame back or forward (with Shift: one second) |
| Home / End | Start or end |
| I / O | Trim: start or end the selected clip at the playhead |
| S | Split |
| K | Add a speed keyframe to the selected clip |
| U | Show or hide the keyframes below the clips |
| Alt+T | Time Remap on or off |
| Delete | Delete the selected keyframe or layer |
| Ctrl+Z / Ctrl+Shift+Z | Undo / redo |
| Ctrl+T / Ctrl+D / Ctrl+A | Add text, duplicate, select all |
| Ctrl+] / Ctrl+[ | Layer up or down |
| T | Add a tracking target |
| Q / G | Add a square mask / pen tool |
| Alt+W | Roto Brush on or off |
| Ctrl+Alt+Y | New adjustment layer |
| Ctrl+Alt+C | Pre-compose |
| Alt+Down / Alt+Up | Open the selected comp / go back |
| Ctrl+Shift+C / Ctrl+Shift+V | Copy / paste effects |
| N / L / M | Snapping, loop, sound |
| = / - / ; | Zoom in, zoom out, see everything |
| F, or double-click the preview | Fullscreen (Esc leaves it) |
| Ctrl+N / Ctrl+O / Ctrl+S / Ctrl+Shift+S | New, open, save, save as |
| Ctrl+I / Ctrl+E / Ctrl+, | Import, export, settings |

Change the colors in **Edit > Settings > Preferences**.

## Where things are kept

| What | Where |
|---|---|
| Settings | `%APPDATA%\VideoPlayer\settings.json` |
| Cache | `%LOCALAPPDATA%\VideoPlayer\Cache`, or the folder chosen in **Edit > Settings** |
| Safety copy of the project | `%LOCALAPPDATA%\VideoPlayer\autosave.vfxproj` |
| Roto Brush masks | `<project name> masks` beside the project file; before the first save in `%LOCALAPPDATA%\VideoPlayer\Roto` |
| Log | `%LOCALAPPDATA%\VideoPlayer\logs\app.log` (hard crashes: `crash.log` beside it) |

Paste such a path into the address bar of File Explorer to open it. The packaged app and the version run from source share
all of these.

To remove the app: run `remove_open_with.bat` if you used it, then delete the shortcut, the project folder and the folders
above.

## Installing what is needed to build it

1. Install **Python 3.13 (64-bit)** from python.org. Newer versions don't work, because the AI package has no build for
   them.
2. Open PowerShell in this folder and run these two lines, one after the other:

   ```powershell
   py -3.13 -m venv .venv
   ```

   ```powershell
   .venv\Scripts\python.exe -m pip install -r requirements.txt
   ```

3. Check that the `bin` folder is filled:

   | Folder | Contents | From |
   |---|---|---|
   | `bin\ffmpeg` | `ffmpeg.exe`, `ffprobe.exe` and their DLLs | github.com/BtbN/FFmpeg-Builds, a "win64-gpl-shared" build of FFmpeg 8.1 |
   | `bin\rife` | `rife-ncnn-vulkan.exe`, `vcomp140.dll` | github.com/TNTwise/rife-ncnn-vulkan, release 20250112 |
   | `bin\rife\models` | `rife-v4.25-lite`, `rife-v4.25`, `rife-v4.25-heavy` | the same RIFE download |
   | `bin\sam2` | four `.onnx` files, the AI of the Roto Brush | huggingface.co/jax-image-tools/sam21-tiny-video-onnx |

**Keep a backup of `bin`.** Old FFmpeg builds disappear from GitHub. The one used is n8.1.4-43-gfc652537fd (2026-12-18).

## Running from source and rebuilding

- **Run from source:** double-click `run.bat`. Changes to the code show up right away.
- **Rebuild:** close the app and double-click `scripts\build.bat`. It takes under a minute. The old version is only replaced
  when the new one is complete. The shortcut keeps working.
- **Make the setup file for others:** double-click `scripts\build_installer.bat`. It needs Inno Setup 6
  (`winget install --id JRSoftware.InnoSetup --exact --scope user`) and makes `dist\FXEditor-Setup-<version>.exe`. Raise
  `VERSION` in `app\common\brand.py` before you share a new one.
- **Run the checks,** one file of the `tests` folder at a time:

  ```powershell
  .venv\Scripts\python.exe -m unittest tests.test_editor_window
  ```

## Troubleshooting

**Look in the log first.** `app.log` usually names the problem.

### Optical Flow
- **"AI engine not available":** the app found no graphics card that supports Vulkan. Install the newest driver from
  amd.com or nvidia.com and restart the PC. Exports still work, with a slower method.
- **It stopped working after a driver update:** restart the PC first. If that doesn't help, reinstall the driver and pick
  "Factory Reset" (AMD) or "Clean installation" (NVIDIA).
- **Is the card found at all?** Run this in PowerShell. It should list your graphics card:

  ```powershell
  bin\rife\rife-ncnn-vulkan.exe -l
  ```

- **It is very slow:** choose the separate graphics card, not one like "AMD Radeon(TM) Graphics" or "Intel UHD", under **Edit > Settings > Optical Flow**.
- **The PC stutters, or the driver restarts:** set **Graphics card use** to Light. Remove any overclock or undervolt, since
  AI work is a heavier load than most games.
- **The preview stops early:** the cache or the disk is full. The bottom of the window says which.

### Roto Brush
- **Masks are missing after opening a project:** the folder that ends in "masks" was not moved along. Put it beside the
  project file and open the project again.
- **The AI loses the subject:** go to the first wrong frame, paint over the subject again and track on. Shorter clips and
  clear contrasts work best.
- **Very slow:** the graphics card could not be used and the processor does the work. `app.log` says why; a new driver
  usually helps.

### Playback and export
- **The preview stutters:** many large videos on top of each other can be too much. Hide layers with the eye. Exports are
  not affected.
- **A layer is missing after opening a project:** its file was moved or renamed. Put it back and open the project again.
- **The Export window says "processor":** the driver of the graphics card is missing or too old (NVIDIA: 570 or newer), or the
  card can't make this format, for example AV1 before RTX 40 and RX 7000. The app then uses the processor, which is
  slower.
- **The video plays in slow motion on the phone:** many phones do that with videos of more than 60 frames per second. Choose
  **Frame rate > 60 fps** in the Export window. It is already chosen for projects with more, for example 120 fps. Speed, length and
  sound stay the same.
- **Colors look different after an export:** HDR and 10-bit videos become 8-bit with Optical Flow or speed changes.

### Starting and building
- **Windows protected your PC:** this can appear because the app isn't signed. If you built it yourself or trust where it is from, choose
  **More info > Run anyway**.
- **The shortcut does nothing:** the project was moved. Run `create_shortcut.bat` again.
- **"FX Editor is still open" while building:** close it. If no window is open, end `FXEditor.exe` in Task
  Manager.
- **The app doesn't start at all:** install it again. From source: double-click `run.bat`. If that works, run `build.bat` again.

## Licences

FX Editor is free software under the GNU General Public License, version 3: see `LICENSE`. You may use, change and share it. Whoever
shares it, changed or not, has to offer the source code under the same licence.

It contains FFmpeg (a GPL build), PyAV with x264 and x265, RIFE, SAM 2.1 (Apache 2.0), ONNX Runtime (MIT), Qt (LGPL) and 40 font
families from Google Fonts. `scripts\internal\licenses.txt` says where their source code is; the licences of the fonts are in
`assets\fonts\licenses`.
