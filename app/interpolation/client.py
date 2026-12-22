"""The app's side of the RIFE helper process."""
import json
import logging
import subprocess
import sys
import threading

from app.common.paths import app_root, bin_dir

log = logging.getLogger("flow")


class FlowError(Exception):
    def __init__(self, kind: str, detail: str):
        super().__init__(detail)
        self.kind = kind  # engine, encoder or decoder


class FlowWorker:
    """Starts the helper and runs jobs on it, one at a time. run() blocks, so
    call it from a background thread. kill() may come from any thread."""

    def __init__(self, model: str, gpu: int, helpers: int):
        if getattr(sys, "frozen", False):
            command = [sys.executable, "--rife-worker"]
        else:
            command = [sys.executable, "-m", "app.interpolation.worker"]
        self._lock = threading.Lock()
        self._killed = False
        self._ready = False
        self._process = subprocess.Popen(
            [*command, str(bin_dir() / "rife" / "models" / model), str(gpu), str(helpers)],
            cwd=app_root(), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS)

    def run(self, job: dict, on_progress=None) -> None:
        if not self._ready:
            self._wait_for("ready")
            self._ready = True
        try:
            self._process.stdin.write(json.dumps(job).encode("ascii") + b"\n")
            self._process.stdin.flush()
        except OSError as error:
            raise FlowError("engine", "The RIFE helper has stopped") from error
        self._wait_for("done", on_progress)

    def _wait_for(self, wanted: str, on_progress=None) -> None:
        while True:
            try:
                line = self._process.stdout.readline()
            except ValueError:  # closed by kill()
                line = b""
            if not line:
                raise FlowError("engine", "The RIFE helper stopped unexpectedly")
            message = json.loads(line)
            if message["type"] == wanted:
                return
            if message["type"] == "progress" and on_progress:
                on_progress(message["done"], message["total"])
            elif message["type"] == "error":
                raise FlowError(message["kind"], message["detail"])

    def kill(self) -> None:
        with self._lock:
            if not self._killed:
                self._killed = True
                # The helper ends itself, FFmpeg and RIFE when its input closes.
                try:
                    self._process.stdin.close()
                except OSError:
                    pass
                try:
                    self._process.wait(2)
                except subprocess.TimeoutExpired:
                    self._process.kill()
                    self._process.wait()
                self._process.stdout.close()
