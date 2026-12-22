"""New, Open and Save, with a safety copy for when something goes wrong."""
import json
import logging
import os

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QFileDialog, QMessageBox, QWidget

from app.common.paths import data_dir
from app.player.media import MEDIA
from app.project.document import Document
from app.project.files import EXTENSION, ProjectError, load_project, masks_folder, missing_files, replace_file, save_project
from app.project.model import Project
from app.roto.store import MaskStore, folder_of, names_in
from app.settings.store import Settings

log = logging.getLogger("project")

AUTOSAVE_MS = 30_000
FILTER = f"Projects (*{EXTENSION})"


class ProjectFiles(QObject):
    """The safety copy is written while there are unsaved changes and removed
    when they are saved or given up. If it is there at the start, the app did
    not close properly."""
    changed = Signal()  # another file name, or saved or not
    notice = Signal(str)

    def __init__(self, document: Document, settings: Settings, window: QWidget, masks: MaskStore):
        super().__init__(window)
        self._document = document
        self._settings = settings
        self._window = window
        self.path = ""
        self._masks = masks
        self._copied: Project | None = None
        self._timer = QTimer(self, interval=AUTOSAVE_MS)
        self._timer.timeout.connect(self.write_copy)
        self._timer.start()
        document.history_changed.connect(self.changed)

    @property
    def name(self) -> str:
        return os.path.splitext(os.path.basename(self.path))[0] if self.path else "Untitled"

    # --- the safety copy ---

    @staticmethod
    def _copy_file() -> str:
        return str(data_dir() / f"autosave{EXTENSION}")

    @staticmethod
    def _note_file() -> str:
        return str(data_dir() / "autosave.json")

    def write_copy(self) -> None:
        project = self._document.project
        if not self._document.dirty or project is self._copied:
            return
        try:
            os.makedirs(data_dir(), exist_ok=True)
            save_project(project, self._copy_file())
            with open(self._note_file(), "w", encoding="utf-8") as stream:
                json.dump({"path": self.path}, stream)
            self._copied = project
        except OSError:
            log.exception("Could not write the safety copy")

    def forget_copy(self) -> None:
        self._copied = None
        for file in (self._copy_file(), self._note_file()):
            try:
                os.remove(file)
            except OSError:
                pass

    @property
    def has_copy(self) -> bool:
        return os.path.isfile(self._copy_file())

    def offer_recovery(self) -> bool:
        if not self.has_copy:
            return False
        path = ""
        try:
            with open(self._note_file(), encoding="utf-8") as stream:
                path = str(json.load(stream).get("path", ""))
        except (OSError, ValueError, AttributeError):
            pass
        name = f'"{os.path.basename(path)}"' if path else "a project that was never saved"
        answer = QMessageBox.question(
            self._window, "Recover", f"The app did not close properly last time. There are unsaved changes to {name}.\n\n"
            "Bring them back?")
        if answer != QMessageBox.Yes:
            self.forget_copy()
            return False
        try:
            project = load_project(self._copy_file())
        except ProjectError as error:
            self.forget_copy()
            QMessageBox.warning(self._window, "Recover", f"The safety copy could not be read. {error}")
            return False
        self.path = path if os.path.isfile(path) else ""
        self._use_masks(project)
        self._document.reset(project, saved=False)
        self.locate_missing()
        self.changed.emit()
        self.notice.emit("Your changes are back. Save the project to keep them")
        return True

    # --- menu ---

    def may_leave(self) -> bool:
        """Asks about unsaved changes. False: stay with the current project."""
        if not self._document.dirty:
            return True
        question = QMessageBox(QMessageBox.Question, "Unsaved changes", f'Save the changes to "{self.name}"?',
                               QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel, self._window)
        question.setDefaultButton(QMessageBox.Save)
        answer = question.exec()
        question.deleteLater()
        if answer == QMessageBox.Save:
            return self.save()
        if answer == QMessageBox.Discard:
            self.forget_copy()
            return True
        return False

    def new(self) -> bool:
        if not self.may_leave():
            return False
        self.path = ""
        self._masks.use_project("")
        self._document.reset(Project())
        self.forget_copy()
        self.changed.emit()
        return True

    def choose(self) -> bool:
        path, _ = QFileDialog.getOpenFileName(self._window, "Open project", self._folder(), f"{FILTER};;All files (*.*)")
        return bool(path) and self.open(path)

    def open(self, path: str) -> bool:
        path = os.path.abspath(path)
        if not self.may_leave():
            return False
        try:
            project = load_project(path)
        except ProjectError as error:
            log.warning("Could not open %s: %s", path, error)
            QMessageBox.warning(self._window, "Open project", f"{error}\n\n{path}")
            return False
        self.path = path
        self._use_masks(project)
        self._document.reset(project)
        self.forget_copy()
        self._remember()
        self.locate_missing()
        self.changed.emit()
        return True

    def save(self) -> bool:
        return self._write(self.path) if self.path else self.save_as()

    def save_as(self) -> bool:
        folder = os.path.join(self._folder(), f"{self.name}{EXTENSION}")
        path, _ = QFileDialog.getSaveFileName(self._window, "Save project", folder, FILTER)
        if not path:
            return False
        return self._write(path if path.lower().endswith(EXTENSION) else path + EXTENSION)

    def _write(self, path: str) -> bool:
        path = os.path.abspath(path)
        try:
            self._masks.copy_to(path, names_in(self._document.project))
            save_project(self._document.project, path)
        except OSError as error:
            log.exception("Could not save %s", path)
            QMessageBox.warning(self._window, "Save project",
                                f"The project could not be saved here. {error.strerror or ''}\n\n{path}\n\n"
                                "Try another folder with File > Save As.")
            return False
        self.path = path
        self._masks.use_project(path)
        self._document.mark_saved()
        self.forget_copy()
        self._remember()
        self.changed.emit()
        self.notice.emit(f"Saved {os.path.basename(path)}")
        return True

    def _use_masks(self, project: Project) -> None:
        self._masks.use_project(self.path, masks_folder(self.path) if self.path else "")
        missing = self._masks.missing(names_in(project))
        if missing:
            log.warning("%s masks are missing", missing)
            QMessageBox.warning(
                self._window, "Roto Brush", f"{missing} masks of the Roto Brush are missing. Those frames are shown without "
                f'a cut-out.\n\nThey belong in the folder "{folder_of(self.path or "project").name}" beside the project file. '
                "If the project was moved, move that folder too.")

    def _folder(self) -> str:
        return os.path.dirname(self.path or self._settings.get("last_project")) or self._settings.get("last_folder")

    def _remember(self) -> None:
        recent = [path for path in self._settings.get("recent") if isinstance(path, str)
                  and os.path.normcase(path) != os.path.normcase(self.path)]
        self._settings.set("recent", [self.path, *recent][:8])
        self._settings.set("last_project", self.path)
        self._settings.save()

    # --- files that were moved or deleted ---

    def locate_missing(self) -> None:
        """Asks where a file went. The others are then also looked for in the
        folder it is in now."""
        asked: set[str] = set()
        while missing := [path for path in missing_files(self._document.project) if path not in asked]:
            path = missing[0]
            others = f"\n\n{len(missing) - 1} more files are missing too." if len(missing) > 1 else ""
            box = QMessageBox(QMessageBox.Warning, "Missing file",
                              f'This project uses "{os.path.basename(path)}", which is no longer here:\n\n{path}{others}',
                              QMessageBox.NoButton, self._window)
            locate = box.addButton("Find It...", QMessageBox.AcceptRole)
            skip = box.addButton("Skip", QMessageBox.RejectRole)
            skip_all = box.addButton("Skip All", QMessageBox.RejectRole) if len(missing) > 1 else skip
            box.setEscapeButton(skip)
            box.exec()
            clicked = box.clickedButton()
            box.deleteLater()
            if clicked is not locate:
                asked.update(missing if clicked is skip_all else [path])
                continue
            kinds = " ".join(f"*{extension}" for extension in MEDIA)
            found, _ = QFileDialog.getOpenFileName(self._window, f"Find {os.path.basename(path)}", self._folder(),
                                                   f"Media ({kinds});;All files (*.*)")
            if not found:
                asked.add(path)
                continue
            found = os.path.abspath(found)
            project = replace_file(self._document.project, path, found)
            for other in missing[1:]:
                beside = os.path.join(os.path.dirname(found), os.path.basename(other))
                if os.path.isfile(beside):
                    project = replace_file(project, other, beside)
            self._document.edit("Find missing files", project)
