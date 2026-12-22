"""The AI of the Roto Brush: SAM 2.1 (tiny, video version) by Meta, run by ONNX
Runtime on the graphics card, whatever its brand, through DirectML.

It looks at pictures of 1024 x 1024. `Look` is what it has seen in one of
them, `Memory` what it keeps of earlier frames to find the subject again."""
import logging
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from app.common.dependencies import ROTO_PARTS as PARTS
from app.common.graphics import best
from app.common.paths import bin_dir

log = logging.getLogger("roto")

SIZE = 1024
_RECENT = 6  # frames it compares with, besides the one that was made by hand
_POINTERS = 15
_MEAN, _SPREAD = np.float32([0.485, 0.456, 0.406]), np.float32([0.229, 0.224, 0.225])


def model_folder() -> Path:
    return bin_dir() / "sam2"


def model_missing() -> bool:
    return not all((model_folder() / f"{part}.onnx").is_file() for part in PARTS)


@dataclass
class Look:
    near: np.ndarray  # details
    middle: np.ndarray
    far: np.ndarray  # meaning
    places: np.ndarray


@dataclass
class Answer:
    levels: np.ndarray  # 1024 x 1024; above 0 is the subject
    seen: float  # above 0: the subject is in the picture
    pointer: np.ndarray


@dataclass
class Memory:
    tokens: np.ndarray
    places: np.ndarray
    pointer: np.ndarray


class Brain:
    """Not for use by several threads."""

    def __init__(self, processor_only: bool = False):
        import onnxruntime  # only when it is needed: this takes a moment
        onnxruntime.set_default_logger_severity(3)
        self._parts = {}
        self.on_card = not processor_only and "DmlExecutionProvider" in onnxruntime.get_available_providers()
        while not self._parts:
            options = onnxruntime.SessionOptions()
            options.log_severity_level = 3
            providers = ["CPUExecutionProvider"]
            if self.on_card:  # both are what DirectML asks for
                options.enable_mem_pattern = False
                options.execution_mode = onnxruntime.ExecutionMode.ORT_SEQUENTIAL
                # Asked for the fastest card, ONNX Runtime itself can take the one inside the processor.
                card = best()
                providers = [("DmlExecutionProvider", {"device_id": card.number if card else 0}), *providers]
            try:
                self._parts = {part: onnxruntime.InferenceSession(str(model_folder() / f"{part}.onnx"), options,
                                                                  providers=providers) for part in PARTS}
            except Exception as error:
                if not self.on_card:
                    raise
                log.warning("The graphics card can't run the Roto Brush, the processor takes over: %s", error)
                self._parts, self.on_card = {}, False
        log.info("Roto Brush runs on the %s", "graphics card" if self.on_card else "processor")

    def _run(self, part: str, **values) -> dict[str, np.ndarray]:
        session = self._parts[part]
        return dict(zip([output.name for output in session.get_outputs()], session.run(None, values)))

    def look(self, rgb: np.ndarray) -> Look:
        small = rgb.shape[0] >= SIZE and rgb.shape[1] >= SIZE
        picture = cv2.resize(rgb, (SIZE, SIZE), interpolation=cv2.INTER_AREA if small else cv2.INTER_LINEAR)
        picture = (picture.astype(np.float32) / 255 - _MEAN) / _SPREAD
        seen = self._run("vision_encoder", pixel_values=picture.transpose(2, 0, 1)[None])
        return Look(seen["feats0"], seen["feats1"], seen["feats2"], seen["pos2"])

    def answer(self, look: Look, points=(), labels=(), memories: list[Memory] | None = None) -> Answer:
        """`points`: from 0 to 1 in the picture. `labels`: 1 belongs to the
        subject, 0 doesn't. `memories`: the one made by hand first."""
        far = self._remembering(look, memories) if memories else look.far
        if not len(points):
            points, labels = [(0.0, 0.0)], [-1]  # what the model takes as "no points"
        asked = np.asarray(points, np.float32).reshape(1, 1, -1, 2) * SIZE
        found = self._run("mask_decoder", feats0=look.near, feats1=look.middle, feats2=far, input_points=asked,
                          input_labels=np.asarray(labels, np.int32).reshape(1, 1, -1))
        pointers = found["object_pointer"].reshape(-1, 256)
        levels = found["high_res_masks"].reshape(-1, SIZE, SIZE)
        best = int(found["iou_scores"].reshape(-1).argmax())
        return Answer(levels[min(best, len(levels) - 1)], float(found["object_score_logits"].reshape(-1)[0]),
                      pointers[min(best, len(pointers) - 1)])

    def _remembering(self, look: Look, memories: list[Memory]) -> np.ndarray:
        def flat(values):
            return values.reshape(1, 256, -1).transpose(2, 0, 1)
        first, rest = memories[0], memories[1:]
        bank = [first, *rest[-_RECENT:]]
        pointers = np.concatenate([memory.pointer.reshape(4, 1, 64) for memory in [first, *rest[-_POINTERS:][::-1]]])
        found = self._run(
            "memory_attention", current_vision_features=flat(look.far), current_vision_position_embeddings=flat(look.places),
            spatial_memory=np.concatenate([memory.tokens for memory in bank]),
            spatial_memory_position_embeddings=np.concatenate([memory.places for memory in bank]),
            pointer_memory=pointers, pointer_memory_position_embeddings=np.zeros_like(pointers))["conditioned_features"]
        return found.reshape(1, -1, 256).transpose(0, 2, 1).reshape(look.far.shape)

    def remember(self, look: Look, levels: np.ndarray, pointer: np.ndarray, seen: float = 10.0,
                 by_hand: bool = False) -> Memory:
        kept = self._run("memory_encoder", vision_features=look.far, pred_masks_high_res=levels[None, None].astype(np.float32),
                         object_score_logits=np.float32([[seen]]), is_mask_from_pts=np.array([by_hand]))
        return Memory(kept["memory_tokens"], kept["memory_pos_enc"], pointer)

    @staticmethod
    def forget(memories: list[Memory]) -> list[Memory]:
        """Only what can still be used."""
        return memories if len(memories) <= _POINTERS + 1 else [memories[0], *memories[-_POINTERS:]]
