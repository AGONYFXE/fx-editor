"""The RIFE helper: a separate process that makes in-between frames.

It is separate because the RIFE package blocks every thread of the process it
runs in. FFmpeg decodes into this process, RIFE fills in frames, and a second
FFmpeg encodes the result.

The app sends one job per line as JSON and gets JSON lines back:
  {"type": "ready"}                     RIFE has loaded
  {"type": "progress", "done", "total"}
  {"type": "done"}
  {"type": "error", "kind", "detail"}   kind: engine, encoder or decoder

Run as: python -m app.interpolation.worker MODEL_FOLDER GPU HELPERS
"""
import ctypes
import json
import multiprocessing
import os
import queue
import re
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from collections import deque
from dataclasses import dataclass, field
from multiprocessing import shared_memory

SCENE_CUT_SCORE = 10.0  # FFmpeg scdet's own default
MAX_GAP_S = 0.25  # don't morph across long still moments
REPEAT_DIFFERENCE = 0.6  # out of 255, in the part that changed most; real motion gives 2 or more
MAX_REPEAT_S = 0.13  # still for longer than this is a real pause, not a low frame rate
CLOSE_TO_FRAME = 0.02  # this near a real frame, use the real one
ENGINE_START_TIMEOUT_S = 30
ENGINE_FRAME_TIMEOUT_S = 60


class JobError(Exception):
    def __init__(self, kind: str, detail: str):
        super().__init__(detail)
        self.kind = kind


# --- RIFE processes ---

def load_rife(model: str, gpu: int):
    from rife_ncnn_vulkan_python import Rife, rife_ncnn_vulkan
    rife = Rife(gpuid=gpu, model=model, num_threads=1)
    if model.endswith("-lite"):
        # This model works in blocks of 128 pixels. The package assumes 64, which
        # gives speckled pictures with the motion in the wrong place.
        rife._rife_object = rife_ncnn_vulkan.wrapped.RifeWrapped(gpu, False, False, False, 1, False, True, 128)
        rife._load(model)
    return rife


def _engine_main(model: str, gpu: int, tasks, results) -> None:
    """Runs in its own process. Frames travel through shared memory."""
    try:
        import numpy as np
        rife = load_rife(model, gpu)
        probe = np.zeros((64, 64, 3), np.uint8)
        rife.process_cv2(probe, probe, 0.5)  # fails here if Vulkan doesn't work
        results.put(("ready", None))
    except BaseException:
        results.put(("failed", traceback.format_exc()))
        return
    memory, name = None, None
    while True:
        task = tasks.get()
        if task is None:
            return
        number, buffer_name, shape, first, second, moment, target = task
        try:
            if buffer_name != name:
                if memory:
                    memory.close()
                memory, name = shared_memory.SharedMemory(buffer_name), buffer_name
            size = shape[0] * shape[1] * 3

            def frame(slot):
                return np.frombuffer(memory.buf, np.uint8, size, slot * size).reshape(shape)

            made = rife.process_cv2(frame(first), frame(second), moment)
            memory.buf[target * size:(target + 1) * size] = made.tobytes()
            results.put(("made", number))
        except BaseException:
            results.put(("failed", traceback.format_exc()))


class Engine:
    def __init__(self, model: str, gpu: int, helpers: int):
        self.helpers = helpers
        self._tasks = multiprocessing.Queue()
        self._results = multiprocessing.Queue()
        self._processes = [
            multiprocessing.Process(target=_engine_main, args=(model, gpu, self._tasks, self._results), daemon=True)
            for _ in range(helpers)]
        for process in self._processes:
            process.start()
        for _ in self._processes:
            self._next_result(ENGINE_START_TIMEOUT_S)

    def _next_result(self, timeout: float):
        end = time.monotonic() + timeout
        while True:
            try:
                kind, value = self._results.get(timeout=0.5)
            except queue.Empty:
                if not all(process.is_alive() for process in self._processes):
                    raise JobError("engine", "A RIFE process stopped unexpectedly") from None
                if time.monotonic() > end:
                    raise JobError("engine", "RIFE stopped responding") from None
                continue
            if kind == "failed":
                raise JobError("engine", value)
            return value

    def request(self, *task) -> None:
        self._tasks.put(task)

    def wait_one(self) -> int:
        return self._next_result(ENGINE_FRAME_TIMEOUT_S)


# --- frames ---

@dataclass
class SourceFrame:
    slot: int
    time: float
    cut_before: bool  # a new scene starts with this frame
    users: int = 1


@dataclass
class OutputFrame:
    slot: int
    ready: bool
    uses: list[SourceFrame] = field(default_factory=list)
    own_slot: bool = False


