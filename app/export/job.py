"""Runs one export in the background."""
import ctypes
import dataclasses
import logging
import os
import subprocess
import tempfile
import threading
import time
from collections import deque

from PySide6.QtCore import QObject, Signal

from app.common.dependencies import find_ffmpeg_tool
from app.export.command import ExportRequest, build_commands, build_helper
from app.interpolation.client import FlowError, FlowWorker

log = logging.getLogger("export")

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001


class _Cancelled(Exception):
    pass


class _Failed(Exception):
    pass


def partial_path(output: str) -> str:
    """Exports are written here and renamed when complete, so a file with the
    final name is always a finished one."""
    stem, extension = os.path.splitext(output)
    return f"{stem}.partial{extension}"


def friendly_error(detail: str) -> str:
    lowered = detail.lower()
    if "no space left" in lowered:
        return "The disk is full."
    if "permission denied" in lowered:
        return "Windows refused to write there. The file may be open in another program."
    return "The video could not be exported."


class ExportJob(QObject):
    encoder_changed = Signal(str, bool)  # encoder, True if the graphics card failed first
    flow_fell_back = Signal()  # RIFE failed; a simpler method takes over
    progress = Signal(float, float)  # 0..1, seconds left (-1 = not known yet)
    finished = Signal(str)  # output path
    failed = Signal(str)
    cancelled = Signal()

    def __init__(self, request: ExportRequest, encoders: list[str], parent=None):
        super().__init__(parent)
        self.request = request
        self._encoders = encoders
        self._lock = threading.Lock()
        self._process: subprocess.Popen | FlowWorker | None = None
        self._cancel = False
        self._thread = threading.Thread(target=self._run, name="export", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def cancel(self) -> None:
        with self._lock:
            self._cancel = True
            if self._process:
                self._process.kill()

    def wait(self, seconds: float) -> None:
        self._thread.join(seconds)

    # --- background thread ---

    def _run(self) -> None:
        partial = partial_path(self.request.output)
        # Don't let the PC go to sleep in the middle of a long export.
        ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)
        try:
            with tempfile.TemporaryDirectory(prefix="videoplayer_", ignore_cleanup_errors=True) as temp:
                self._try_encoders(partial, temp)
            with self._lock:
                if self._cancel:
                    raise _Cancelled
                os.replace(partial, self.request.output)
            log.info("Export finished: %s", self.request.output)
            self.finished.emit(self.request.output)
        except _Cancelled:
            self._remove(partial)
            log.info("Export cancelled")
            self.cancelled.emit()
        except _Failed as error:
            self._remove(partial)
            log.error("Export failed: %s", error)
            self.failed.emit(friendly_error(str(error)))
        except Exception as error:
            self._remove(partial)
            log.exception("Export failed")
            self.failed.emit(friendly_error(str(error)))
        finally:
            ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS)

    def _try_encoders(self, partial: str, temp: str) -> None:
        for number, encoder in enumerate(self._encoders):
            self.encoder_changed.emit(encoder, number > 0)
            try:
                self._export_with(encoder, partial, temp)
                return
            except _Failed as error:
                # A full disk or locked file would fail the same way again.
                general = friendly_error(str(error)) != friendly_error("")
                if general or number == len(self._encoders) - 1:
                    raise
                log.warning("%s failed, trying the next encoder: %s", encoder, error)

    def _export_with(self, encoder: str, partial: str, temp: str) -> None:
        while self.request.uses_helper:
            jobs, commands = build_helper(self.request, encoder, partial, temp)
            try:
                self._run_helper(jobs, share=0.8 if commands else 1.0)
                for index, command in enumerate(commands):
                    self._run_pass(command, 0.8 + 0.1 * index, 0.1, index == len(commands) - 1)
                return
            except FlowError as error:
                with self._lock:
                    if self._cancel:
                        raise _Cancelled from error
                if error.kind != "engine" or not self.request.uses_rife:
                    raise _Failed(str(error)) from error
                log.error("RIFE failed, continuing without it: %s", error)
                flow = dataclasses.replace(self.request.flow, use_rife=False)
                self.request = dataclasses.replace(self.request, flow=flow)
                self.flow_fell_back.emit()
        commands = build_commands(self.request, encoder, partial, temp)
        for index, command in enumerate(commands):
            self._run_pass(command, index / len(commands), 1 / len(commands), index == len(commands) - 1)

    def _run_helper(self, jobs: list[dict], share: float) -> None:
        for job in jobs:
            log.info("Helper: %s", {key: value for key, value in job.items() if not key.endswith("_times")})
        with self._lock:
            if self._cancel:
                raise _Cancelled
            flow = self.request.flow
            if self.request.uses_rife:
                worker = FlowWorker(flow.model, flow.gpu, flow.helpers)
            else:
                worker = FlowWorker("", 0, 0)  # no AI needed
            self._process = worker
        started: list[float] = []

        def report(done: int, total: int):
            now = time.monotonic()
            if not started:
                started.append(now - 0.001)
                started.append(done)
            speed = (done - started[1]) / (now - started[0])
            left = (total - done) / speed if speed > 0 and now - started[0] > 1 and share == 1 else -1.0
            self.progress.emit(done / total * share, left)

        try:
            for job in jobs[:-1]:  # sound, which takes little time
                worker.run(job)
            worker.run(jobs[-1], report)
        finally:
            worker.kill()
            with self._lock:
                self._process = None

    def _run_pass(self, command: list[str], offset: float, share: float, last: bool) -> None:
        tool = find_ffmpeg_tool("ffmpeg")
        if tool is None:
            raise _Failed("ffmpeg.exe is missing from the bin folder")
        full = [str(tool), "-hide_banner", "-nostdin", "-y", "-loglevel", "error",
                "-progress", "pipe:1", "-nostats", "-stats_period", "0.25", *command]
        log.info("Running: %s", subprocess.list2cmdline(full))
        with self._lock:
            if self._cancel:
                raise _Cancelled
            self._process = subprocess.Popen(
                full, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace", env={**os.environ, "SVT_LOG": "1"},
                creationflags=subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS)
        messages: deque[str] = deque(maxlen=20)
        started = time.monotonic()
        length = max(self.request.length, 0.001)
        for line in self._process.stdout:
            key, separator, value = line.strip().partition("=")
            if key == "out_time_us" and value.lstrip("-").isdigit():
                done = min(max(int(value) / 1e6 / length, 0.0), 1.0)
                elapsed = time.monotonic() - started
                left = elapsed * (1 - done) / done if done > 0.01 and elapsed > 1 else -1.0
                # With several passes, only the last one can say what is left.
                self.progress.emit(offset + done * share, left if last else -1.0)
            elif line.strip() and not (separator and key.replace("_", "").isalnum() and " " not in key):
                messages.append(line.strip())
        self._process.stdout.close()
        code = self._process.wait()
        with self._lock:
            self._process = None
            if self._cancel:
                raise _Cancelled
        if code:
            raise _Failed("\n".join(messages) or f"FFmpeg stopped with code {code}")

    @staticmethod
    def _remove(path: str) -> None:
        for _ in range(20):  # Windows can hold the file briefly after a kill
            try:
                os.remove(path)
                return
            except FileNotFoundError:
                return
            except OSError:
                time.sleep(0.1)
        log.error("Could not delete the unfinished file %s", path)
