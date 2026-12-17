"""Small, pitch-synchronous timing adjustment for rushed Qwen endings."""
from __future__ import annotations

import numpy as np


def ease_voiced_ending(pcm: bytes, rate: int) -> bytes:
    """Stretch stable vowel cycles, preserving the last consonant and any silence.

    Input is only the unsent end of mono PCM16. Use an overlap with a matching
    pitch period, never a blind repeat of the last block or a lower sample rate.
    """
    x = np.frombuffer(pcm, dtype="<i2").astype(np.float64)
    frame = rate // 100
    if len(x) < 8 * frame:
        return pcm
    # Locate the last active 10 ms window, without trimming the input.
    windows = x[len(x) % frame:].reshape(-1, frame)
    power = np.mean(windows * windows, axis=1)
    indices = np.flatnonzero(power > max(80**2, power.max() * .003))
    if not len(indices) or len(power) - 1 - indices[-1] > 12:
        return pcm

    end = len(x) - (len(power) - 1 - indices[-1]) * frame
    width = 2 * frame
    low, high = round(rate * .004), round(rate * .013)
    blend = .5 - .5 * np.cos(np.linspace(0., np.pi, width))
    parts = []
    cursor = added = 0
    # Work on non-overlapping frames. Skip breaths, sibilants, stops and
    # transients instead of forcing an identical slowdown on every utterance.
    for pos in range(max(high, end - 40 * frame), end - width + 1, 4 * frame):
        current = x[pos:pos + width]
        energy = current @ current
        if energy < width * max(100**2, power.max() * .009):
            continue
        area = x[pos - high:pos + width - low]
        squares = np.cumsum(np.r_[0., area * area])
        energies = squares[width:] - squares[:-width]
        similarity = 2 * np.correlate(area, current) / (energies + energy)
        match = int(np.argmax(similarity))
        lag = high - match
        if similarity[match] < .78 or added + lag > 9 * frame:
            continue
        parts.extend((x[cursor:pos], current * (1 - blend) + area[match:match + width] * blend))
        cursor = pos + width - lag
        added += lag
    if not added:
        return pcm
    parts.append(x[cursor:])
    return np.rint(np.concatenate(parts)).astype("<i2").tobytes()
