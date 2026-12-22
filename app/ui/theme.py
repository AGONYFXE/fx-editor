"""The app's colors. Everything that is drawn asks here, so a change in
Settings shows up everywhere at once."""
from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

# key, name in Settings
AREAS = (
    ("window", "Gaps between panels"),
    ("panel", "Panels"),
    ("header", "Panel titles"),
    ("field", "Lists and number boxes"),
    ("button", "Buttons"),
    ("text", "Text"),
    ("accent", "Highlights and playhead"),
    ("timeline", "Timeline and graph background"),
    ("trim", "Video clips"),
    ("graph", "Graph line"),
    ("keyframe", "Selected keyframe"),
    ("cached", "Ready preview line"),
    ("audio", "Sound clips"),
    ("image", "Picture clips"),
    ("words", "Text clips"),
    ("adjust", "Adjustment layers"),
    ("comp", "Comps"),
    ("solid", "Solids"),
    ("model", "3D models"),
    ("camera", "Cameras"),
    ("light", "Lights"),
)


def _preset(*colors: str) -> dict[str, str]:
    return dict(zip((key for key, _ in AREAS), colors, strict=True))


PRESETS = {
    "Red Velvet": _preset("#090202", "#170505", "#2a0709", "#0e0303", "#420c10", "#e6d8d5", "#e02433", "#110404",
                          "#8f3531", "#ff6b64", "#ffb547", "#3cc85a", "#66795a", "#b8643f", "#b98a35", "#83746f", "#6e4530",
                          "#a33a52", "#5c7886", "#7d6396", "#b39a34"),
    "After Dark": _preset("#161616", "#232323", "#1d1d1d", "#191919", "#353535", "#c8c8c8", "#2d8ceb", "#1a1a1a",
                          "#4a7fc1", "#5ac8fa", "#ffb020", "#3cc85a", "#3f9e73", "#a565b8", "#c98a2e", "#7a86a0", "#b5795a",
                          "#b8566a", "#4f9aa8", "#8f76c8", "#bba53a"),
    "Studio Gray": _preset("#2b2b2b", "#3c3c3c", "#333333", "#2e2e2e", "#505050", "#dddddd", "#3fa7a0", "#303030",
                           "#5b8fb9", "#f0c04a", "#ff7a50", "#58c878", "#5aa87c", "#b07ab8", "#cc9a48", "#94a0b8", "#b98668",
                           "#b8606c", "#5fa0aa", "#9a84c0", "#bfae50"),
    "Midnight": _preset("#0b0f1a", "#141a2a", "#10162a", "#0e1320", "#232c44", "#c9d3ea", "#6c8cff", "#0f1422",
                        "#5a78e0", "#4fd8d0", "#ffd166", "#4ade80", "#2f9e8f", "#b58bff", "#d08a4a", "#7f8fb5", "#d0705a",
                         "#d05a7a", "#3f9ab0", "#9a70e0", "#c8b040"),
    "Light": _preset("#b9b9b9", "#e4e4e4", "#d3d3d3", "#f6f6f6", "#f0f0f0", "#202020", "#1473e6", "#f2f2f2",
                     "#4a90d9", "#0a7cc4", "#e0560a", "#2ca84a", "#3fa872", "#b06cc4", "#e0992a", "#8592ad", "#b87a58",
                      "#c85a70", "#4a98a8", "#8a70c0", "#b8a030"),
}
STANDARD = "Red Velvet"


def mix(first: QColor, second: QColor, part: float) -> QColor:
    """part 0 gives the first color, 1 the second."""
    return QColor(*(round(a + (b - a) * part) for a, b in zip(first.getRgb()[:3], second.getRgb()[:3])))