class Buffers:
    """Frame slots in one shared memory block."""

    def __init__(self, width: int, height: int, count: int):
        self.shape = (height, width, 3)
        self.size = width * height * 3
        self.memory = shared_memory.SharedMemory(create=True, size=self.size * count)
        self.free = deque(range(count))

    def view(self, slot: int) -> memoryview:
        return self.memory.buf[slot * self.size:(slot + 1) * self.size]

    def close(self) -> None:
        try:
            self.memory.close()
        except BufferError:  # an error still points into it. That error matters more: another encoder may be tried
            pass
        self.memory.unlink()


class Decoder:
    """Frames with their exact times and scene-change scores."""

    _FRAME = re.compile(r"frame:\d+\s+pts:(-?\d+)")

    def __init__(self, command: list[str], offset: float, buffers: Buffers):
        self._offset = offset
        self._buffers = buffers
        self._info: queue.Queue = queue.Queue()
        self._messages: deque[str] = deque(maxlen=15)
        self._process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                         stderr=subprocess.PIPE, creationflags=subprocess.CREATE_NO_WINDOW)
        threading.Thread(target=self._read_info, daemon=True).start()
        self.count = 0

    def _read_info(self) -> None:
        microseconds = None
        for raw in self._process.stderr:
            line = raw.decode("utf-8", "replace").strip()
            match = self._FRAME.match(line)
            if match:
                microseconds = int(match.group(1))
            elif line.startswith("lavfi.scd.score=") and microseconds is not None:
                self._info.put((microseconds / 1e6, float(line.partition("=")[2])))
                microseconds = None
            elif line and not line.startswith("lavfi."):
                self._messages.append(line)
        self._info.put(None)

    def read(self) -> SourceFrame | None:
        slot = self._buffers.free.popleft()
        view = self._buffers.view(slot)
        filled = 0
        while filled < len(view):
            got = self._process.stdout.readinto(view[filled:])
            if not got:
                self._buffers.free.append(slot)
                if self._process.wait() and not self.count:
                    raise JobError("decoder", "\n".join(self._messages) or "The video could not be read")
                return None
            filled += got
        info = self._info.get(timeout=30)
        if info is None:
            raise JobError("decoder", "Frame times are missing\n" + "\n".join(self._messages))
        self.count += 1
        return SourceFrame(slot, info[0] + self._offset, info[1] >= SCENE_CUT_SCORE)

    def close(self) -> None:
        self._process.kill()
        self._process.wait()


