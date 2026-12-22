"""The main window: puts the panels together and passes messages between them."""
import logging
import os

from PySide6.QtCore import QByteArray, QEvent, Qt, QTimer
from PySide6.QtGui import QAction, QCursor, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QApplication, QFileDialog, QFrame, QLabel, QMainWindow, QMessageBox, QScrollArea, QVBoxLayout,
    QWidget)

from app.cache.store import GB, DiskCache, format_size, usable
from app.common.brand import NAME
from app.common.paths import log_file
from app.engine.frame_cache import FrameCache, limit_for
from app.engine.motion_blur import Shutter
from app.engine.player import Player
from app.engine.sound import Sounds
from app.export.render import in_use
from app.player.media import AUDIO, IMAGES, MEDIA, MODELS, VIDEOS, MediaInfo
from app.project.channels import REMAP
from app.project.clips import adapt_project, adjustment_layer, layer_from, text_layer
from app.project.comps import everything, nested, on_every_timeline
from app.project.document import Document
from app.project.files import EXTENSION
from app.project.model import TINY, Project
from app.project.things import has_space, make_thing, thing_of
from app.roto.store import MaskStore
from app.settings.store import Settings
from app.timeline.graph_state import GraphState
from app.timeline.speed_state import SpeedState
from app.timeline.view import TimeView
from app.ui.adding import AddPanel, Catalog, Place
from app.ui.cache_bar import CacheBar
from app.ui.comp_bar import CompBar, Comps
from app.ui.controls import ControlBar
from app.ui.effect_controls import EffectControls
from app.ui.export_dialog import ExportDialog
from app.ui.export_runner import ExportRunner
from app.ui.flow_manager import FlowManager
from app.ui.graph import Graph
from app.ui.graph_tools import GraphTools
from app.ui.inspector import Inspector
from app.ui.keys import COMMANDS, keys_from
from app.ui.layer_timeline import TIMELINE_LEFT, LayerTimeline
from app.ui.navigator import Navigator
from app.ui.number_box import NumberBox, TimeBox
from app.ui.playhead import PlayheadSlider
from app.ui.project_dialog import ProjectDialog
from app.ui.project_files import ProjectFiles
from app.ui.project_panel import ProjectPanel, dropped_files, same_file
from app.ui.purge import Purger, PurgeMenu
from app.ui.rate_box import RateBox
from app.ui.roto import RotoTool
from app.ui.roto_controls import RotoControls
from app.ui.settings_dialog import SettingsDialog
from app.ui.speed_controls import SpeedControls
from app.ui.timeline_tools import TimelineTools
from app.ui.tracking import Tracking
from app.ui.tracking_controls import TrackingControls
from app.ui.timeline_widget import ZOOM_SPEEDS, wheel_options
from app.ui.video_area import VideoArea
from app.ui.workspace import Workspace

log = logging.getLogger("window")

BEGIN = "Drag videos, pictures or sounds onto the timeline to begin"
FULLSCREEN_HIDE_MS = 2500
SOUND_SETTLE_MS = 250  # changed sound is prepared once the changes stop
SHORTEST_VIEW_S = 10.0
NOT_A_TIME = "That isn't a time. Use a form like 00:01:23.450"


def column(*widgets: QWidget) -> QWidget:
    """Widgets below each other, without gaps."""
    result = QWidget()
    layout = QVBoxLayout(result)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(0)
    for widget in widgets:
        layout.addWidget(widget)
    return result


class UpDownArea(QScrollArea):
    """Scrolls up and down only, and is never narrower than its content."""

    def __init__(self, content: QWidget):
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setWidget(content)
        content.installEventFilter(self)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.LayoutRequest:
            self.updateGeometry()  # it may need to be wider now
        return super().eventFilter(watched, event)

    def minimumSizeHint(self):
        size = super().minimumSizeHint()
        size.setWidth(self.widget().minimumSizeHint().width() + self.verticalScrollBar().sizeHint().width())
        return size