class Theme(QObject):
    changed = Signal()

    def __init__(self):
        super().__init__()
        self._colors = {}
        self.set(STANDARD, {})

    def __getitem__(self, key: str) -> QColor:
        return QColor(self._colors[key])

    @property
    def dim(self) -> QColor:
        """For less important text."""
        return mix(self["text"], self["panel"], 0.42)

    @property
    def line(self) -> QColor:
        return mix(self["panel"], self["text"], 0.16)

    def set(self, preset: str, own: dict[str, str]) -> None:
        colors = dict(PRESETS.get(preset, PRESETS[STANDARD]))
        for key, value in own.items():
            if key in colors and isinstance(value, str) and QColor(value).isValid():
                colors[key] = value
        if colors != self._colors:
            self._colors = colors
            self.changed.emit()

    def apply(self) -> None:
        """Colors the whole app."""
        app = QApplication.instance()
        app.setStyle("Fusion")
        dark = self["panel"].lightness() < 128
        app.styleHints().setColorScheme(Qt.ColorScheme.Dark if dark else Qt.ColorScheme.Light)
        palette = QPalette(self["button"], self["panel"])
        text, dim = self["text"], mix(self["text"], self["panel"], 0.62)
        for role, color in (
                (QPalette.Window, self["panel"]), (QPalette.Base, self["field"]),
                (QPalette.AlternateBase, mix(self["field"], self["panel"], 0.5)), (QPalette.Button, self["button"]),
                (QPalette.WindowText, text), (QPalette.Text, text), (QPalette.ButtonText, text),
                (QPalette.ToolTipBase, self["header"]), (QPalette.ToolTipText, text),
                (QPalette.PlaceholderText, dim), (QPalette.Highlight, self["accent"]),
                (QPalette.HighlightedText, QColor("white")), (QPalette.Link, self["accent"]),
                (QPalette.Accent, self["accent"])):
            palette.setColor(role, color)
        for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
            palette.setColor(QPalette.Disabled, role, dim)
        app.setPalette(palette)
        app.setStyleSheet(self._style_sheet(dim))

    def _style_sheet(self, dim: QColor) -> str:
        c = {key: self[key].name() for key, _ in AREAS}
        c.update(line=self.line.name(), dim=self.dim.name(), off=dim.name(),
                 hover=mix(self["button"], self["text"], 0.14).name(),
                 tint=mix(self["button"], self["accent"], 0.45).name())
        return """
        QMainWindow, QMainWindow::separator { background: %(window)s; }
        QMainWindow::separator { width: 5px; height: 5px; }
        QMainWindow::separator:hover { background: %(accent)s; }
        QDockWidget { color: %(text)s; }
        #panelBody { background: %(panel)s; }
        #panelTitle { background: %(header)s; border-bottom: 1px solid %(window)s; }
        #panelTitle QLabel { color: %(text)s; font-weight: 600; }
        #heading { color: %(dim)s; font-weight: 600; border-bottom: 1px solid %(line)s; padding: 4px 0 3px 0; }
        #effectTitle { background: %(header)s; border: 1px solid %(line)s; border-radius: 3px; }
        #effectTitle[chosen="true"] { border-color: %(accent)s; background: %(tint)s; }
        #dim { color: %(dim)s; }
        #strong { font-weight: 600; }
        #timecode { color: %(accent)s; font-weight: 600; }
        QMenuBar, QStatusBar { background: %(header)s; color: %(text)s; }
        QStatusBar QLabel { color: %(dim)s; }
        QStatusBar::item { border: none; }
        QMenuBar::item { padding: 4px 9px; background: transparent; }
        QMenuBar::item:selected, QMenu::item:selected { background: %(accent)s; color: white; }
        QMenu { background: %(panel)s; border: 1px solid %(line)s; padding: 4px; }
        QMenu::item { padding: 5px 26px 5px 22px; }
        QMenu::item:disabled { color: %(off)s; background: transparent; }
        QMenu::separator { height: 1px; background: %(line)s; margin: 4px 6px; }
        QPushButton { background: %(button)s; border: 1px solid %(line)s; border-radius: 3px; padding: 4px 10px; }
        QPushButton:hover { background: %(hover)s; }
        QPushButton:pressed, QPushButton:checked { background: %(tint)s; border-color: %(accent)s; }
        QPushButton:disabled { color: %(off)s; background: %(panel)s; }
        QToolButton { background: transparent; border: 1px solid transparent; border-radius: 3px; padding: 3px; }
        QToolButton:hover { background: %(hover)s; }
        QToolButton:pressed, QToolButton:checked { background: %(tint)s; border-color: %(accent)s; }
        TimeBox { border: 1px solid %(line)s; border-radius: 3px; background: %(field)s; padding: 2px; }
        QPlainTextEdit { border: 1px solid %(line)s; border-radius: 3px; background: %(field)s; }
        TimeBox:focus, QPlainTextEdit:focus { border-color: %(accent)s; }
        QTabBar::tab { background: %(header)s; color: %(dim)s; padding: 5px 12px; border: none;
                       border-top: 2px solid transparent; }
        QTabBar::tab:selected { background: %(panel)s; color: %(text)s; border-top-color: %(accent)s; }
        QTabWidget::pane { border: none; }
        QHeaderView::section { background: %(header)s; color: %(dim)s; border: none; padding: 4px 6px;
                               border-right: 1px solid %(line)s; }
        QTreeView, QListView, QScrollArea { border: none; }
        #sections { background: %(field)s; padding: 4px; }
        #sections::item { padding: 0 8px; border-radius: 3px; }
        #sections::item:selected { background: %(accent)s; color: white; }
        QToolTip { background: %(header)s; color: %(text)s; border: 1px solid %(line)s; }
        """ % c


theme = Theme()
