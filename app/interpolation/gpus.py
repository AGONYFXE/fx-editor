"""Lists the graphics cards RIFE can use."""
import logging
import re
import subprocess
import threading

from PySide6.QtCore import QObject, Signal

from app.common.graphics import best, built_in
from app.common.paths import bin_dir

log = logging.getLogger("flow")



def parse_list(text: str) -> dict[int, str]:
    """From lines such as '[0 AMD Radeon RX 9070 XT]  queueC=1[8] ...'"""
    return {int(number): name for number, name in re.findall(r"^\[(\d+) (.+?)\]  queueC", text, re.M)}


class Gpus(QObject):
    ready = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.names: dict[int, str] = {}
        self.checked = False

    def start_check(self) -> None:
        threading.Thread(target=self._check, name="gpu-check", daemon=True).start()

    def _check(self) -> None:
        try:
            result = subprocess.run(
                [str(bin_dir() / "rife" / "rife-ncnn-vulkan.exe"), "-l"], stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30,
                creationflags=subprocess.CREATE_NO_WINDOW)
            self.names = parse_list(result.stdout.decode("utf-8", "replace"))
        except (OSError, subprocess.TimeoutExpired):
            log.exception("Could not list graphics cards")
        log.info("Graphics cards for optical flow: %s", self.names or "none")
        self.checked = True
        try:
            self.ready.emit()
        except RuntimeError:
            pass  # the app was closed meanwhile

    @property
    def available(self) -> bool:
        return bool(self.names)

    def automatic(self) -> int:
        """The card with the most memory, or else the first separate one, or else whatever there is."""
        strongest = best()
        for number, name in self.names.items():
            if strongest and name == strongest.name:
                return number
        separate = [n for n, name in self.names.items() if not built_in(name)]
        return (separate or list(self.names) or [0])[0]

    def choose(self, wanted_name: str) -> int:
        """By name, because the numbers can change. Empty means automatic."""
        return next((n for n, name in self.names.items() if name == wanted_name), self.automatic())
