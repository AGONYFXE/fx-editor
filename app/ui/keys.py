"""Everything that can have a key, and the standard keys."""
from typing import NamedTuple

from PySide6.QtCore import Qt


class Command(NamedTuple):
    id: str
    group: str
    name: str
    key: str  # the standard key, as Qt writes it
    repeat: bool = False


COMMANDS = (
    Command("play", "Playback", "Play or pause", "Space"),
    Command("step_back", "Playback", "One frame back", "Left", True),
    Command("step_forward", "Playback", "One frame forward", "Right", True),
    Command("jump_back", "Playback", "One second back", "Shift+Left", True),
    Command("jump_forward", "Playback", "One second forward", "Shift+Right", True),
    Command("go_start", "Playback", "Go to the start", "Home"),
    Command("go_end", "Playback", "Go to the end", "End"),
    Command("loop", "Playback", "Loop on or off", "L"),
    Command("mute", "Playback", "Sound on or off", "M"),
    Command("fullscreen", "Playback", "Fullscreen", "F"),
    Command("trim_start", "Layers", "Trim: start the clip at the playhead", "I"),
    Command("trim_end", "Layers", "Trim: end the clip at the playhead", "O"),
    Command("trim_reset", "Layers", "Bring back everything that was trimmed off", ""),
    Command("split", "Layers", "Split at the playhead", "S"),
    Command("add_text", "Layers", "Add text", "Ctrl+T"),
    Command("add_adjust", "Layers", "New adjustment layer", "Ctrl+Alt+Y"),
    Command("flow", "Layers", "Optical Flow on or off", ""),
    Command("time_remap", "Layers", "Time remap on or off", "Alt+T"),
    Command("motion_blur", "Layers", "Motion blur on or off", ""),
    Command("precompose", "Layers", "Pre-compose: several layers become one", "Ctrl+Alt+C"),
    Command("open_comp", "Layers", "Open the selected comp", "Alt+Down"),
    Command("close_comp", "Layers", "Close the comp and go back", "Alt+Up"),
    Command("duplicate", "Layers", "Duplicate", "Ctrl+D"),
    Command("select_all", "Layers", "Select all layers", "Ctrl+A"),
    Command("layer_up", "Layers", "Move one layer up", "Ctrl+]"),
    Command("layer_down", "Layers", "Move one layer down", "Ctrl+["),
    Command("add_target", "Layers", "Add a tracking target", "T"),
    Command("track", "Layers", "Track the clip, or stop tracking", ""),
    Command("roto", "Layers", "Roto Brush on or off", "Alt+W"),
    Command("mask_square", "Layers", "Add a square mask", "Q"),
    Command("mask_circle", "Layers", "Add a circle mask", ""),
    Command("mask_rectangle", "Layers", "Add a rectangle mask", ""),
    Command("pen", "Layers", "Pen tool: draw a mask", "G"),
    Command("copy_effects", "Layers", "Copy the effects of a layer", "Ctrl+Shift+C"),
    Command("paste_effects", "Layers", "Paste effects", "Ctrl+Shift+V"),
    Command("snap", "Layers", "Snapping on or off", "N"),
    Command("add_key", "Graph Editor", "Add a keyframe at the playhead", "K"),
    Command("delete_key", "Graph Editor", "Delete the selected keyframes or layer", "Del"),
    Command("ramp", "Graph Editor", "Speed Ramp on or off", ""),
    Command("show_keys", "Timeline", "Show or hide the keyframes below the clips", "U"),
    Command("zoom_in", "Timeline", "Zoom in", "=", True),
    Command("zoom_out", "Timeline", "Zoom out", "-", True),
    Command("zoom_fit", "Timeline", "Show everything", ";"),
    Command("undo", "App", "Undo", "Ctrl+Z", True),
    Command("redo", "App", "Redo", "Ctrl+Shift+Z", True),
    Command("new", "App", "New project", "Ctrl+N"),
    Command("open", "App", "Open a project", "Ctrl+O"),
    Command("save", "App", "Save the project", "Ctrl+S"),
    Command("save_as", "App", "Save the project as", "Ctrl+Shift+S"),
    Command("import", "App", "Import files", "Ctrl+I"),
    Command("export", "App", "Export", "Ctrl+E"),
    Command("settings", "App", "Settings", "Ctrl+,"),
)


def keys_from(own: dict) -> dict[str, str]:
    """The standard keys with the user's own on top. A key is never used twice."""
    keys = {c.id: own[c.id] if isinstance(own.get(c.id), str) else c.key for c in COMMANDS}
    taken = set()
    for command in sorted(COMMANDS, key=lambda c: c.id not in own):  # the user's choice wins
        if keys[command.id] in taken:
            keys[command.id] = ""
        elif keys[command.id]:
            taken.add(keys[command.id])
    return keys


def is_app_key(event) -> bool:
    """Letters and space are of no use in a number box, so they keep working as
    keys of the app while one is active. So do undo and redo."""
    if event.modifiers() & Qt.ControlModifier and event.key() in (Qt.Key_Z, Qt.Key_Y):
        return True
    return event.modifiers() == Qt.NoModifier and (
        event.key() == Qt.Key_Space or Qt.Key_A <= event.key() <= Qt.Key_Z)
