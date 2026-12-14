"""The 30 fps edit plan shared by the renderer, guide, and bundle."""

from math import ceil
from typing import Literal, cast

from pydantic import BaseModel, Field, field_validator

from src.schemas.state import MOTION_ARCHETYPES, AgentState, BeatSlot, SeoHashtag, SeoTitle, TemplateBlueprint
from src.tools.beat_analyzer import RAPID_SLOT_SECONDS
from src.tools.edit_effects import FLASH_SECONDS, MOTIONS, TRANSITIONS, Motion, Transition
from src.tools.lyrics import LyricFrameCue, align_lyrics, clean_lyric_text

FPS = 30
TRANSITION_FRAMES: dict[Transition, int] = {
    "hard_cut": 0, "dissolve": 6, "flash": ceil(FLASH_SECONDS * FPS),
    "dip_to_black": 5, "whip_left": 5, "whip_right": 5, "zoom_match": 5,
    "pull_match": 6, "roll_reveal": 6, "push_up": 5,
}


class TimelineSlot(BaseModel):
    index: int
    image: str
    clean_background: str
    start_frame: int
    end_frame: int
    transition: Transition
    transition_frames: int
    motion: Motion
    accent: Literal["none", "strong_beat", "energy_rise", "main_drop"]
    text_hook_vi: str


class Timeline(BaseModel):
    version: Literal[1] = 1
    fps: Literal[30] = FPS
    width: Literal[1080] = 1080
    height: Literal[1920] = 1920
    source_start_seconds: float
    source_end_seconds: float
    audio: str
    audio_edge_fades: bool = False
    theme: str
    archetype: str
    template_kind: Literal["standard", "capcut_ai"] = "standard"
    directed_effects: bool = False
    capcut_ai_effect_tip: str
    seo_titles: list[SeoTitle] = Field(default_factory=list)
    seo_hashtags: list[SeoHashtag] = Field(default_factory=list)
    trend_source: str | None = None
    trend_url: str | None = None
    strong_beat_frames: list[int]
    energy_rise_frames: list[int]
    main_drop_frame: int | None = None
    slots: list[TimelineSlot]
    lyrics: list[LyricFrameCue] = Field(default_factory=list)

    @field_validator("lyrics")
    @classmethod
    def clean_caption_tracks(cls, cues: list[LyricFrameCue]) -> list[LyricFrameCue]:
        return [cue.model_copy(update={"text": text}) for cue in cues if (text := clean_lyric_text(cue.text))]


def _directed_edit(
    transition_code: str, motion_code: str, *, index: int, energetic: bool,
    post_drop: bool, accent: str, previous: Transition, flash_ready: bool, reveal: bool,
) -> tuple[Transition, Motion]:
    transition_code = transition_code.strip().casefold()
    motion_code = motion_code.strip().casefold()
    motion: Motion = "none"
    transition: Transition = "hard_cut"
    if post_drop and energetic:
        if accent == "strong_beat":
            accents: tuple[tuple[Transition, Motion], ...] = (
                ("hard_cut", "beat_pump"), ("push_up", "snap_pan"), ("whip_left", "punch_in"),
                ("hard_cut", "none"), ("whip_right", "tilt_pulse"),
            )
            transition, motion = accents[index % len(accents)]
        if accent == "main_drop":
            transition, motion = "flash", "beat_pump"
        elif accent == "energy_rise":
            transition, motion = "roll_reveal", "snap_pan"
    else:
        holds: tuple[Motion, ...] = ("none", "lift", "drift_right", "pull_back", "drift_left")
        motion = holds[index % len(holds)]
        transition = "dissolve" if index % 4 == 1 else "pull_match" if index % 4 == 3 else "hard_cut"
        if post_drop and accent in {"main_drop", "energy_rise"}:
            transition = "dip_to_black"
    if reveal and accent != "main_drop":
        transition, motion = "roll_reveal", "punch_in"
    if transition_code in TRANSITIONS:
        transition = cast(Transition, transition_code)
    if motion_code in MOTIONS:
        motion = cast(Motion, motion_code)
    if transition == "flash" and (not energetic or not flash_ready or accent not in {"main_drop", "energy_rise"}):
        transition = "hard_cut"
    if transition in {"roll_reveal", "push_up"} and (not energetic or (accent == "none" and not reveal)):
        transition = "hard_cut"
    if motion == "snap_pan" and (not energetic or (accent == "none" and not reveal)):
        motion = "none"
    if transition == previous:
        transition = "hard_cut"
    return transition, motion


