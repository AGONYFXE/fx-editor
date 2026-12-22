"""Which effects of a clip become a preset, and its name."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QFormLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem

from app.effects.library import KINDS
from app.effects.model import Effect


class PresetDialog(QDialog):
    def __init__(self, effects: tuple[Effect, ...], taken, parent=None):
        """`taken` gives the preset that has a name already, or nothing."""
        super().__init__(parent)
        self.setWindowTitle("Save as Custom Preset")
        self.setMinimumWidth(380)
        self._effects, self._taken = effects, taken
        self.name_box = QLineEdit()
        self.name_box.setMaxLength(60)
        self.name_box.setPlaceholderText("For example My Beat Drop")
        self.list = QListWidget()
        for effect in effects:
            item = QListWidgetItem(KINDS[effect.kind].name + ("" if effect.on else " (off)"))
            item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable | Qt.ItemIsSelectable)
            item.setCheckState(Qt.Checked if effect.on else Qt.Unchecked)
            self.list.addItem(item)
        self.list.setFixedHeight(min(260, max(70, self.list.sizeHintForRow(0) * len(effects) + 8)))
        self.note = QLabel(objectName="dim", wordWrap=True)
        form = QFormLayout(self)
        form.addRow("Name", self.name_box)
        form.addRow("Effects", self.list)
        form.addRow(self.note)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        self.save_button = buttons.button(QDialogButtonBox.Save)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)
        self.name_box.textChanged.connect(self._refresh)
        self.list.itemChanged.connect(self._refresh)
        self._refresh()

    @property
    def name(self) -> str:
        return self.name_box.text().strip()

    @property
    def chosen(self) -> list[Effect]:
        return [effect for i, effect in enumerate(self._effects) if self.list.item(i).checkState() == Qt.Checked]

    def _refresh(self):
        old = self._taken(self.name) if self.name else ""
        self.save_button.setText("Replace" if old else "Save")
        self.save_button.setEnabled(bool(self.name and self.chosen))
        self.note.setText(f"There is already a preset called {old}. It will be replaced." if old else
                          "Settings and keyframes are saved. Keyframes will begin at the playhead when you use the preset.")