class MainWindow(QMainWindow):
    def __init__(self, settings: Settings):
        super().__init__()
        self.settings = settings
        self._arranged = False
        self._was_maximized = False
        self._waiting: dict[str, list[tuple[float, int]]] = {}  # files to put on the timeline once they are read: when, in which row
        self.setAcceptDrops(True)

        folder = settings.get("cache_folder")
        self._cache_missing = bool(folder) and not usable(folder)  # e.g. a drive that isn't connected
        self.cache = DiskCache("" if self._cache_missing else folder, max(1, settings.get("cache_gb")) * GB)
        self.cache.start_check()
        self.purger = Purger(self)

        self.document = Document(self)
        self.sounds = Sounds(self.cache, self)
        self.player = Player(self.sounds, self)
        self.flow = FlowManager(self.document, settings, self.cache, self)
        self.player.segment_for = lambda layer, seconds: self.flow.preview.segment_at(layer.id, layer.path, seconds)
        self.masks = MaskStore()
        self.files = ProjectFiles(self.document, settings, self, self.masks)
        if not self.files.has_copy:  # it may still need old masks
            self.masks.tidy()
        self.exports = ExportRunner(self)

        self.document.now = lambda: self.player.position
        self.tracking = Tracking(self.document, self.player, self)
        self.roto = RotoTool(self.document, self.player, self.masks, self.cache, self)
        self.video = VideoArea(self.document, self.player, self.tracking, self.roto)
        self.frames = FrameCache(self.roto.shown, self.player.segment_for, self.flow.look,
                                 limit_for(settings.get("preview_gb")), self)
        self.video.canvas.frames = self.frames
        self._apply_shutter()
        self.player.covered = lambda begin, end: self.player.as_finished and self.frames.covers(begin, end)
        self.view = TimeView(self)  # the timeline and the graph zoom together
        self.view.left = TIMELINE_LEFT
        self.playhead = PlayheadSlider(self.view)
        self.cache_bar = CacheBar(self.playhead)
        self.navigator = Navigator(self.view)
        self.timeline = LayerTimeline(self.document, self.sounds, self.view)
        self.timeline.snapping = settings.get("snapping")
        self.tools = TimelineTools()
        self.comps = Comps(self.document, self.player.show_frame, self)
        self.comp_bar = CompBar(self.document, self.comps)
        self.tools.buttons["snap"].setChecked(self.timeline.snapping)
        self.controls = ControlBar()
        self.rate_box = RateBox(self.document)
        self.tools.add_right(self.rate_box, self.controls.export_button)
        self.tracking_controls = TrackingControls(self.document, self.player, self.tracking)
        self.effect_controls = EffectControls(self.document, self.player)
        self.video.set_effects(self.effect_controls)
        self.roto_controls = RotoControls(self.document, self.roto)
        self.speed = SpeedState(self.document, self)
        self.graph_state = GraphState(self.document, self.speed, self)
        self.timeline.keys.graph = self.graph_state
        self.document.replaced.connect(self.timeline.keys.close_all)
        self.graph_state.changed.connect(self.timeline.update)
        self.speed_lane = Graph(self.graph_state, self.document, self.view)
        self.graph_tools = GraphTools(self.graph_state, self.document)
        self.speed_controls = SpeedControls(self.speed, self.document)
        self.inspector = Inspector(self.document)
        self.inspector.add_speed(self.speed_controls)
        self.speed_controls.remap_button.clicked.connect(self.toggle_remap)
        self.project = ProjectPanel()
        self.catalog = Catalog(self.document)
        self.catalog.pictures = self.timeline.pictures
        self.adding = AddPanel(self.document, self.catalog)
        self.seek = PlayheadSlider()  # only in fullscreen, where the timeline is hidden
        self.seek.hide()

        # Everything under the picture, so fullscreen can hide it as one.
        self.panel = column(self.seek, self.controls, self.exports.strip)
        preview = column(self.video, self.panel)
        preview.layout().setStretch(0, 1)
        timeline = column(self.tools, self.comp_bar, self.navigator, self.cache_bar, self.playhead, self.timeline)
        timeline.layout().setStretch(5, 1)
        graph = column(self.graph_tools, self.speed_lane)
        graph.layout().setStretch(1, 1)
        self.workspace = Workspace(self, {
            "project": ("Project", self.project), "effects": ("Effects", self._padded(self.effect_controls)),
            "add": ("Add", self.adding),
            "preview": ("Preview", preview), "inspector": ("Inspector", UpDownArea(self.inspector)),
            "tracking": ("Tracking", self._padded(self.tracking_controls)),
            "roto": ("Roto", UpDownArea(self.roto_controls)), "graph": ("Graph Editor", graph),
            "timeline": ("Timeline", timeline)})

        self.project_label = QLabel()
        self.flow_label = QLabel()
        self.statusBar().addPermanentWidget(self.flow_label)
        self.statusBar().addPermanentWidget(self.project_label)
        self.statusBar().showMessage(
            "The chosen cache folder is not available. Using the standard one for now" if self._cache_missing else
            BEGIN)

        self._build_menu()
        self._build_shortcuts()
        self._hide_timer = QTimer(self, singleShot=True, interval=FULLSCREEN_HIDE_MS)
        self._hide_timer.timeout.connect(self._hide_fullscreen_controls)
        self._sound_timer = QTimer(self, singleShot=True, interval=SOUND_SETTLE_MS)
        self._sound_timer.timeout.connect(self._prepare_sounds)

        self._apply_options()
        screen = self.screen().availableGeometry()
        self.resize(min(1600, round(screen.width() * 0.9)), min(980, round(screen.height() * 0.9)))
        geometry = settings.get("window_geometry")
        if geometry:
            self.restoreGeometry(QByteArray.fromBase64(geometry.encode("ascii", "ignore")))

        self._connect()
        # The list of earlier versions, which had no projects yet.
        media = tuple(path for path in settings.get("media") if isinstance(path, str) and os.path.isfile(path))
        settings.set("media", [])
        self.document.reset(Project(media=media))
        self.controls.volume_slider.setValue(max(0, min(100, settings.get("volume"))))
        self.controls.mute_button.setChecked(settings.get("muted"))

    # --- setup ---

    @staticmethod
    def _padded(controls: QWidget) -> QWidget:
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.addWidget(controls)
        layout.addStretch()
        return UpDownArea(content)

    def _build_menu(self):
        def action(menu, text, handler, command=""):
            item = QAction(text, self)
            item.triggered.connect(lambda: handler())
            menu.addAction(item)
            if command:
                self._menu_keys[command] = item
            return item

        self._menu_keys: dict[str, QAction] = {}
        files, document = self.files, self.document
        file_menu = self.menuBar().addMenu("&File")
        action(file_menu, "&New Project", files.new, "new")
        action(file_menu, "&Open Project...", files.choose, "open")
        self.recent_menu = file_menu.addMenu("Open &Recent")
        self.recent_menu.aboutToShow.connect(self._fill_recent)
        file_menu.addSeparator()
        action(file_menu, "&Save", files.save, "save")
        action(file_menu, "Save &As...", files.save_as, "save_as")
        file_menu.addSeparator()
        action(file_menu, "&Import...", self.choose_import, "import")
        self.export_action = action(file_menu, "&Export...", self.choose_export, "export")
        file_menu.addSeparator()
        action(file_menu, "Project Se&ttings...", self.choose_project_settings)
        file_menu.addSeparator()
        action(file_menu, "E&xit", self.close)
        edit_menu = self.menuBar().addMenu("&Edit")
        self.undo_action = action(edit_menu, "&Undo", self.undo, "undo")
        self.redo_action = action(edit_menu, "&Redo", self.redo, "redo")
        edit_menu.addSeparator()
        self.purge_menu = PurgeMenu(self.cache, self)
        edit_menu.addMenu(self.purge_menu)
        edit_menu.addSeparator()
        action(edit_menu, "&Settings...", self.choose_settings, "settings")
        layer_menu = self.menuBar().addMenu("&Layer")
        action(layer_menu, "Add &Text", lambda: self.add_text(self._at_mouse()), "add_text")
        action(layer_menu, "New Ad&justment Layer", lambda: self.add_adjustment(self._at_mouse()), "add_adjust")
        self._add_menu = layer_menu.addMenu("&Add")
        self._add_menu.aboutToShow.connect(self._fill_add_menu)
        layer_menu.addSeparator()
        self._layer_actions = [
            action(layer_menu, "&Split at the Playhead", self.split, "split"),
            action(layer_menu, "Trim: Start at the &Playhead", lambda: self.trim("start"), "trim_start"),
            action(layer_menu, "Trim: &End at the Playhead", lambda: self.trim("end"), "trim_end"),
            action(layer_menu, "Bring &Back What Was Trimmed", self.untrim, "trim_reset")]
        layer_menu.addSeparator()
        self._blur_action = action(layer_menu, "&Motion Blur", self.inspector.toggle_motion_blur, "motion_blur")
        self._remap_action = action(layer_menu, "Time Remap", self.toggle_remap, "time_remap")
        self._keys_action = action(layer_menu, "Show or &Hide Keyframes", self.show_keys, "show_keys")
        self._flow_action = action(layer_menu, "Optical &Flow", lambda: self.timeline.toggle_flow(), "flow")
        self._layer_actions += [
            action(layer_menu, "&Duplicate", document.duplicate_selected, "duplicate"),
            action(layer_menu, "Move &Up", lambda: self._reorder(-1), "layer_up"),
            action(layer_menu, "Move Dow&n", lambda: self._reorder(1), "layer_down"),
            action(layer_menu, "De&lete", document.delete_selected)]
        layer_menu.addSeparator()
        comps = self.comps
        self._comp_actions = [action(layer_menu, "Pre-&compose", comps.precompose, "precompose"),
                              action(layer_menu, "&Open Comp", lambda: comps.open(), "open_comp"),
                              action(layer_menu, "Close Comp and &Go Back", comps.back, "close_comp"),
                              action(layer_menu, "Rena&me Comp...", comps.rename)]
        self._add_comp_menu = layer_menu.addMenu("Add Comp to the Time&line")
        self._add_comp_menu.aboutToShow.connect(lambda: comps.fill_menu(self._add_comp_menu))
        layer_menu.addSeparator()
        links = self.inspector.links
        self._link_actions = [action(layer_menu, "L&ink Selected Clips", lambda: links.link_selected()),
                              action(layer_menu, "Link Selected Clips in the Same &Place", lambda: links.link_selected(True))]
        self._link_menu = layer_menu.addMenu("Link T&o")
        self._link_menu.aboutToShow.connect(lambda: links.fill_menu(self._link_menu))
        self._link_actions += [self._link_menu.menuAction(),
                               action(layer_menu, "Unlin&k", links.unlink),
                               action(layer_menu, "Unlink and Keep the &Movement", links.unlink_keeping)]
        layer_menu.addSeparator()
        action(layer_menu, "Add Tracking Tar&get", self.add_target, "add_target")
        action(layer_menu, "Trac&k Clip", self.track, "track")
        action(layer_menu, "&Roto Brush", self.toggle_roto, "roto")
        for name, item in self.effect_controls.fill_masks(layer_menu.addMenu("Mas&k")).items():
            self._menu_keys[name] = item
        layer_menu.addSeparator()
        action(layer_menu, "Select &All", lambda: document.select([x.id for x in document.project.layers]), "select_all")
        self._layer_menu = layer_menu
        effects_menu = self.menuBar().addMenu("E&ffects")
        self.effect_controls.fill_menu(effects_menu)
        effects_menu.addSeparator()
        self.effect_controls.fill_presets(effects_menu.addMenu("P&resets"))
        action(effects_menu, "&Whip at the Nearest Cut", self.effect_controls.whip_at_cut)
        effects_menu.addSeparator()
        self._copy_actions = [
            action(effects_menu, "&Copy Effects", lambda: self.effect_controls.copy(), "copy_effects"),
            action(effects_menu, "&Paste Effects", lambda: self.effect_controls.paste(), "paste_effects"),
            action(effects_menu, "Paste and &Replace Effects", lambda: self.effect_controls.paste(True))]
        self._effects_menu = effects_menu
        window_menu = self.menuBar().addMenu("&Window")
        self.workspace.fill_menu(window_menu)
        window_menu.addSeparator()
        action(window_menu, "&Standard Workspace", self.workspace.arrange)
        action(window_menu, "&Big Graph Workspace", lambda: self.workspace.arrange("graph"))
        window_menu.addSeparator()
        self.my_workspace_action = action(
            window_menu, "&My Workspace", self._use_my_workspace)
        self.my_workspace_action.setEnabled(bool(self.settings.get("my_workspace")))
        action(window_menu, "Sa&ve as My Workspace", self._save_my_workspace)

    def _fill_recent(self):
        self.recent_menu.clear()
        paths = [path for path in self.settings.get("recent") if isinstance(path, str) and os.path.isfile(path)]
        for path in paths:
            self.recent_menu.addAction(os.path.basename(path).replace("&", "&&"),
                                       lambda path=path: self.files.open(path)).setToolTip(path)
        if not paths:
            self.recent_menu.addAction("Nothing yet").setEnabled(False)

    def _save_my_workspace(self):
        self.settings.set("my_workspace", self.workspace.save())
        self.settings.save()
        self.my_workspace_action.setEnabled(True)
        self._notice("Saved. Window > My Workspace brings this arrangement back")

    def _use_my_workspace(self):
        if not self.workspace.restore(self.settings.get("my_workspace")):
            self.workspace.arrange()
            self._notice("Your arrangement is from an earlier version with other panels. Please save it again")

    def _build_shortcuts(self):
        handlers = {
            "play": self.toggle_play, "fullscreen": self.toggle_fullscreen,
            "step_back": lambda: self._step(-1), "step_forward": lambda: self._step(1),
            "jump_back": lambda: self._jump(-1), "jump_forward": lambda: self._jump(1),
            "go_start": lambda: self._go_to_end(-1), "go_end": lambda: self._go_to_end(1),
            "loop": self.controls.loop_button.toggle, "mute": self.controls.mute_button.toggle,
            "add_key": self._add_keyframe, "delete_key": self._delete, "ramp": self.speed_controls.ramp_button.click,
            "snap": self.tools.buttons["snap"].click,
            "zoom_in": lambda: self._zoom(1), "zoom_out": lambda: self._zoom(-1), "zoom_fit": self.speed_lane.fit}
        self._shortcuts: dict[str, QShortcut] = {}
        for command in COMMANDS:
            if command.id not in self._menu_keys:
                shortcut = self._shortcuts[command.id] = QShortcut(self)
                shortcut.setAutoRepeat(command.repeat)
                shortcut.activated.connect(handlers[command.id])
        self._escape = QShortcut(QKeySequence(Qt.Key_Escape), self)
        self._escape.activated.connect(self.exit_fullscreen)
        self._escape.setEnabled(False)

    def _apply_options(self):
        """Keys and mouse, from Settings > Controls."""
        get = self.settings.get
        wheel_options.key, wheel_options.speed = get("zoom_key"), get("zoom_speed")
        wheel_options.reverse = get("zoom_reverse")
        keys = keys_from(get("keys"))
        for command, shortcut in self._shortcuts.items():
            shortcut.setKey(QKeySequence(keys[command]))
        for command, action in self._menu_keys.items():
            action.setShortcut(QKeySequence(keys[command]))
        bar, graph = self.controls, self.graph_tools
        for button, text, command in (
                (bar.play_button, "Play", "play"), (bar.pause_button, "Pause", "play"),
                (bar.back_button, "One frame back", "step_back"),
                (bar.forward_button, "One frame forward", "step_forward"),
                (bar.first_button, "Go to the start", "go_start"), (bar.last_button, "Go to the end", "go_end"),
                (bar.mute_button, "Sound on or off", "mute"), (bar.fullscreen_button, "Fullscreen", "fullscreen"),
                (bar.loop_button, "Loop", "loop"),
                (graph.add_button, "Add a keyframe at the playhead", "add_key"),
                (graph.delete_button, "Delete the selected keyframes", "delete_key"),
                *((button, self.tools.names[command], "delete_key" if command == "delete" else command)
                  for command, button in self.tools.buttons.items())):
            button.setToolTip(f"{text} ({keys[command]})" if keys[command] else text)

    def _connect(self):
        controls, player, document, files = self.controls, self.player, self.document, self.files
        self.video.double_clicked.connect(self._on_preview_double_click)
        self.video.mouse_moved.connect(self._on_mouse_moved)
        controls.play_clicked.connect(player.play)
        controls.pause_clicked.connect(player.pause)
        controls.volume_changed.connect(player.set_volume)
        controls.mute_toggled.connect(player.set_muted)
        controls.loop_button.toggled.connect(lambda on: setattr(player, "loop", on))
        controls.step_clicked.connect(self._step)
        controls.ends_clicked.connect(self._go_to_end)
        controls.fullscreen_clicked.connect(self.toggle_fullscreen)
        controls.export_clicked.connect(self.choose_export)

        self.project.import_clicked.connect(self.choose_import)
        self.project.files_dropped.connect(self.import_files)
        self.project.add_requested.connect(lambda paths: self.add_files(paths))
        self.project.remove_requested.connect(self._remove_files)
        self.project.info_ready.connect(self._on_info)

        self.flow.changed.connect(self._refresh_flow)
        self.flow.frames_ready.connect(player.refresh_sources)
        self.purge_menu.confirmed.connect(self.purge)
        self.purger.done.connect(self._on_purged)
        self.exports.running_changed.connect(self._on_export_running)

        for slider in (self.playhead, self.seek):
            slider.scrub_started.connect(player.begin_scrub)
            slider.scrub_moved.connect(player.scrub_to)
            slider.scrub_finished.connect(lambda seconds: (player.scrub_to(seconds), player.end_scrub()))
        timeline = self.timeline
        timeline.scrub_started.connect(player.begin_scrub)
        timeline.scrub_moved.connect(player.scrub_to)
        timeline.scrub_finished.connect(player.end_scrub)
        timeline.drag_finished.connect(self._refresh_length)
        timeline.edit_requested.connect(self._edit_layer)
        self.comps.notice.connect(self._notice)
        timeline.files_dropped.connect(self.add_files)
        timeline.thing_dropped.connect(lambda key, seconds, row: self.add_thing(key, Place(row, seconds)))
        timeline.space_toggled.connect(self._toggle_space)
        self.adding.wanted.connect(self._add_from_panel)
        self.adding.notice.connect(self._notice)
        timeline.link_requested.connect(self.inspector.links.link_by_id)
        timeline.menu_wanted.connect(self._fill_clip_menu)
        self.tools.clicked.connect(self._on_tool)
        self.tools.zoom_clicked.connect(lambda way: self._zoom(way) if way else self.view.fit())
        self.graph_tools.add_clicked.connect(self._add_keyframe)
        self.graph_tools.notice.connect(self._notice)
        self.graph_tools.fit_button.clicked.connect(self.speed_lane.fit)
        self.graph_tools.time_box.invalid.connect(lambda: self._notice(NOT_A_TIME))

        player.position_changed.connect(self._on_position)
        player.paused_changed.connect(lambda _: self._refresh_playback())
        document.changed.connect(self._on_project)
        document.selection_changed.connect(self._refresh_tools)
        document.history_changed.connect(self._refresh_history)
        files.changed.connect(self._refresh_title)
        files.notice.connect(self._notice)
        self.effect_controls.notice.connect(self._notice)
        for panel in (self.inspector, self.roto_controls):
            panel.notice.connect(self._notice)
            panel.go_requested.connect(player.show_frame)
            player.position_changed.connect(lambda _, panel=panel: panel.follow())
        self.roto.notice.connect(self._notice)
        self.roto_controls.brush_button.clicked.connect(self.video.take_focus)  # for Esc
        self.roto.changed.connect(self.timeline.update)
        self.roto.ahead.changed.connect(self._refresh_flow)
        self.frames.changed.connect(self._refresh_frames)
        self.flow.changed.connect(lambda: self.frames.update(document.project))
        self.roto.changed.connect(self._hold_frames)
        self.tracking.changed.connect(self._hold_frames)
        self.flow.preview.changed.connect(self._edges_again)  # other pictures need other masks
        self.timeline.masks_of = self.roto.shown.masks_of
        self.effect_controls.wanted.connect(lambda: self.workspace.reveal("effects"))
        self.workspace.panels["effects"].visibilityChanged.connect(self.effect_controls.on_shown)
        self.tracking.notice.connect(lambda text: self.statusBar().showMessage(text, 15000))

    # --- the project ---

    def _on_project(self):
        project = self.document.project
        if project.layers and self.statusBar().currentMessage() == BEGIN:
            self.statusBar().clearMessage()
        self.player.mute_below = self.settings.get("mute_below")
        self.player.set_project(project)
        self.frames.update(project)
        self._sound_timer.start()
        last = project.last_frame
        self.playhead.set_maximum(last, project.frame)
        self.seek.set_maximum(last, project.frame)
        self.controls.set_duration(project.duration)
        self._show_position(self.player.position)
        if not self._dragging():
            self._refresh_length()
        self.project.show_files(project.media, {layer.path for layer in everything(project) if layer.path})
        self.project_label.setText(f"{project.width} x {project.height}, {project.rate:.5g} fps")
        for widget in (self.playhead, self.seek):
            widget.setEnabled(bool(project.layers))
        self._refresh_playback()
        self._refresh_tools()
        self._refresh_flow()

    def _refresh_length(self):
        """There is always some room after the last clip to drop things."""
        project = self.document.project
        self.view.set_length(max(project.duration * 1.12, SHORTEST_VIEW_S if project.duration < 5 else 0),
                             project.frame)

    def _prepare_sounds(self):
        self.sounds.prepare(self.document.project, self.settings.get("mute_below"))

    def _refresh_tools(self):
        content, selected = bool(self.document.project.layers), bool(self.document.selection)
        self.tools.set_usable(content, selected)
        video = next((layer.path for layer in reversed(self.document.selected) if layer.path), "")
        self.purge_menu.video = video

    def _refresh_history(self):
        document = self.document
        for action, name, label in ((self.undo_action, "&Undo", document.undo_label),
                                    (self.redo_action, "&Redo", document.redo_label)):
            action.setText(f"{name} {label}".rstrip())
            action.setEnabled(bool(label))
        self._refresh_title()

    def _refresh_title(self):
        self.setWindowTitle(f"{self.files.name}{'*' if self.document.dirty else ''} - {NAME}")

    def undo(self):
        if self.effect_controls.masks.undo_point():
            return
        if not self._dragging():
            self.document.undo()

    def redo(self):
        if not self._dragging():
            self.document.redo()

    def choose_project_settings(self):
        dialog = ProjectDialog(self.document.project, self)
        if dialog.exec():
            self.document.edit("Project settings", dialog.result_project())
        dialog.deleteLater()

    # --- files ---

    def choose_import(self, only_models: bool = False, place: Place | None = None):
        """Into the Project panel, or also to a place on the timeline."""
        def patterns(endings):
            return " ".join(f"*{ending}" for ending in endings)
        models = f"3D models ({patterns((*MODELS, '.fbx'))})"
        others = (f"Videos, pictures, sounds and 3D models ({patterns(MEDIA)})", f"Videos ({patterns(VIDEOS)})",
                  f"Pictures ({patterns(IMAGES)})", f"Sounds ({patterns(AUDIO)})", "All files (*.*)")
        paths, _ = QFileDialog.getOpenFileNames(
            self, "Import", self.settings.get("last_folder"),
            ";;".join((models, *others) if only_models else (*others[:4], models, others[4])))
        if not paths:
            return
        if place:
            self.add_files(paths, place.seconds, place.row)
            return
        self.workspace.reveal("add" if only_models else "project")
        self.import_files(paths)
        self._notice("Drag the files to the timeline, or double-click them")

    def import_files(self, paths: list[str]):
        """Into the Project panel only."""
        paths = [os.path.abspath(path) for path in paths]
        project = self.document.project
        known = {same_file(path) for path in project.media}
        new = tuple(path for path in paths if same_file(path) not in known)
        if paths:
            self.settings.set("last_folder", os.path.dirname(paths[0]))
        if new:
            self.document.edit("Import", project.change(media=(*project.media, *new)))
            self.project.select(new[0])

    def add_files(self, paths: list[str], start: float | None = None, row: int | None = None):
        """Onto the timeline: at a moment, or at the playhead, into a row or above the selected layer."""
        paths = [os.path.abspath(path) for path in paths]
        projects = [path for path in paths if path.lower().endswith(EXTENSION)]
        if projects:
            self.files.open(projects[0])
            return
        if start is None:
            start = self.player.position
        row = self._row(Place(row))
        for path in paths:
            if not os.path.isfile(path):
                self._show_error("That file could not be found.", path)
                continue
            self._waiting.setdefault(same_file(path), []).append((start, row))
        self.import_files([path for path in paths if os.path.isfile(path)])
        for path in paths:
            info = self.project.info(path)
            if info and not info.problem:
                self._on_info(info)
            elif info:  # it may have been repaired or unlocked
                self.project.reader.add(path)

    def _on_info(self, info: MediaInfo):
        if info.picture is not None:
            self.timeline.pictures[info.path] = QPixmap.fromImage(info.picture)
            self.timeline.update()
            self.adding.refresh()
        for start, row in self._waiting.pop(same_file(info.path), []):
            if info.problem:
                self._show_error(info.problem if info.path.lower().endswith((*MODELS, ".fbx")) else
                                 "This file could not be opened. It may be damaged or of an unknown kind.", info.path)
                return
            project = adapt_project(self.document.project, info)
            project, layer = project.add_layer(layer_from(info, project, start), min(row, len(project.layers)))
            self.document.edit(f"Add {info.kind}", project, (layer.id,))
            self.timeline.reveal(layer.id)
            self.timeline.setFocus()  # so that Delete means the clip, not the file in the list
            self._notice(f"Added {layer.name}")

    def _remove_files(self, paths: list[str]):
        gone = {same_file(path) for path in paths}
        project = self.document.project
        left = on_every_timeline(project, lambda layers: [
            layer for layer in layers if not layer.path or same_file(layer.path) not in gone])
        count = len(everything(project)) - len(everything(left))
        self.document.edit("Take out files", left.change(
            media=tuple(path for path in project.media if same_file(path) not in gone)))
        if count:
            self._notice(f"{count} clip{'s' if count > 1 else ''} went too. Undo brings everything back")

    def open_file(self, path: str):
        """A project, or anything that can go on the timeline."""
        self.add_files([path])

    def start(self, path: str = ""):
        """Once the window is there."""
        if not self.files.offer_recovery() and path:
            self.open_file(path)

    def _show_error(self, message: str, path: str):
        QMessageBox.warning(self, NAME, f"{message}\n\n{path}\n\nLog file:\n{log_file()}")

    def dragEnterEvent(self, event):
        if dropped_files(event):
            event.acceptProposedAction()

    def dropEvent(self, event):
        paths = dropped_files(event)
        if paths:
            event.acceptProposedAction()
            # Let the drop finish first, so an error box can't freeze Explorer.
            QTimer.singleShot(0, lambda: self.add_files(paths))

    # --- layers ---

    def _on_tool(self, command: str):
        {"split": self.split, "trim_start": lambda: self.trim("start"), "trim_end": lambda: self.trim("end"),
         "add_text": lambda: self.add_text(), "add_adjust": lambda: self.add_adjustment(), "duplicate": self.document.duplicate_selected, "precompose": self.comps.precompose,
         "delete": self.document.delete_selected, "snap": self._refresh_snap}[command]()

    def _refresh_snap(self):
        self.timeline.snapping = self.tools.buttons["snap"].isChecked()
        self.settings.set("snapping", self.timeline.snapping)

    def split(self):
        if self.document.split(self.player.position):
            self.timeline.setFocus()
        else:
            self._notice("Put the playhead inside a clip to split it"
                         if not self.document.selection else "The playhead is not inside the selected clip")

    def trim(self, edge: str):
        """The frame you see is the first or the last one that stays."""
        project, seconds = self.document.project, self.player.position
        layers = self.document.selected
        if not layers:  # without a selection: the only clip here, if it is one
            layers = [layer for layer in project.layers if layer.active(seconds)]
            if len(layers) != 1:
                self._notice("Select the clip to trim first")
                return
            self.document.select([layers[0].id])
        if not self.document.trim(edge, seconds if edge == "start" else seconds + project.frame):
            self._notice("The playhead is after the end of the clip" if edge == "start" else
                         "The playhead is before the start of the clip")

    def untrim(self):
        frame = self.document.project.frame
        self.document.change_layers("Bring back what was trimmed", lambda layer: layer if layer.endless else
                                    layer.trim_end(layer.time_of(layer.media_length), frame).trim_start(0.0, frame))

    def toggle_remap(self):
        """Time remap: keyframes say which moment of the footage is seen when."""
        layers = [layer for layer in self.document.selected if not layer.endless]
        if not layers:
            self.speed_controls.refresh()
            self._notice("Select a video, a sound or a comp first. Time Remap needs something that plays")
            return
        on, frame = not layers[-1].remap, self.document.project.frame
        self.document.change_layers("Time Remap", lambda layer: layer.remapped(frame) if on else layer.with_remap(()), layers=layers)
        if on:
            self.timeline.keys.show(layer.id for layer in layers)
            if self.document.layer.remap:
                self.graph_state.show(REMAP)
            self.workspace.reveal("graph")
        self._notice("Time Remap is on. Add keyframes to its curve: flat stands still, downward plays backward" if on else
                     "Time Remap is off. The footage plays normally again")

    def show_keys(self):
        """Those of the selected clips, or of all without a selection."""
        if not self.timeline.keys.toggle(self.document.selected or list(self.document.project.layers)):
            self._notice("No keyframes here yet. Click a stopwatch to animate something" if self.document.project.layers else
                         "The timeline is empty")

    def _at_mouse(self) -> Place:
        """For shortcuts: where the mouse is on the timeline."""
        return Place(*(self.timeline.under_mouse() or ()))

    def _row(self, place: Place) -> int:
        """Above the selected layer, if the mouse doesn't decide it."""
        layers = self.document.project.layers
        if place.row is not None:
            return min(place.row, len(layers))
        chosen = self.document.layer
        return next((i for i, layer in enumerate(layers) if chosen and layer.id == chosen.id), 0)

    def _add_from_panel(self, key: str):
        self.add_thing(key)

    def _fill_add_menu(self):
        self._add_menu.clear()
        self.catalog.fill(self._add_menu, self.add_thing, {})

    def _toggle_space(self, layer):
        chosen = layer.id in self.document.selection
        self.inspector.space.set_deep(not layer.deep, self.document.selected if chosen else [layer])

    def add_thing(self, key: str, place: Place | None = None):
        """Something from the Add menu or the Add tab. `place`: where the mouse wants it."""
        spot = place or Place()
        kind, _, rest = key.partition(":")
        if kind == "file":
            self.add_files([rest], spot.seconds, spot.row)
        elif kind == "comp":
            start = self.player.position if spot.seconds is None else spot.seconds
            if any(str(comp.id) == rest for comp in self.document.comps_to_add()):
                self.timeline.reveal(self.document.add_comp(int(rest), start, self._row(spot)).id)
        elif kind in ("import", "import_model"):
            self.choose_import(kind == "import_model", place)
        elif kind == "precompose":
            self.comps.precompose()
        elif kind == "text":
            self.add_text(spot)
        elif kind == "adjust":
            self.add_adjustment(spot)
        elif thing_of(kind):
            project, thing = self.document.project, thing_of(kind)
            layer = self.document.add(make_thing(project, kind, self._start(spot)), f"Add {thing.name.lower()}", self._row(spot))
            self.timeline.reveal(layer.id)
            self.workspace.reveal("inspector")
            self._notice(
                "Added. Tick the cube next to a layer's name to put it into 3D, so that " + (
                    "the light shines on it" if kind == "light" else "the camera can move around it")
                if kind in ("light", "camera") and not has_space(project) else
                "Drag in the preview to fly around, with Shift to slide. The mouse wheel gets closer" if kind == "camera" else
                f"Added {thing.name}. Its settings are in the Inspector")

    def _start(self, place: Place) -> float:
        """The moment for something new. Right at the end it would be out of sight."""
        if place.seconds is not None:
            return place.seconds
        position, project = self.player.position, self.document.project
        if position >= project.last_frame - TINY and project.layers:
            position = max(0.0, project.snap(position - 1.0))
        return position

    def add_text(self, place: Place = Place()):
        position = self._start(place)
        project = self.document.project
        layer = self.document.add(text_layer(project, position), "Add text", self._row(place))
        self.timeline.reveal(layer.id)
        self._edit_text()

    def add_adjustment(self, place: Place = Place()):
        layer = self.document.add(adjustment_layer(self.document.project), "Add adjustment layer", self._row(place))
        self.timeline.reveal(layer.id)
        self.workspace.reveal("effects")
        self._notice("Its effects change everything below it. Add one in the Effects tab")

    def toggle_roto(self):
        self.workspace.reveal("roto")
        self.roto.set_active(not self.roto.active)
        self.video.take_focus()

    def add_target(self):
        if any(layer.kind == "video" for layer in self.document.project.layers):
            self.workspace.reveal("tracking")
            self.tracking.set_placing(not self.tracking.placing)
            self.video.take_focus()
        else:
            self._notice("Put a video on the timeline first")

    def track(self):
        self.workspace.reveal("tracking")
        self.tracking_controls.track()

    def _edit_layer(self):
        if self.comps.chosen:
            self.comps.open()
        else:
            self._edit_text()

    def _edit_text(self):
        layer = self.document.layer
        if layer and layer.text:
            self.workspace.reveal("inspector")
            self.inspector.start_typing()

    def _reorder(self, way: int):
        layer = self.document.layer
        if layer:
            index = next(i for i, other in enumerate(self.document.project.layers) if other.id == layer.id)
            self.document.reorder(layer.id, index + way)
            self.timeline.reveal(layer.id)

    def _fill_clip_menu(self, menu, place):
        spot = Place(*self.timeline.place_at(place)) if place is not None else None
        keys, add = keys_from(self.settings.get("keys")), lambda key: self.add_thing(key, spot)
        if self.document.selection:
            self.catalog.fill(menu.addMenu("Add"), add, keys)
            menu.addSeparator()
            for action in self._layer_actions:
                menu.addAction(action)
            menu.addSeparator()
            for action in self._comp_actions[:1] + (self._comp_actions[1:] if self.comps.chosen else []):
                menu.addAction(action)
            menu.addSeparator()
            for action in self._link_actions:
                menu.addAction(action)
            menu.addSeparator()
            menu.addAction(self._blur_action)
            menu.addAction(self._flow_action)
            menu.addAction(self._remap_action)
            menu.addAction(self._keys_action)
            menu.addSeparator()
            for action in self._copy_actions:
                menu.addAction(action)
            menu.addAction(self._effects_menu.menuAction())  # addMenu would delete it along with this menu
        else:
            self.catalog.fill(menu, add, keys)
            if self.document.project.open:
                menu.addSeparator()
                menu.addAction(self._comp_actions[2])

    def _delete(self):
        """What was clicked last: a file in the list, a keyframe or layers."""
        # focusWidget() still knows it when another window has just come to the front.
        last = self.focusWidget()
        in_video = self.video.owns(last)
        if last is self.project.list:
            self.project.remove_selected()
        elif in_video and self.effect_controls.masks.delete():
            pass
        elif in_video and self.tracking.selected:
            self.tracking.delete()
        elif self.graph_state.selected and (self.timeline.keys.picked if last is self.timeline else
                                            not (in_video or self.speed_lane.visibleRegion().isEmpty())):
            self.graph_state.delete()
        else:
            self.document.delete_selected()

    def _add_keyframe(self):
        if not self.graph_state.active:
            self._notice("Click a stopwatch first, to animate something" if self.document.layer else
                         "Select a layer on the timeline first")
        elif not self.speed_lane.add_at(self.player.position):
            self._notice("Put the playhead inside the selected layer to add a keyframe")
        else:
            self.workspace.reveal("graph")
            self.speed_lane.setFocus()

    # --- playback ---

    def toggle_play(self):
        if self.document.project.layers:
            self.player.toggle()

    def _refresh_playback(self):
        self.controls.set_playback_state(bool(self.document.project.layers), self.player.paused)
        self._refresh_export_buttons()
        self._hold_frames()

    def _on_position(self, seconds: float):
        before = self.playhead.value
        self._show_position(seconds)
        if self.settings.get("follow_playhead") and not self._dragging():
            self.view.follow(before, self.playhead.value)
        self.flow.preview.focus = seconds
        if self.player.paused:
            self.roto.ahead.rest()
            self.frames.set_focus(seconds)
            self._take_turns()

    def _show_position(self, seconds: float):
        self.controls.set_position(seconds)
        self.playhead.set_value(seconds)
        self.seek.set_value(seconds)
        self.timeline.set_position(seconds)
        self.speed_lane.set_position(seconds)

    def _dragging(self) -> bool:
        return (self.playhead.dragging or self.seek.dragging or self.timeline.dragging
                or self.speed_lane.dragging or self.video.dragging)

    def _step(self, direction: int):
        self.player.step(direction)

    def _jump(self, seconds: float):
        self.player.seek(self.player.position + seconds)

    def _go_to_end(self, way: int):
        self.player.show_frame(0.0 if way < 0 else self.document.project.last_frame)

    def _zoom(self, way: int):
        """Around the playhead if it is in sight, otherwise the middle."""
        view, place = self.view, self.playhead.value
        if not view.start <= place <= view.end:
            place = (view.start + view.end) / 2
        view.zoom(ZOOM_SPEEDS["fast"] ** way, place)

    # --- optical flow, settings and cache ---

    def _refresh_flow(self):
        self.cache_bar.set_ranges([*self.flow.ready_parts(), *self.roto.ahead.ranges()])
        self._take_turns()
        self.flow_label.setText(self.flow.text())

    def _refresh_frames(self):
        self.cache_bar.set_finished(self.frames.ranges())
        self._take_turns()

    def _take_turns(self):
        """One cache works at a time, or they would slow down each other and the whole app:
        the edges of cut-outs, then finished frames, then Optical Flow."""
        edges = self.roto.ahead.busy
        self.frames.hold("edges", edges)
        self.flow.preview.set_waiting(edges or self.frames.working)

    def _hold_frames(self):
        """The frame cache waits while something else needs the PC."""
        self.frames.hold("play", not self.player.paused)
        self.frames.hold("roto", self.roto.active or self.roto.job is not None or bool(self.roto.shown.live))
        self.frames.hold("track", self.tracking.job is not None)
        if self.player.paused:
            self.frames.set_focus(self.player.position)
        self._take_turns()

    def _edges_again(self):
        self.roto.ahead.update(self.document.project, self.player.position, True)

    def choose_settings(self):
        dialog = SettingsDialog(self.settings, self.flow.gpus, self.cache, self)
        if dialog.exec():
            self._apply_options()
            self._apply_cache_settings()
            self.player.mute_below = self.settings.get("mute_below")
            self._prepare_sounds()
            self.flow.retry()
            self.frames.set_limit(limit_for(self.settings.get("preview_gb")))
            self._apply_shutter()
        dialog.deleteLater()

    def _apply_shutter(self):
        self.player.shutter = Shutter.of(self.settings)
        self.frames.set_shutter(self.player.shutter)
        self.player.repaint.emit()

    def _apply_cache_settings(self):
        limit, preview = self.settings.get("cache_gb") * GB, self.flow.preview
        if limit != self.cache.max_bytes:
            preview.forget(self.cache.set_limit(limit, preview.files_in_use()))
            preview.retry()
        old = self.cache.folder
        new = DiskCache(self.settings.get("cache_folder")).folder
        if new == old or self.flow.purging:
            return
        self._cache_missing = False
        preview.configure(None)
        self.cache.set_folder(new)
        size = DiskCache(old).usage()
        if size and QMessageBox.question(
                self, "Cache", f"The cache now uses the new folder.\n\nDelete the old cache? This frees "
                f"{format_size(size)}. Your videos and exports are not touched.") == QMessageBox.Yes:
            self._start_purge(DiskCache(old), "")

    def purge(self, video: str):
        """Deletes cached files. An empty name means all videos."""
        if not self.flow.purging:
            self._start_purge(self.cache, video)

    def _start_purge(self, cache: DiskCache, video: str):
        self.player.pause()
        self.flow.purging = self.purge_menu.busy = True
        self.flow.update()
        self.player.drop_sources()  # lets go of the files
        self.frames.hold("purge", True)
        self.frames.clear()
        self.frames.let_go()
        self.sounds.forget_files()
        self._notice("Purging the cache...")
        self.purger.start(cache, video)

    def _on_purged(self, freed: int, in_use: int):
        self.flow.purging = self.purge_menu.busy = False
        self._notice(f"Cache purged, {format_size(freed)} freed"
                     + (f". {format_size(in_use)} is in use and stays for now" if in_use else ""))
        self.flow.update()
        self._edges_again()
        self._prepare_sounds()
        self.player.set_project(self.document.project)
        self.frames.hold("purge", False)

    # --- export ---

    def _refresh_export_buttons(self):
        possible = bool(self.document.project.opened(0).layers) and self.exports.job is None
        self.export_action.setEnabled(possible)
        self.controls.export_button.setEnabled(possible)

    def choose_export(self):
        project = self.document.project.opened(0)  # always all of it, also while a comp is open
        if not project.layers or self.exports.job:
            return
        self.player.pause()
        used = [*in_use(project), *(layer for layer in nested(project, True) if not project.layer(layer.id) and layer.path)]
        gone = [layer.path for layer in used if layer.path and not os.path.isfile(layer.path)]
        if gone:
            self._show_error("This project can't be exported, because a file it uses is missing.", gone[0])
            return
        first = next((layer for layer in reversed(nested(project)) if layer.path), None)
        name = self.files.name if self.files.path or not first else os.path.splitext(first.name)[0]
        folder = os.path.dirname(self.files.path or (first.path if first else ""))
        dialog = ExportDialog(project, self.sounds, self.exports.encoders, self.settings, self.flow.options(), name,
                              folder, self, self.masks)
        if dialog.exec() and dialog.request:
            self.start_export(dialog.request)
        dialog.deleteLater()

    def start_export(self, request):
        self.exports.start(request)

    def _on_export_running(self, running: bool):
        self.flow.preview.set_suspended(running)  # the export gets the graphics card
        self.frames.hold("export", running)
        if not running:
            self._prepare_sounds()
        self._refresh_flow()
        self._refresh_export_buttons()

    def _notice(self, text: str):
        self.statusBar().showMessage(text, 6000)

    # --- fullscreen ---

    def _on_preview_double_click(self):
        layer = self.document.layer
        if not self.isFullScreen() and layer and (layer.text or layer.kind == "comp") and self.video.over(layer):
            self._edit_layer()
        else:
            self.toggle_fullscreen()

    def toggle_fullscreen(self):
        if self.isFullScreen():
            self.exit_fullscreen()
        else:
            self._was_maximized = self.isMaximized()
            self._escape.setEnabled(True)
            self.menuBar().hide()
            self.statusBar().hide()
            self.workspace.enter_fullscreen()
            self.panel.hide()
            self.seek.show()
            self.video.set_handles(False)
            self.showFullScreen()
            self._hide_timer.start()

    def exit_fullscreen(self):
        if not self.isFullScreen():
            return
        self._hide_timer.stop()
        self._escape.setEnabled(False)
        self.video.set_handles(True)
        self.video.hide_cursor(False)
        self.menuBar().show()
        self.statusBar().show()
        self.panel.show()
        self.seek.hide()
        self.showMaximized() if self._was_maximized else self.showNormal()
        self.workspace.leave_fullscreen()

    def _on_mouse_moved(self):
        if not self.isFullScreen():
            return
        self.video.hide_cursor(False)
        # Controls appear only near the bottom edge, so the picture
        # doesn't resize every time the mouse moves.
        from_bottom = self.geometry().bottom() - QCursor.pos().y()
        if from_bottom < self.panel.sizeHint().height() + 20:
            self.panel.show()
        self._hide_timer.start()

    def _hide_fullscreen_controls(self):
        if not self.isFullScreen():
            return
        if self.panel.isVisible() and (self.panel.underMouse() or self._dragging()
                                       or isinstance(QApplication.focusWidget(), (TimeBox, NumberBox))):
            self._hide_timer.start()
            return
        self.panel.hide()
        self.video.hide_cursor(True)

    def showEvent(self, event):
        super().showEvent(event)
        if not self._arranged:
            self._arranged = True
            QTimer.singleShot(0, self._arrange)  # panel sizes need the final window size

    def _arrange(self):
        self.timeline.setFocus()
        self._size_panels()
        # A maximized window gets its real size a little later, which would shift all proportions.
        size = self.size()
        QTimer.singleShot(100, self, lambda: None if self.size() == size or self.isFullScreen() else self._size_panels())

    def _size_panels(self):
        if not self.workspace.restore(self.settings.get("workspace")):
            self.workspace.arrange()

    # --- closing ---

    def closeEvent(self, event):
        if not self.files.may_leave() or not self.exports.may_close():
            event.ignore()
            return
        self.files.forget_copy()
        self.exit_fullscreen()
        self.settings.set("volume", self.controls.volume_slider.value())
        self.settings.set("muted", self.controls.mute_button.isChecked())
        self.settings.set("window_geometry", self.saveGeometry().toBase64().data().decode("ascii"))
        self.settings.set("workspace", self.workspace.save())
        self.settings.save()
        self._sound_timer.stop()
        self.project.reader.close()
        self.tracking.close()
        self.frames.close()
        self.roto.close()
        self.flow.close()
        self.player.close()
        self.sounds.close()
        super().closeEvent(event)