class RepeatFilter:
    """Leaves out repeated frames.

    Screen recordings are often marked 60 fps while the game ran slower, so
    some frames are copies. Morphing from a frame to its own copy gives no
    motion, followed by a jump. Without the copies, the motion between two
    different frames is spread over the whole time between them.
    """

    def __init__(self, decoder: Decoder, buffers: Buffers):
        self._decoder = decoder
        self._buffers = buffers
        self._last_time = 0.0
        self._last_small = None
        self._repeat: SourceFrame | None = None  # newest copy of the last frame
        self._waiting: SourceFrame | None = None

    def _small(self, frame: SourceFrame):
        import numpy as np
        height, width, _ = self._buffers.shape
        step = max(1, min(height, width) // 180)
        picture = np.frombuffer(self._buffers.view(frame.slot), np.uint8).reshape(self._buffers.shape)
        return picture[::step, ::step, 1].astype(np.int16)

    def _is_repeat(self, small) -> bool:
        import numpy as np
        if self._last_small is None:
            return False
        difference = np.abs(small - self._last_small)
        # By blocks, so that something small that moves still counts as motion.
        rows, columns = (max(1, size // 16) for size in difference.shape)
        blocks = difference[:rows * 16, :columns * 16]
        if min(difference.shape) >= 16:
            blocks = blocks.reshape(rows, 16, columns, 16).mean((1, 3))
        return blocks.max() < REPEAT_DIFFERENCE

    def _drop_repeat(self) -> None:
        if self._repeat:
            self._buffers.free.append(self._repeat.slot)
            self._repeat = None

    def read(self) -> SourceFrame | None:
        if self._waiting:
            frame, self._waiting = self._waiting, None
            return frame
        while True:
            frame = self._decoder.read()
            if frame is None:
                self._drop_repeat()
                return None
            small = self._small(frame)
            if self._is_repeat(small):
                self._drop_repeat()
                self._repeat = frame
                continue
            paused = self._repeat and frame.time - self._last_time > MAX_REPEAT_S
            self._last_time, self._last_small = frame.time, small
            if paused:
                # Hold the still picture until just before it changes.
                self._waiting = frame
                frame, self._repeat = self._repeat, None
                return frame
            self._drop_repeat()
            return frame


class Encoder:
    def __init__(self, command: list[str]):
        self._errors = tempfile.TemporaryFile()
        self._process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                         stderr=self._errors, env={**os.environ, "SVT_LOG": "1"},
                                         creationflags=subprocess.CREATE_NO_WINDOW)

    def write(self, data) -> None:
        try:
            self._process.stdin.write(data)
        except OSError:
            self._fail()

    def finish(self) -> None:
        try:
            self._process.stdin.close()
        except OSError:
            pass
        if self._process.wait():
            self._fail()

    def _fail(self) -> None:
        self._process.wait()
        self._errors.seek(0)
        detail = self._errors.read()[-3000:].decode("utf-8", "replace").strip()
        raise JobError("encoder", detail or f"FFmpeg stopped with code {self._process.returncode}")

    def close(self) -> None:
        self._process.kill()
        self._process.wait()
        self._errors.close()


# --- one job ---

def choose(before: SourceFrame | None, after: SourceFrame | None, moment: float):
    """Which frame to show at a time: (frame, None) for a real one, or
    (None, fraction) to make one between the two."""
    if before is None:
        return after, None
    if after is None:
        return before, None
    gap = after.time - before.time
    fraction = (moment - before.time) / gap if gap > 0 else 0.0
    if fraction <= CLOSE_TO_FRAME or after.cut_before or gap > MAX_GAP_S:
        return before, None
    if fraction >= 1 - CLOSE_TO_FRAME:
        return after, None
    return None, fraction


def blend(buffers: Buffers, first: int, second: int, part: float, target: int) -> None:
    import cv2
    import numpy as np
    pictures = [np.frombuffer(buffers.view(slot), np.uint8) for slot in (first, second)]
    buffers.view(target)[:] = cv2.addWeighted(pictures[0], 1 - part, pictures[1], part, 0).tobytes()


def run_sound(job: dict, send) -> None:
    """Stretches the sound along the speed curve, into a file the export reads."""
    import numpy as np
    from app.interpolation.sound import stretch
    result = subprocess.run(job["decode"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.PIPE, creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        raise JobError("decoder", result.stderr.decode("utf-8", "replace")[-3000:])
    channels = job["channels"]
    samples = os.path.getsize(job["raw"]) // 2 // channels
    if samples:  # an empty file can't be mapped
        sound = np.memmap(job["raw"], np.int16, "r", shape=(samples, channels))
    else:
        sound = np.zeros((0, channels), np.int16)
    last_report = 0.0

    def report(done, total):
        nonlocal last_report
        if time.monotonic() - last_report > 0.2:
            last_report = time.monotonic()
            send({"type": "progress", "done": done, "total": total})

    with open(job["output"], "wb") as output:
        stretch(sound, job["sample_rate"], np.array(job["source_times"]), np.array(job["output_times"]),
                job["mute_below"], lambda block: output.write(block.tobytes()), report)


def run_job(job: dict, engine: Engine, send) -> None:
    import numpy as np
    if job["type"] == "sound":
        run_sound(job, send)
        return
    method = job["method"]  # rife, blend (mix two frames) or repeat
    total = job["count"]
    moments = job["start"] + np.arange(total + 1) / job["rate"]
    if "source_times" in job:
        moments = np.interp(np.arange(total + 1) / job["rate"], job["output_times"], job["source_times"])
    moments = moments.tolist()
    most_waiting = engine.helpers * 2 + 2
    buffers = Buffers(job["width"], job["height"], most_waiting * 3 + 6)
    decoder = encoder = None
    in_flight = 0
    try:
        decoder = Decoder(job["decode"], job["decode_offset"], buffers)
        encoder = Encoder(job["encode"])
        waiting: deque[OutputFrame] = deque()
        made: dict[int, OutputFrame] = {}
        written = 0
        last_report = 0.0

        def release(frame: SourceFrame | None):
            if frame:
                frame.users -= 1
                if not frame.users:
                    buffers.free.append(frame.slot)

        def write_first():
            nonlocal written, last_report, in_flight
            while not waiting[0].ready:
                made.pop(engine.wait_one()).ready = True
                in_flight -= 1
            output = waiting.popleft()
            with buffers.view(output.slot) as picture:  # given back also when the encoder fails, or the memory can't be closed
                encoder.write(picture)
            for frame in output.uses:
                release(frame)
            if output.own_slot:
                buffers.free.append(output.slot)
            written += 1
            now = time.monotonic()
            if now - last_report > 0.2 or written == total:
                last_report = now
                send({"type": "progress", "done": written, "total": total})

        source = decoder if method == "repeat" else RepeatFilter(decoder, buffers)
        before, after = None, source.read()
        if after is None:
            raise JobError("decoder", "No frames were found in this part of the video")
        for number in range(total):
            moment = moments[number]
            while after and after.time <= moment:
                release(before)
                before, after = after, source.read()
            real, fraction = choose(before, after, moment)
            if not real and (method == "repeat" or method == "blend"
                             and moments[number + 1] - moment > 0.999 * (after.time - before.time)):
                real = before  # blending only helps where there are too few frames
            if real:
                real.users += 1
                waiting.append(OutputFrame(real.slot, True, [real]))
            else:
                before.users += 1
                after.users += 1
                output = OutputFrame(buffers.free.popleft(), False, [before, after], own_slot=True)
                waiting.append(output)
                if method == "blend":
                    blend(buffers, before.slot, after.slot, fraction, output.slot)
                    output.ready = True
                else:
                    made[number] = output
                    engine.request(number, buffers.memory.name, buffers.shape, before.slot, after.slot,
                                   fraction, output.slot)
                    in_flight += 1
            while len(waiting) >= most_waiting:
                write_first()
        while waiting:
            write_first()
        encoder.finish()
    finally:
        if decoder:
            decoder.close()
        if encoder:
            encoder.close()
        # RIFE may still be using the memory after an error.
        while in_flight:
            try:
                engine.wait_one()
            except JobError:
                break
            in_flight -= 1
        buffers.close()


# --- process setup ---

def _end_children_with_this_process() -> None:
    """Puts this process in a Windows job, so that however it ends, the FFmpeg
    and RIFE processes it started end too."""
    class Limits(ctypes.Structure):
        _fields_ = [("times", ctypes.c_int64 * 2), ("flags", ctypes.c_uint32), ("sizes", ctypes.c_size_t * 2),
                    ("active", ctypes.c_uint32), ("affinity", ctypes.c_size_t), ("priority", ctypes.c_uint32 * 2),
                    ("io", ctypes.c_uint64 * 6), ("memory", ctypes.c_size_t * 4)]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.restype = ctypes.c_void_p
    kernel.GetCurrentProcess.restype = ctypes.c_void_p
    kernel.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    kernel.SetInformationJobObject.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32]
    job = kernel.CreateJobObjectW(None, None)  # kept open until the process ends
    limits = Limits()
    limits.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)) \
            or not kernel.AssignProcessToJobObject(job, kernel.GetCurrentProcess()):
        raise OSError(ctypes.get_last_error(), "Could not set up the process group")


def _take_over_pipes():
    """Keeps the pipes to the app for this process alone. On Windows a new
    process can freeze while starting if it inherits an input pipe that is
    being read, and RIFE's own messages must not mix with ours."""
    commands = os.fdopen(os.dup(0), "rb")
    replies = os.fdopen(os.dup(1), "wb")
    nothing = os.open(os.devnull, os.O_RDWR)
    os.dup2(nothing, 0)
    os.dup2(nothing, 1)
    os.close(nothing)
    return commands, replies


def main(arguments: list[str]) -> None:
    model, gpu, helpers = arguments[0], int(arguments[1]), int(arguments[2])
    commands, output = _take_over_pipes()

    def send(message: dict) -> None:
        output.write(json.dumps(message).encode("ascii") + b"\n")
        output.flush()

    jobs: queue.Queue = queue.Queue()

    def read_jobs():
        for line in commands:
            jobs.put(json.loads(line))
        os._exit(0)  # the app has gone

    try:
        _end_children_with_this_process()
        threading.Thread(target=read_jobs, daemon=True).start()
        engine = Engine(model, gpu, helpers)
    except JobError as error:
        send({"type": "error", "kind": error.kind, "detail": str(error)})
        os._exit(1)
    except Exception:
        send({"type": "error", "kind": "engine", "detail": traceback.format_exc()})
        os._exit(1)
    send({"type": "ready"})
    while True:
        job = jobs.get()
        try:
            run_job(job, engine, send)
            send({"type": "done"})
        except JobError as error:
            send({"type": "error", "kind": error.kind, "detail": str(error)})
            if error.kind == "engine":
                os._exit(1)
        except Exception:
            send({"type": "error", "kind": "engine", "detail": traceback.format_exc()})
            os._exit(1)


if __name__ == "__main__":
    multiprocessing.freeze_support()
    main(sys.argv[1:])
