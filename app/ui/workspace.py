"""The movable panels and how they are arranged."""
import ctypes

from PySide6.QtCore import QByteArray, QObject, Qt, QTimer
from PySide6.QtWidgets import QDockWidget, QHBoxLayout, QLabel, QMainWindow, QMenu, QSizeGrip, QWidget

from app.ui.icons import IconButton

STATE_VERSION = 4  # arrangements saved with another one are not used
BEFORE_ADD = 3  # except for this one, which only has no Add tab yet
FLOATING_EDGE = 5  # something to grab when resizing a popped out panel


def mouse_is_down() -> bool:
    """Asks Windows, because Qt can miss a release and then never reports one."""
    state = ctypes.windll.user32.GetAsyncKeyState
    return any(state(button) & 0x8000 for button in (1, 2))  # left, right


class TitleBar(QWidget):
    """Dragging it moves the panel: it lets Qt have all mouse events."""

    def __init__(self, dock: "Panel", name: str):
        super().__init__(dock, objectName="panelTitle")
        self.setAttribute(Qt.WA_StyledBackground)
        self._dock = dock
        self.popout_button = IconButton("popout", "Pop out into its own window")
        self.close_button = IconButton("close", "Close. Bring it back with the Window menu.")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(9, 1, 3, 1)
        layout.setSpacing(0)
        self.name = QLabel(name)
        layout.addWidget(self.name)
        layout.addStretch()
        layout.addWidget(self.popout_button)
        layout.addWidget(self.close_button)
        self.popout_button.clicked.connect(dock.toggle_floating)
        self.close_button.clicked.connect(dock.close)
        dock.topLevelChanged.connect(self._on_floating)

    def _on_floating(self, floating: bool):
        self.popout_button.set_icon("dock" if floating else "popout")
        self.popout_button.setToolTip("Put it back in the main window" if floating else "Pop out into its own window")


class Panel(QDockWidget):
    def __init__(self, window: QMainWindow, key: str, name: str, content: QWidget):
        super().__init__(name, window, objectName=key)
        content.setObjectName("panelBody")
        content.setAttribute(Qt.WA_StyledBackground)
        self.setWidget(content)
        self.title = TitleBar(self, name)
        self.setTitleBarWidget(self.title)
        self._grip = QSizeGrip(self)
        self._grip.hide()
        self.topLevelChanged.connect(self._on_floating)

    def toggle_floating(self):
        size = self.size()
        self.setFloating(not self.isFloating())
        if self.isFloating():
            self.resize(max(size.width(), 420), max(size.height(), 240))
            place = self.parentWidget().geometry().center() - self.rect().center()
            self.move(place)

    def _on_floating(self, floating: bool):
        edge = FLOATING_EDGE if floating else 0
        self.setContentsMargins(edge, 0, edge, edge)
        self._grip.setVisible(floating)
        self._grip.raise_()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        size = self._grip.sizeHint()
        self._grip.setGeometry(self.width() - size.width(), self.height() - size.height(), size.width(), size.height())