def build_timeline(
    slots: list[BeatSlot], blueprint: TemplateBlueprint, audio: str, state: AgentState,
) -> Timeline:
    origin = slots[0].start_time
    duration = slots[-1].end_time - origin
    boundaries = [round((slot.start_time - origin) * FPS) for slot in slots]
    boundaries.append(ceil(duration * FPS - 1e-9))
    digits = max(2, len(str(slots[-1].index)))
    main_drop = state.get("main_drop_timestamp")
    main_drop_frame = round((main_drop - origin) * FPS) if main_drop is not None else None
    directed = state.get("directed_effects", False)
    energetic = (blueprint.archetype in MOTION_ARCHETYPES or blueprint.archetype == "pure_beat_sync"
                 or (blueprint.archetype == "hook_only" and state.get("copy_archetype") == "upbeat"))
    last_flash = -FPS
    rapid_index = 0
    edit_slots: list[TimelineSlot] = []
    for i, (slot, scene) in enumerate(zip(slots, blueprint.scenes, strict=True)):
        start, end = boundaries[i:i + 2]
        accent = "none"
        if main_drop_frame == start:
            accent = "main_drop"
        elif any(abs(slot.start_time - point) <= 0.15 for point in state.get("beat_drop_timestamps", [])):
            accent = "energy_rise"
        elif any(abs(slot.start_time - point) <= 0.10 for point in state.get("strong_beat_timestamps", [])):
            accent = "strong_beat"
        transition: Transition = "hard_cut"
        motion: Motion = "none"
        if directed:
            if i == 1 and state.get("template_kind") == "capcut_ai":
                transition, motion = "roll_reveal", "punch_in"
            elif 0 < i < len(slots) - 1:
                transition, motion = _directed_edit(
                    scene.capcut_transition, scene.capcut_effect, index=i, energetic=energetic,
                    post_drop=main_drop_frame is not None and start >= main_drop_frame, accent=accent,
                    previous=edit_slots[-1].transition, flash_ready=start - last_flash >= FPS,
                    reveal=blueprint.archetype == "ai_transformation" and i % 2 == 1,
                )
            if transition == "flash":
                last_flash = start
        elif i and any(word in scene.capcut_transition.casefold() for word in ("dissolve", "crossfade")):
            transition = "dissolve"
        if not directed and "main_drop_timestamp" not in state:
            # Rebuilding a checkpoint created before velocity pacing preserves its edit.
            if blueprint.archetype != "pure_beat_sync":
                motion = "slow_zoom"
            reveal = blueprint.archetype == "ai_transformation" and i % 2 == 1
            motion_hit = blueprint.archetype == "ai_video_motion" and accent != "none"
            if i and blueprint.archetype in MOTION_ARCHETYPES and (reveal or motion_hit):
                transition, motion = "flash", "punch_in"
            if motion == "slow_zoom" and accent != "none" and "punch" in scene.capcut_effect.casefold():
                motion = "punch_in"
        elif not directed and i == len(slots) - 1:
            transition = "hard_cut"
        elif not directed and i and main_drop_frame is not None and start >= main_drop_frame:
            transition, motion = "hard_cut", "beat_pump"
            rapid_index = rapid_index + 1 if slot.duration <= RAPID_SLOT_SECONDS[1] + 1e-6 else 0
            alternate_flash = rapid_index % 2 == 1
            if accent in {"main_drop", "energy_rise"} or alternate_flash:
                transition = "flash"
        frames = TRANSITION_FRAMES[transition]
        if directed:
            frames = min(frames, (end - start) // 2)
        elif transition == "dissolve":
            frames = 5
        elif transition == "flash" and motion != "beat_pump":
            frames = 2
        stem = f"{slot.index:0{digits}d}_slot"
        edit_slots.append(TimelineSlot(
            index=slot.index, image=f"{stem}.png", clean_background=f"clean_bg/{stem}.jpg",
            start_frame=start, end_frame=end, transition=transition,
            transition_frames=min(frames, end - start), motion=motion, accent=accent,
            text_hook_vi=scene.text_hook_vi,
        ))
    return Timeline(
        source_start_seconds=origin, source_end_seconds=slots[-1].end_time, audio=audio,
        audio_edge_fades=audio == "audio.wav",
        theme=blueprint.theme, archetype=blueprint.archetype,
        template_kind=state.get("template_kind", "standard"),
        directed_effects=directed,
        capcut_ai_effect_tip=blueprint.capcut_ai_effect_tip,
        seo_titles=blueprint.seo_titles, seo_hashtags=blueprint.seo_hashtags,
        trend_source=state.get("trend_source"), trend_url=state.get("trend_url"),
        strong_beat_frames=[round((point - origin) * FPS)
                            for point in state.get("strong_beat_timestamps", []) if origin <= point < origin + duration],
        energy_rise_frames=[round((point - origin) * FPS)
                            for point in state.get("beat_drop_timestamps", []) if origin <= point < origin + duration],
        main_drop_frame=main_drop_frame,
        slots=edit_slots,
        lyrics=align_lyrics(state.get("lyric_cues", []), origin, slots[-1].end_time, FPS, boundaries[-1]),
    )
