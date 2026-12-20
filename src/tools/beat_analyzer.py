"""Estimate tempo and build practical, beat-aligned MP3 clip slots."""

import logging
import re
from math import ceil
from pathlib import Path
from unicodedata import normalize

import librosa
import numpy as np
import soundfile as sf
from numpy.typing import NDArray

from src.schemas.state import AgentState, BeatAnalysisUpdate, BeatSlot
from src.tools.audio_excerpt import MAX_SOURCE_SECONDS, MIN_SOURCE_SECONDS

logger = logging.getLogger(__name__)

ONSET_FRAME_SECONDS = 0.01
INTRO_SECONDS = (1.8, 2.5)
RAPID_SLOT_SECONDS = (0.45, 0.85)
OUTRO_SECONDS = (1.2, 1.8)
MIN_TARGET_CUTS = 12
MAX_TARGET_CUTS = 18


def suggest_image_count(state: AgentState) -> tuple[int, str]:
    """Recommend an editable photo count within the analyzed cut budget."""
    slots = state["slots"]
    duration = slots[-1].end_time - slots[0].start_time
    bpm = state.get("bpm") or 0
    track = state.get("trend_track")
    high_energy = bpm >= 115 or (
        state.get("main_drop_timestamp") is not None
        and len(state.get("strong_beat_timestamps", [])) >= duration * 0.8
    )
    if state.get("forced_archetype") == "lyric_vibe":
        return min(len(slots), 3 if duration < 18 else 4), "Mẫu lời bài hát"
    for value in (state.get("custom_idea", ""), track.title if track else "", state.get("theme", "")):
        folded = normalize("NFKD", value.casefold().replace("đ", "d")).encode("ascii", "ignore").decode()
        words = " ".join(re.findall(r"[a-z0-9]+", folded))
        if re.search(r"\b(khoe xe|xe do|showcase|car edit|car montage|car meet|bike edit|nhieu goc)\b", words):
            count = 19 if high_energy and duration >= 22 else 12 if duration >= 18 else 8
            return min(len(slots), count), "Showcase nhiều góc"
        if re.search(r"\b(photo dump|recap|tong ket|nhat ky anh)\b", words):
            return min(len(slots), 10 if duration >= 20 else 7), "Photo dump hoặc recap"
        if re.search(r"\b(mot chan dung|mot khoanh khac|chill|lofi|ballad)\b", words):
            return min(len(slots), 4 if duration >= 18 else 3), "Ít ảnh, giữ cảnh lâu hơn"
    return min(len(slots), 8 if high_energy and duration >= 20 else 6), "Theo độ dài và nhịp nhạc"


def minimum_image_count(state: AgentState) -> int:
    return 1 if state.get("forced_archetype") == "lyric_vibe" else 2


def resize_image_slots(state: AgentState, count: int) -> AgentState:
    """Keep the excerpt and strongest cuts while merging adjacent photo slots."""
    slots = state["slots"]
    minimum = minimum_image_count(state)
    if not minimum <= count <= len(slots):
        raise ValueError(f"Chọn từ {minimum} đến {len(slots)} ảnh cho đoạn nhạc này.")
    if count == len(slots):
        return {}

    first, last = slots[0].start_time, slots[-1].end_time
    candidates = [slot.start_time for slot in slots[1:]]
    boundaries = [first, last]
    drop = state.get("main_drop_timestamp")
    if count > 1 and drop in candidates:
        boundaries.insert(1, drop)
    if count >= 6:
        boundaries = sorted(set([*boundaries, candidates[0], candidates[-1]]))
    accents = set(state.get("strong_beat_timestamps", [])) | set(state.get("beat_drop_timestamps", []))
    while len(boundaries) < count + 1:
        # Split the widest remaining intervals, favoring accents near the midpoint.
        point = max(
            (point for point in candidates if point not in boundaries),
            key=lambda point: (
                min(abs(point - boundary) for boundary in boundaries) + (0.15 if point in accents else 0),
                -point,
            ),
        )
        boundaries = sorted([*boundaries, point])
    return {
        "slots": [
            BeatSlot(index=index, start_time=left, end_time=right, duration=right - left)
            for index, (left, right) in enumerate(zip(boundaries, boundaries[1:]), start=1)
        ],
        "cut_timestamps": boundaries[1:-1],
        "main_drop_timestamp": drop if drop in boundaries[1:-1] else None,
    }