class Workspace(QObject):
    """Panels by key: project, effects, add | preview | inspector, tracking, roto,
    graph, and the timeline below them. Those of one place are tabs."""

    def __init__(self, window: QMainWindow, contents: dict[str, tuple[str, QWidget]]):
        super().__init__(window)
        self._window = window
        window.setDockNestingEnabled(True)
        window.setDockOptions(QMainWindow.AllowNestedDocks | QMainWindow.AllowTabbedDocks)
        window.setTabPosition(Qt.AllDockWidgetAreas, window.tabPosition(Qt.TopDockWidgetArea).North)
        self.panels = {key: Panel(window, key, name, content) for key, (name, content) in contents.items()}
        self._before_fullscreen: QByteArray | None = None
        self._settle_timer = QTimer(self, singleShot=True, interval=30)
        self._settle_timer.timeout.connect(self._settle)
        self._place()
        for panel in self.panels.values():
            panel.topLevelChanged.connect(self._settle_timer.start)
            panel.visibilityChanged.connect(self._settle_timer.start)
            panel.dockLocationChanged.connect(self._settle_timer.start)

    def _place(self, big_graph: bool = False):
        window, p = self._window, self.panels
        for panel in p.values():
            panel.setFloating(False)
            window.removeDockWidget(panel)
        window.addDockWidget(Qt.TopDockWidgetArea, p["project"])
        window.splitDockWidget(p["project"], p["preview"], Qt.Horizontal)
        window.splitDockWidget(p["preview"], p["inspector"], Qt.Horizontal)
        window.addDockWidget(Qt.BottomDockWidgetArea, p["timeline"])
        window.tabifyDockWidget(p["project"], p["effects"])
        window.tabifyDockWidget(p["effects"], p["add"])
        window.tabifyDockWidget(p["inspector"], p["tracking"])
        window.tabifyDockWidget(p["tracking"], p["roto"])
        if big_graph:
            window.splitDockWidget(p["timeline"], p["graph"], Qt.Vertical)
        else:
            window.tabifyDockWidget(p["roto"], p["graph"])
        for panel in p.values():
            panel.show()
        for key in ("project", "inspector"):  # the first tabs are in front
            p[key].raise_()

    def arrange(self, name: str = "standard"):
        """The window has to be visible for the sizes to stick."""
        big_graph = name == "graph"
        self._place(big_graph)
        window, p = self._window, self.panels
        width, height = window.width(), window.height()
        bottom = round(height * (0.6 if big_graph else 0.38))
        side = max(300, round(width * 0.24))
        project = max(310, round(width * 0.2))
        window.resizeDocks([p["project"], p["preview"], p["inspector"]], [project, width - project - side, side],
                           Qt.Horizontal)
        window.resizeDocks([p["project"], p["timeline"]], [height - bottom, bottom], Qt.Vertical)
        if big_graph:
            timeline = round(bottom * 0.4)
            window.resizeDocks([p["timeline"], p["graph"]], [timeline, bottom - timeline], Qt.Vertical)

    def reveal(self, key: str):
        """Brings a panel to the front, also when it was closed."""
        if not self._window.isFullScreen():
            self.panels[key].show()
            self.panels[key].raise_()

    def _settle(self):
        """Panels on top of each other have tabs, which already say the name."""
        if mouse_is_down():
            self._settle_timer.start()  # still being dragged
            return
        for panel in self.panels.values():
            panel.title.name.setVisible(
                not (self._window.tabifiedDockWidgets(panel) and not panel.isFloating()))

    def save(self) -> str:
        return self._window.saveState(STATE_VERSION).toBase64().data().decode("ascii")

    def restore(self, state: str) -> bool:
        data = QByteArray.fromBase64((state or "").encode("ascii", "ignore"))
        if data.isEmpty():
            return False
        if self._window.restoreState(data, STATE_VERSION):
            return True
        if not self._window.restoreState(data, BEFORE_ADD):
            return False
        effects, add = self.panels["effects"], self.panels["add"]
        front = next((one for one in (effects, *self._window.tabifiedDockWidgets(effects)) if one is not add and not one.visibleRegion().isEmpty()), None)
        add.setFloating(False)
        if effects.isFloating() or self._window.dockWidgetArea(effects) == Qt.NoDockWidgetArea:
            self._window.addDockWidget(Qt.TopDockWidgetArea, add)
        else:
            self._window.tabifyDockWidget(effects, add)
        add.show()
        if front:
            front.raise_()
        return True

    def fill_menu(self, menu: QMenu):
        for panel in self.panels.values():
            menu.addAction(panel.toggleViewAction())

    # --- fullscreen: only the preview, without its title ---

    def enter_fullscreen(self):
        self._before_fullscreen = self._window.saveState(STATE_VERSION)
        preview = self.panels["preview"]
        preview.setFloating(False)
        for panel in self.panels.values():
            panel.setVisible(panel is preview)
        preview.title.setFixedHeight(0)

    def leave_fullscreen(self):
        title = self.panels["preview"].title
        title.setMinimumHeight(0)
        title.setMaximumHeight(16777215)
        if self._before_fullscreen is not None:
            self._window.restoreState(self._before_fullscreen, STATE_VERSION)
            self._before_fullscreen = None
