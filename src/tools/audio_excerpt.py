"""Select and evaluate continuous audio excerpts for CapCut templates."""

from pathlib import Path

import numpy as np
import soundfile as sf
from numpy.typing import NDArray

MIN_SOURCE_SECONDS = 12
MAX_SOURCE_SECONDS = 240
EXCERPT_SECONDS = 24
FINGERPRINT_RATE = 8


def quiet_sections(samples: NDArray[np.floating], sample_rate: int) -> list[tuple[int, int]]:
    """Find sustained near-silence relative to the louder parts of the track."""
    block = max(1, round(0.05 * sample_rate))
    count = len(samples) // block
    if not count:
        return []
    power = np.square(samples[:count * block], dtype=np.float32).reshape(count, -1).mean(axis=1)
    reference = max(float(np.percentile(power, 75)), 1e-10)
    quiet = power < reference * 0.025
    changes = np.flatnonzero(np.diff(quiet, prepend=False, append=False))
    minimum = round(0.30 * sample_rate)
    return [(left * block, right * block)
            for left, right in zip(changes[::2], changes[1::2], strict=True)
            if (right - left) * block >= minimum]


def select_excerpt(
    samples: NDArray[np.floating], sample_rate: int, *, prefer_continuous: bool = True,
) -> tuple[int, int]:
    """Choose the highest-energy continuous window when a clean window exists.

    Shorter sources keep their full duration. If no 24-second run avoids
    sustained gaps, fall back to the strongest window.
    """
    length = EXCERPT_SECONDS * sample_rate
    if samples.shape[0] <= length:
        return 0, samples.shape[0]
    power = np.square(samples, dtype=np.float32)
    if power.ndim == 2:
        power = power.mean(axis=1)
    accumulated = np.empty(power.size + 1, dtype=np.float64)
    accumulated[0] = 0
    np.cumsum(power, dtype=np.float64, out=accumulated[1:])
    del power
    energies = accumulated[length:] - accumulated[:-length]
    gaps = quiet_sections(samples, sample_rate) if prefer_continuous else []
    spans = zip([0, *(end for _, end in gaps)], [*(start for start, _ in gaps), len(samples)], strict=True)
    candidates = [int(start + np.argmax(energies[start:end - length + 1]))
                  for start, end in spans if end - start >= length]
    best = max(candidates, key=energies.__getitem__) if candidates else int(np.argmax(energies))
    return best, best + length


def has_disruptive_audio_gaps(path: Path) -> bool:
    """Screen automatically discovered tracks for audible stop-start edits."""
    samples, rate = sf.read(path, dtype="float32", always_2d=True)
    first, last = select_excerpt(samples, rate)
    excerpt = samples[first:last]
    if not np.any(np.abs(excerpt) > 1e-4):
        return True
    # Ignore quiet boundaries. The editor handles those with edge fades.
    gaps = [(left, right) for left, right in quiet_sections(excerpt, rate)
            if left > rate * 0.05 and right < len(excerpt) - rate * 0.05]
    return len(gaps) >= 2 or any(right - left >= rate * 0.75 for left, right in gaps)


def fade_excerpt_edges(samples: NDArray[np.float32], sample_rate: int) -> None:
    """Smooth an excerpt in place without stretching or changing its sample count."""
    for seconds, tail in ((0.08, False), (0.45, True)):
        count = min(round(seconds * sample_rate), len(samples) // 8)
        if count < 2:
            continue
        ramp = np.linspace(0.0, 1.0, count, dtype=np.float32)
        gain = ramp * ramp * (3.0 - 2.0 * ramp)
        if tail:
            samples[-count:] *= gain[::-1, None]
        else:
            samples[:count] *= gain[:, None]


def fingerprint_excerpt(path: Path) -> list[int]:
    """Encode changes in spectral bands, independent of absolute volume."""
    samples, rate = sf.read(path, dtype="float32", always_2d=True)
    # Retain the window policy used by already-recorded fingerprints.
    first, last = select_excerpt(samples, rate, prefer_continuous=False)
    size = round(rate / 4)
    channel = samples[first:last, np.mean(samples[first:last] ** 2, axis=0).argmax()]
    if len(channel) < size:
        return []
    step = max(1, round(rate / FINGERPRINT_RATE))
    windows = np.lib.stride_tricks.sliding_window_view(channel, size)[::step]
    spectrum = np.abs(np.fft.rfft(windows * np.hanning(size), axis=1)) ** 2
    bands = np.rint(np.geomspace(80, 4800, 18) * size / rate).astype(int)
    if len(windows) < 2 or bands[-1] > spectrum.shape[1] or np.any(np.diff(bands) <= 0):
        return []
    energy = np.stack([spectrum[:, a:b].mean(axis=1) for a, b in zip(bands, bands[1:])], axis=1)
    log_energy = np.log(np.maximum(energy, 1e-10))
    changes = np.diff(np.diff(log_energy, axis=1), axis=0)
    codes = (changes > 0) @ (1 << np.arange(changes.shape[1]))
    return codes.tolist()


def excerpts_match(first: list[int], second: list[int]) -> bool:
    """Check for at least eight seconds of aligned spectral changes."""
    minimum = 8 * FINGERPRINT_RATE
    if min(len(first), len(second)) < minimum or min(len(set(first)), len(set(second))) < 12:
        return False
    for offset in range(minimum - len(second), len(first) - minimum + 1):
        a, b = max(0, offset), max(0, -offset)
        count = min(len(first) - a, len(second) - b)
        errors = sum((x ^ y).bit_count() for x, y in zip(first[a:a + count], second[b:b + count]))
        if errors <= count * 16 * 0.18:
            return True
    return False