def _select_clip_cuts(
    onset_envelope: NDArray[np.floating],
    bass_envelope: NDArray[np.floating],
    anchor_frames: NDArray[np.signedinteger],
    drop_samples: list[int],
    sample_rate: int,
    hop_length: int,
    sample_count: int,
) -> tuple[list[int], int | None]:
    """Follow a run of close beat accents and reserve space for the closing hold."""
    positions = anchor_frames * hop_length
    strength = onset_envelope[anchor_frames] / max(float(onset_envelope.max()), 1e-9)
    rapid_min, rapid_max = (ceil(sample_rate * RAPID_SLOT_SECONDS[0]),
                            round(sample_rate * RAPID_SLOT_SECONDS[1]))
    intro_min, intro_max = (ceil(sample_rate * INTRO_SECONDS[0]), int(sample_rate * INTRO_SECONDS[1]))
    outro_min, outro_max = (ceil(sample_rate * OUTRO_SECONDS[0]), int(sample_rate * OUTRO_SECONDS[1]))

    def nearby_cut(first: int, last: int, preferred: int) -> int:
        distance = np.abs(positions - preferred)
        nearby = (positions >= first) & (positions <= last)
        if not nearby.any():
            return preferred
        scores = strength[nearby] - distance[nearby] / (0.65 * sample_rate)
        return int(positions[nearby][scores.argmax()])

    intro = nearby_cut(intro_min, intro_max, round(2.1 * sample_rate))
    outro = nearby_cut(sample_count - outro_max, sample_count - outro_min, sample_count - round(1.5 * sample_rate))
    cuts = [intro, outro]
    # A drop must be playable after the opening hook and leave room for a rapid section.
    eligible = (strength >= 0.25) & (positions <= outro - 2 * rapid_min) & (
        ((positions >= intro_min) & (positions <= intro_max)) | (positions >= intro + rapid_min)
    )
    main_drop = None
    if eligible.any():
        bass = bass_envelope[anchor_frames] / max(float(bass_envelope.max()), 1e-9)
        bass_hits = (bass >= 0.65) & (strength >= 0.35)
        rises = np.isin(positions, drop_samples)
        scores = strength + 0.5 * bass_hits * bass + 0.9 * rises
        main_drop = int(positions[eligible][scores[eligible].argmax()])
        if main_drop <= intro_max:
            intro = main_drop
        cuts = sorted({intro, main_drop, outro})

    target = min(MAX_TARGET_CUTS, max(MIN_TARGET_CUTS, round(sample_count / (1.15 * sample_rate))))
    target = min(target, len(anchor_frames) + 2)
    if main_drop is not None:
        cursor = main_drop
        max_hold = round(2.2 * sample_rate)
        while len(cuts) < target:
            nearby = (positions >= cursor + rapid_min) & (positions <= min(cursor + rapid_max, outro - rapid_min))
            if not nearby.any():
                break
            # Favor the next meaningful hit, with a small preference for earlier beats.
            scores = strength[nearby] - 0.35 * (positions[nearby] - cursor - rapid_min) / rapid_max
            point = int(positions[nearby][scores.argmax()])
            proposed = sorted([*cuts, point])
            reserve = sum(ceil((right - left) / max_hold) - 1 for left, right in zip(proposed, proposed[1:]))
            if len(proposed) + reserve > target:
                break
            cuts = proposed
            cursor = point

    # Use the remaining cut budget on the widest gaps, snapping primarily to musical hits.
    while len(cuts) < target:
        candidates: list[tuple[int, int, int]] = []
        for left, right in zip(cuts, cuts[1:]):
            minimum = rapid_min if main_drop is not None and left >= main_drop else rapid_max
            if right - left >= 2 * minimum:
                candidates.append((right - left, left, minimum))
        if not candidates:
            break
        width, left, minimum = max(candidates)
        midpoint = left + width // 2
        snap = round(0.35 * sample_rate)
        cut = nearby_cut(max(left + minimum, midpoint - snap),
                         min(left + width - minimum, midpoint + snap), midpoint)
        cuts = sorted([*cuts, cut])
    return cuts, main_drop


