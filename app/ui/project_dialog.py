"""Project > Settings: the size and frame rate of the picture."""
from PySide6.QtWidgets import QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel, QSpinBox

from app.interpolation.plan import even
from app.project.model import Project
from app.ui.rate_box import MAX_RATE, MIN_RATE, RATES, rate_text

SIZES = (("1080p, wide (1920 x 1080)", 1920, 1080), ("1440p, wide (2560 x 1440)", 2560, 1440),
         ("4K, wide (3840 x 2160)", 3840, 2160), ("720p, wide (1280 x 720)", 1280, 720),
         ("Upright, for phones (1080 x 1920)", 1080, 1920), ("Square (1080 x 1080)", 1080, 1080),
         ("Portrait post (1080 x 1350)", 1080, 1350))


class ProjectDialog(QDialog):
    def __init__(self, project: Project, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Project Settings")
        self._project = project
        self.size_box = QComboBox()
        for name, width, height in SIZES:
            self.size_box.addItem(name, (width, height))
        self.size_box.addItem("Custom", None)
        self.width_box, self.height_box = QSpinBox(), QSpinBox()
        for box, value in ((self.width_box, project.width), (self.height_box, project.height)):
            box.setRange(16, 8192)
            box.setSingleStep(2)
            box.setValue(value)
            box.setSuffix(" px")
            box.valueChanged.connect(self._match)
        self.rate_box = QComboBox()
        for rate in sorted({*map(float, RATES), 23.976, 29.97, 59.94, project.rate}):
            if MIN_RATE <= rate <= MAX_RATE:
                self.rate_box.addItem(rate_text(rate), rate)
        self.rate_box.setCurrentIndex(self.rate_box.findData(project.rate))
        self.size_box.activated.connect(self._choose)
        sizes = QHBoxLayout()
        sizes.addWidget(self.width_box)
        sizes.addWidget(QLabel("x"))
        sizes.addWidget(self.height_box)
        sizes.addStretch()
        form = QFormLayout(self)
        form.addRow("Picture", self.size_box)
        form.addRow("", sizes)
        form.addRow("Frame rate", self.rate_box)
        note = QLabel("Layers keep their size and their distance from the middle. Fit and Fill in the Inspector adapt "
                      "them to a new size.", wordWrap=True, objectName="dim")
        form.addRow(note)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)
        self._match()

    def _choose(self, index: int):
        size = self.size_box.itemData(index)
        if size:
            self.width_box.setValue(size[0])
            self.height_box.setValue(size[1])

    def _match(self):
        size = self.width_box.value(), self.height_box.value()
        self.size_box.setCurrentIndex(next((i for i, (_, *known) in enumerate(SIZES) if tuple(known) == size), len(SIZES)))

    def result_project(self) -> Project:
        return self._project.with_size(even(self.width_box.value()), even(self.height_box.value())).change(
            rate=self.rate_box.currentData())
