"""Estimate tempo and choose clip boundaries from strong MP3 onsets."""

import logging
from pathlib import Path

import librosa
import numpy as np
from numpy.typing import NDArray

from src.schemas.state import AgentState, BeatAnalysisUpdate, BeatSlot

logger = logging.getLogger(__name__)

ONSET_FRAME_SECONDS = 0.01
MIN_SLOT_SECONDS = 0.4


def _select_clip_cuts(
    onset_envelope: NDArray[np.floating],
    sample_rate: int,
    hop_length: int,
    sample_count: int,
) -> list[float]:
    onset_frames = librosa.onset.onset_detect(
        onset_envelope=onset_envelope, sr=sample_rate, hop_length=hop_length
    )
    if not onset_frames.size:
        return []

    strengths = onset_envelope[onset_frames]
    # A percentile-based threshold is less sensitive to one unusually loud peak.
    cutoff = 0.75 * np.percentile(strengths, 75)
    strong_frames = onset_frames[strengths >= cutoff]
    min_slot_samples = round(MIN_SLOT_SECONDS * sample_rate)
    cuts: list[float] = []
    previous_cut = 0
    for frame in strong_frames:
        cut = int(frame) * hop_length
        if cut - previous_cut >= min_slot_samples and sample_count - cut >= min_slot_samples:
            cuts.append(cut / sample_rate)
            previous_cut = cut
    return cuts


def beat_analyzer_node(state: AgentState) -> BeatAnalysisUpdate:
    """Analyze the MP3 at state["audio_path"] and return a LangGraph state update.

    Beat-drop timestamps are strong onset estimates on a roughly 10 ms grid.
    The slots span the full decoded track. If there are no suitable cuts, the
    track is returned as one slot. A missing tempo estimate is reported as None.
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
    beat_drop_timestamps: list[float] = []
    # Tracks shorter than the minimum slot duration cannot contain a cut.
    if audio_duration >= MIN_SLOT_SECONDS:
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
            beat_drop_timestamps = _select_clip_cuts(
                onset_envelope, sample_rate, hop_length, samples.size
            )
        except Exception as exc:
            raise RuntimeError(f"Could not analyze beats in '{audio_path}': {exc}") from exc

    boundaries = [0.0, *beat_drop_timestamps, audio_duration]
    slots = [
        BeatSlot(index=index, start_time=start, end_time=end, duration=end - start)
        for index, (start, end) in enumerate(zip(boundaries[:-1], boundaries[1:]), start=1)
    ]
    logger.info("Found %d onset cuts and %d slots", len(beat_drop_timestamps), len(slots))
    return {
        "bpm": bpm,
        "audio_duration": audio_duration,
        "beat_drop_timestamps": beat_drop_timestamps,
        "slots": slots,
    }
