"""Changes the speed of sound along a speed curve without changing its pitch.

The sound is cut into short overlapping pieces, which are laid out again at
their new times. Each piece may shift by up to 10 ms to where it joins the
previous one best. Every piece is placed from the curve itself, so sound and
picture can't drift apart.
"""
import numpy as np

WINDOW_S = 0.044
SEARCH_S = 0.010
CHUNK_PIECES = 200


def stretch(sound: np.ndarray, sample_rate: int, source: np.ndarray, output: np.ndarray, mute_below: float,
            write, on_progress=None) -> None:
    """`sound` (samples x channels, int16) begins at source[0]. `source` and
    `output` are matching moments in seconds. Calls write(int16 array)."""
    hop = int(sample_rate * WINDOW_S / 2)
    size = hop * 2
    search = int(sample_rate * SEARCH_S)
    total = round(float(output[-1]) * sample_rate)
    channels = sound.shape[1]
    window = np.hanning(size + 1)[:size, None].astype(np.float32)  # overlapping halves add up to 1

    def take(first: int, count: int) -> np.ndarray:
        """Samples, with silence outside the recording."""
        result = np.zeros((count, channels), np.float32)
        low, high = max(first, 0), min(first + count, len(sound))
        if high > low:
            result[low - first:high - first] = sound[low:high]
        return result

    tail = np.zeros((hop, channels), np.float32)
    previous = None
    made = 0
    pieces = total // hop + 2
    waiting: list[np.ndarray] = []
    loud_before = None
    for number in range(pieces):
        # The middle of this piece belongs at this moment of the result.
        moment = number * hop / sample_rate
        where = float(np.interp(moment, output, source))
        ahead = float(np.interp(moment + 0.005, output, source))
        behind = float(np.interp(moment - 0.005, output, source))
        span = min(moment + 0.005, output[-1]) - max(moment - 0.005, 0.0)
        speed = (ahead - behind) / span if span > 1e-9 else 1.0
        loud = 0.0 if speed < mute_below * 0.999 else 1.0

        first = round((where - source[0]) * sample_rate) - hop
        if previous is not None and loud:
            follow = previous + hop  # what would come next without any change
            if abs(follow - first) <= 1:
                first = follow
            else:
                first = _best_join(take(follow, hop).sum(1), take(first - search, hop + 2 * search).sum(1),
                                   first - search, first)
        piece = take(first, size) * window
        previous = first
        ready = tail + piece[:hop]
        tail = piece[hop:].copy()
        if number:  # the first half belongs before the beginning
            gain = np.linspace(loud_before, loud, hop, endpoint=False, dtype=np.float32)[:, None]
            waiting.append(ready * gain)
        loud_before = loud
        if len(waiting) >= CHUNK_PIECES or number == pieces - 1:
            block = np.concatenate(waiting)[:total - made]
            write(np.clip(np.rint(block), -32768, 32767).astype(np.int16))
            made += len(block)
            waiting = []
            if on_progress:
                on_progress(made, total)


def _best_join(wanted: np.ndarray, candidates: np.ndarray, offset: int, fallback: int) -> int:
    length = len(wanted)
    size = 1 << (len(candidates) + length - 1).bit_length()
    match = np.fft.irfft(np.fft.rfft(candidates, size) * np.conj(np.fft.rfft(wanted, size)), size)
    match = match[:len(candidates) - length + 1]
    energy = np.concatenate(([0.0], np.cumsum(candidates.astype(np.float64) ** 2)))
    energy = energy[length:] - energy[:-length]
    if energy.max() < length:  # silence
        return fallback
    return offset + int(np.argmax(match / np.sqrt(energy + length)))