def _musical_accents(
    samples: NDArray[np.floating], envelope: NDArray[np.floating],
    anchors: NDArray[np.signedinteger], sample_rate: int, hop_length: int,
) -> tuple[list[int], list[int]]:
    """Separate prominent attacks from attacks followed by a sustained energy rise."""
    if not anchors.size:
        return [], []
    strength = envelope[anchors]
    if strength.max() <= 0:
        return [], []
    strong = (anchors[strength >= max(np.percentile(strength, 75), 0.3 * strength.max())]
              * hop_length).tolist()
    width = round(sample_rate * 0.35)
    floor = float(np.mean(samples**2)) * 0.15
    drops: list[int] = []
    for point in strong:
        if point < width or point + width > len(samples):
            continue
        before = float(np.mean(samples[point - width:point] ** 2))
        after = float(np.mean(samples[point:point + width] ** 2))
        if after >= 2.0 * max(before, floor, 1e-9) and (
            not drops or point - drops[-1] >= sample_rate
        ):
            drops.append(point)
    return strong, drops


def beat_analyzer_node(state: AgentState) -> BeatAnalysisUpdate:
    """Analyze the MP3 at state["audio_path"] and return a LangGraph state update.

    Slots cover every sample of the source recording from time zero.
    """
    audio_path = Path(state["audio_path"])
    if audio_path.suffix.lower() != ".mp3":
        raise ValueError(f"Expected an .mp3 file: {audio_path}")
    if not audio_path.is_file():
        raise FileNotFoundError(f"MP3 file not found: {audio_path}")

    logger.info("Analyzing MP3: %s", audio_path)
    try:
        with sf.SoundFile(audio_path) as audio:
            sample_rate = audio.samplerate
            duration = audio.frames / sample_rate
            if not MIN_SOURCE_SECONDS <= duration <= MAX_SOURCE_SECONDS:
                raise ValueError(f"Source audio must be {MIN_SOURCE_SECONDS}–{MAX_SOURCE_SECONDS} seconds "
                                 f"(received {duration:.2f} s).")
            source = audio.read(dtype="float32", always_2d=True)
    except ValueError:
        raise
    except Exception as exc:
        raise RuntimeError(f"Could not decode MP3 '{audio_path}': {exc}") from exc

    audio_duration = len(source) / sample_rate
    samples = source.mean(axis=1)
    channel_energy = np.mean(source**2, axis=0)
    if np.mean(samples**2) < channel_energy.max() * 0.1:
        samples = source[:, channel_energy.argmax()]
    bpm: float | None = None
    try:
        hop_length = max(1, round(sample_rate * ONSET_FRAME_SECONDS))
        mel = librosa.feature.melspectrogram(y=samples, sr=sample_rate, hop_length=hop_length, n_mels=128)
        spectrum = librosa.power_to_db(mel)
        mel_centers = librosa.mel_frequencies(n_mels=mel.shape[0] + 2, fmax=sample_rate / 2)[1:-1]
        bass_bands = max(1, int(np.count_nonzero(mel_centers <= 180)))
        onset_envelope = librosa.onset.onset_strength(S=spectrum, sr=sample_rate, hop_length=hop_length)
        bass_envelope = librosa.onset.onset_strength(S=spectrum[:bass_bands], sr=sample_rate, hop_length=hop_length)
        tempo, beat_frames = librosa.beat.beat_track(
            onset_envelope=onset_envelope, sr=sample_rate, hop_length=hop_length, trim=False
        )
        if beat_frames.size >= 2:
            bpm = float(np.asarray(tempo).item())
        onset_frames = librosa.onset.onset_detect(
            onset_envelope=onset_envelope, sr=sample_rate, hop_length=hop_length,
        )
        anchors = np.union1d(onset_frames, beat_frames)
        strong_samples, drop_samples = _musical_accents(
            samples, onset_envelope, anchors, sample_rate, hop_length
        )
        cut_samples, main_drop = _select_clip_cuts(
            onset_envelope, bass_envelope, anchors, drop_samples, sample_rate, hop_length, samples.size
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
    logger.info("Analyzed the full %.3f s recording, with %d cuts and %d energy rises.",
                audio_duration, len(cut_samples), len(drop_samples))
    return {
        "bpm": bpm,
        "audio_duration": audio_duration,
        "beat_drop_timestamps": [point / sample_rate for point in drop_samples],
        "main_drop_timestamp": main_drop / sample_rate if main_drop is not None else None,
        "strong_beat_timestamps": [point / sample_rate for point in strong_samples],
        "beat_grid_timestamps": [int(frame) * hop_length / sample_rate
                                 for frame in beat_frames if int(frame) * hop_length < samples.size],
        "cut_timestamps": [point / sample_rate for point in cut_samples],
        "slots": slots,
    }
