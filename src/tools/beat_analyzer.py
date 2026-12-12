"""Estimate tempo and build practical, beat-aligned MP3 clip slots."""

import logging
from math import ceil
from pathlib import Path

import librosa
import numpy as np
from numpy.typing import NDArray

from src.schemas.state import AgentState, BeatAnalysisUpdate, BeatSlot

logger = logging.getLogger(__name__)

ONSET_FRAME_SECONDS = 0.01
MIN_ANALYSIS_SECONDS = 0.4
MIN_SLOT_SECONDS = 1.5
MIN_TARGET_SLOTS = 8
MAX_TARGET_SLOTS = 15
TARGET_SLOT_SECONDS = 2.75
CUT_SNAP_SECONDS = 0.35


def _select_clip_cuts(
    onset_envelope: NDArray[np.floating],
    beat_frames: NDArray[np.signedinteger],
    sample_rate: int,
    hop_length: int,
    sample_count: int,
) -> list[int]:
    min_slot_samples = ceil(MIN_SLOT_SECONDS * sample_rate)
    target_count = max(MIN_TARGET_SLOTS, round(sample_count / (sample_rate * TARGET_SLOT_SECONDS)))
    slot_count = min(target_count, MAX_TARGET_SLOTS, sample_count // min_slot_samples)
    if slot_count <= 1:
        return []

    onset_frames = librosa.onset.onset_detect(
        onset_envelope=onset_envelope, sr=sample_rate, hop_length=hop_length
    )
    if not onset_frames.size and not beat_frames.size:
        return []

    strengths = onset_envelope[onset_frames]
    # A percentile-based threshold is less sensitive to one unusually loud peak.
    cutoff = 0.75 * np.percentile(strengths, 75) if strengths.size else 0
    anchors = (onset_frames[strengths >= cutoff] * hop_length, beat_frames * hop_length)
    snap_distance = round(CUT_SNAP_SECONDS * sample_rate)
    cuts: list[int] = []
    previous_cut = 0
    for index in range(1, slot_count):
        earliest = previous_cut + min_slot_samples
        latest = sample_count - (slot_count - index) * min_slot_samples
        nominal = min(latest, max(earliest, round(index * sample_count / slot_count)))
        cut = nominal
        # Favor musical accents while reserving enough audio for every later slot.
        for candidates in anchors:
            nearby = candidates[
                (candidates >= earliest) & (candidates <= latest)
                & (np.abs(candidates - nominal) <= snap_distance)
            ]
            if nearby.size:
                cut = int(nearby[np.abs(nearby - nominal).argmin()])
                break
        cuts.append(cut)
        previous_cut = cut
    return cuts


def beat_analyzer_node(state: AgentState) -> BeatAnalysisUpdate:
    """Analyze the MP3 at state["audio_path"] and return a LangGraph state update.

    Cuts favor nearby onsets and tracked beats. The slots span the full decoded
    track. Very short tracks or tracks without detected rhythm use one slot.
    """
    audio_path = Path(state["audio_path"])
    if audio_path.suffix.lower() != ".mp3":
        raise ValueError(f"Expected an .mp3 file: {audio_path}")
    if not audio_path.is_file():
        raise FileNotFoundError(f"MP3 file not found: {audio_path}")

    logger.info("Analyzing MP3: %s", audio_path)
    try:
        samples, sample_rate = librosa.load(audio_path, sr=None, mono=True)
    except Exception as exc:
        raise RuntimeError(f"Could not decode MP3 '{audio_path}': {exc}") from exc

    if not samples.size:
        raise ValueError(f"MP3 contains no audio samples: {audio_path}")

    audio_duration = samples.size / sample_rate
    bpm: float | None = None
    cut_samples: list[int] = []
    if audio_duration >= MIN_ANALYSIS_SECONDS:
        try:
            hop_length = max(1, round(sample_rate * ONSET_FRAME_SECONDS))
            onset_envelope = librosa.onset.onset_strength(
                y=samples, sr=sample_rate, hop_length=hop_length
            )
            tempo, beat_frames = librosa.beat.beat_track(
                onset_envelope=onset_envelope, sr=sample_rate, hop_length=hop_length
            )
            if beat_frames.size >= 2:
                bpm = float(np.asarray(tempo).item())
            cut_samples = _select_clip_cuts(
                onset_envelope, beat_frames, sample_rate, hop_length, samples.size
            )
        except Exception as exc:
            raise RuntimeError(f"Could not analyze beats in '{audio_path}': {exc}") from exc

    boundaries = [0, *cut_samples, samples.size]
    slots = [
        BeatSlot(
            index=index,
            start_time=start / sample_rate,
            end_time=end / sample_rate,
            duration=(end - start) / sample_rate,
        )
        for index, (start, end) in enumerate(zip(boundaries[:-1], boundaries[1:]), start=1)
    ]
    logger.info("Selected %d cuts across %d slots", len(cut_samples), len(slots))
    return {
        "bpm": bpm,
        "audio_duration": audio_duration,
        "beat_drop_timestamps": [cut / sample_rate for cut in cut_samples],
        "slots": slots,
    }
