"""Compare lightweight edits using audio accents and compatible CapCut references."""

import logging
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from src.schemas.state import AgentState, EditProfile, EditSelection
from src.tools.capcut_learner import TemplateBenchmark, load_benchmark_library
from src.tools.edit_effects import (
    ACCENT_MOTIONS, ACCENT_TRANSITIONS, LIGHT_TRANSITIONS, REVEAL_GRAPHICS, STANDARD_EDIT_VERSION, ZOOM_MOTIONS,
    normalized_style,
)
from src.tools.timeline import Timeline, build_timeline, gentle_standard_edit

logger = logging.getLogger(__name__)
OBSERVATIONS = Path(__file__).resolve().parents[2] / "data" / "capcut_edit_observations.json"


class EditObservation(BaseModel):
    """Creator observations keyed by public CapCut template ID."""

    model_config = ConfigDict(extra="forbid", strict=True)
    profile: EditProfile
    opening_seconds: float | None = Field(default=None, gt=0, le=15)
    accent_style: str = Field(default="", max_length=160)
    reason: str = Field(default="", max_length=240)


def load_edit_observations() -> dict[str, EditObservation]:
    try:
        return TypeAdapter(dict[str, EditObservation]).validate_json(OBSERVATIONS.read_bytes())
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        logger.warning("Could not read CapCut edit observations.")
        return {}


def _matches(timeline: Timeline, energetic: bool) -> list[TemplateBenchmark]:
    try:
        items = load_benchmark_library().templates
    except (OSError, ValueError):
        logger.warning("Could not read public CapCut benchmarks for timeline selection.")
        return []
    queries = {"giật giật", "beat sync", "beat sync with photos"} if energetic else {"photo dump", "lyric video"}
    duration = timeline.source_end_seconds - timeline.source_start_seconds
    count = len(timeline.slots)
    theme = set(normalized_style(timeline.theme).split())
    compatible = [
        item for item in items if not item.native_ai_evidence and item.aspect_ratio in {None, "9:16"}
        and item.query in queries and item.duration_seconds and item.slot_count
        and 0.65 <= item.duration_seconds / duration <= 1.5 and abs(item.slot_count - count) <= max(2, count // 3)
    ]
    compatible.sort(key=lambda item: (
        -len(theme.intersection(normalized_style(" ".join([item.title or "", *item.keywords])).split())),
        abs(item.duration_seconds / item.slot_count - duration / count),
        -(item.usage_count or item.export_count or 0),
    ))
    return compatible[:3]


def _score(timeline: Timeline, energetic: bool, target: float, *, varied_direction: bool = False) -> float:
    slots = timeline.slots
    strong = [slot for slot in slots[1:-1] if slot.accent != "none"]
    accented = [
        slot for slot in slots[1:-1]
        if slot.motion in ACCENT_MOTIONS or slot.transition in ACCENT_TRANSITIONS | LIGHT_TRANSITIONS
        or slot.transition == "zoom_match" or (varied_direction and slot.transition in REVEAL_GRAPHICS)
    ]
    alignment = sum(slot.accent != "none" for slot in accented) / max(1, len(accented))
    coverage = sum(slot in accented for slot in strong) / max(1, len(strong))
    density = len(accented) / max(1, len(slots) - 2)
    overlay_load = sum(slot.transition_frames for slot in slots) / slots[-1].end_frame
    opening = slots[0]
    score = 10 - 7 * abs(density - target) - 12 * max(0.0, overlay_load - 0.12)
    score -= 2 * (1 - alignment) if accented else 0
    score -= sum(bool(slot.text_hook_vi.strip()) for slot in accented) * 0.35
    score -= bool(opening.text_hook_vi) * (opening.transition != "hard_cut" or opening.motion != "none")
    if energetic and strong:
        score += 2 * coverage
        main_drop = next((slot for slot in strong if slot.accent == "main_drop"), None)
        score += 1.25 if main_drop is not None and main_drop in accented else 0
    diversity = len({(slot.transition, slot.motion) for slot in slots})
    if varied_direction:
        transitions = {slot.transition for slot in slots} - {"hard_cut"}
        motions = {slot.motion for slot in slots} - ZOOM_MOTIONS - {"none"}
        score += 0.40 * min(len(transitions), 4) + 0.40 * min(len(motions), 4)
        score -= sum(slot.motion in ZOOM_MOTIONS or bool(slot.beat_motion_frames) for slot in slots) * 0.7
    return score + min(diversity, 6 if energetic else 4) * 0.15


def select_edit(state: AgentState) -> AgentState:
    """Choose one plan before image requests and persist the decision in the checkpoint."""
    if (not state.get("directed_effects") or state.get("template_kind") == "capcut_ai"
            or state.get("lyric_background_source") or len(state["slots"]) < 3):
        return {}
    blueprint, slots = state["blueprint"], state["slots"]
    if gentle_standard_edit(state, blueprint):
        return {}
    baseline = build_timeline(slots, blueprint, "audio.wav", state)
    energetic = blueprint.archetype != "lyric_vibe" and (
        blueprint.archetype in {"ai_video_motion", "ai_transformation"}
        or state.get("copy_archetype") == "upbeat"
        or bool(state.get("main_drop_timestamp") and (state.get("bpm") or 0) >= 125)
    )
    references = _matches(baseline, energetic)
    observations = load_edit_observations()
    varied_direction = state.get("edit_plan_version") == STANDARD_EDIT_VERSION
    target = 0.45 if energetic else 0.08
    scores: dict[EditProfile, float] = {}
    profiles: tuple[EditProfile, ...] = ("director", "beat_accents", "clean_holds")
    for profile in profiles:
        candidate = baseline if profile == "director" else build_timeline(
            slots, blueprint, "audio.wav", {**state, "edit_selection": EditSelection(profile=profile, scores={})},
        )
        opening = candidate.slots[0].end_frame / candidate.fps
        observed = sum(
            1.0 if note.opening_seconds is None or abs(note.opening_seconds - opening) <= 0.5 else 0.5
            for item in references if (note := observations.get(item.template_id)) and note.profile == profile
        )
        # Observed references break close calls. Onset alignment and readable holds decide larger differences.
        scores[profile] = round(_score(candidate, energetic, target, varied_direction=varied_direction) + 0.2 * observed, 3)
    winner = max(profiles, key=scores.__getitem__)
    logger.info("Selected timeline profile %s from %s.", winner, scores)
    return {"edit_selection": EditSelection(
        profile=winner, scores=scores, reference_ids=[item.template_id for item in references],
    )}
