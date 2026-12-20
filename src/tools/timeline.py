"""The 30 fps edit plan shared by the renderer, guide, and bundle."""

import re
from bisect import bisect_right
from math import ceil
from typing import Literal, cast

from pydantic import BaseModel, Field, field_validator, model_validator

from src.schemas.state import (
    MOTION_ARCHETYPES, AgentState, BeatSlot, EditProfile, EditSelection, SceneBlueprint, SeoHashtag,
    SeoTitle, TemplateBlueprint,
)
from src.tools.beat_analyzer import RAPID_SLOT_SECONDS
from src.tools.edit_effects import (
    ACCENT_MOTIONS, ACCENT_TRANSITIONS, BEAT_ACCENT_FRAMES, FLASH_SECONDS,
    LIGHT_TRANSITIONS, MOTIONS, QUICK_MOTIONS, REVEAL_GRAPHICS, STANDARD_EDIT_VERSION, TRANSITIONS, ZOOM_MOTIONS,
    Edit, Motion, Pose, Transition, beat_accent_pose, motion_pose, normalized_style, theme_edits,
)
from src.tools.lyrics import LyricFrameCue, align_lyrics, clean_lyric_text

FPS = 30
LYRIC_BACKGROUND_NAME = "lyric_background.mp4"
TRANSITION_FRAMES: dict[Transition, int] = {
    "hard_cut": 0, "dissolve": 6, "flash": ceil(FLASH_SECONDS * FPS),
    "dip_to_black": 5, "whip_left": 5, "whip_right": 5, "zoom_match": 5,
    "pull_match": 6, "roll_reveal": 6, "push_up": 5,
    "soft_zoom_blend": 8, "sweep_down": 6, "diagonal_left": 6, "diagonal_right": 6,
    "spin_out": 6, "amber_wash": 5,
    "slide_left": 7, "slide_right": 7, "drop_away": 7, "lift_away": 7,
    "sweep_northwest": 6, "sweep_northeast": 6, "sweep_southwest": 6, "sweep_southeast": 6,
    "roll_left": 7, "roll_right": 7, "zoom_through": 5, "recede": 8,
    "gentle_fade": 10, "dip_to_navy": 8, "dip_to_rose": 9,
    "cream_wash": 6, "cool_wash": 6, "spring_exit": 8,
    "prism_reveal": 6, "shutter_reveal": 5, "film_leak": 9,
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
    beat_motion_frames: list[int] = Field(default_factory=list, description="Clip-relative beat accent frames")


class Timeline(BaseModel):
    version: Literal[1] = 1
    fps: Literal[30] = FPS
    width: Literal[1080] = 1080
    height: Literal[1920] = 1920
    source_start_seconds: float
    source_end_seconds: float
    audio: str
    background_video: Literal["lyric_background.mp4"] | None = None
    audio_edge_fades: bool = False
    theme: str
    archetype: str
    template_kind: Literal["standard", "capcut_ai"] = "standard"
    directed_effects: bool = False
    edit_selection: EditSelection | None = None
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

    @model_validator(mode="after")
    def validate_lyric_video(self) -> "Timeline":
        if self.background_video and (len(self.slots) != 1 or not self.lyrics or self.archetype != "lyric_vibe"
                                      or self.template_kind != "standard"):
            raise ValueError("A lyric video requires one standard clip and timed lyrics.")
        return self


def _directed_edit(
    transition_code: str, motion_code: str, *, index: int, energetic: bool,
    post_drop: bool, accent: str, previous: Transition, flash_ready: bool, reveal: bool,
    theme_default: Edit | None,
) -> tuple[Transition, Motion]:
    transition_code = transition_code.strip().casefold()
    motion_code = motion_code.strip().casefold()
    motion: Motion = "none"
    transition: Transition = "hard_cut"
    if post_drop and energetic:
        if accent == "strong_beat":
            accents: tuple[tuple[Transition, Motion], ...] = (
                ("hard_cut", "beat_pump"), ("push_up", "snap_pan"), ("whip_left", "punch_in"),
                ("hard_cut", "none"), ("whip_right", "tilt_pulse"), ("zoom_through", "step_zoom"),
                ("sweep_southeast", "bass_bounce"), ("hard_cut", "kick_left"), ("roll_right", "shutter_jolt"),
            )
            transition, motion = accents[index % len(accents)]
        if accent == "main_drop":
            transition, motion = "flash", "beat_pump"
        elif accent == "energy_rise":
            transition, motion = "roll_reveal", "snap_pan"
    else:
        holds: tuple[Edit, ...] = (
            ("hard_cut", "none"), ("dissolve", "lift"), ("hard_cut", "drift_right"), ("pull_match", "pull_back"),
            ("hard_cut", "drift_left"), ("gentle_fade", "portrait_float"), ("slide_right", "detail_scan_left"),
            ("hard_cut", "handheld_sway"), ("recede", "micro_pull"),
        )
        transition, motion = holds[index % len(holds)]
        if post_drop and accent in {"main_drop", "energy_rise"}:
            transition = "dip_to_black"
    if reveal and accent != "main_drop":
        transition, motion = "roll_reveal", "punch_in"
    elif theme_default is not None:
        transition, motion = theme_default
    if transition_code in TRANSITIONS:
        transition = cast(Transition, transition_code)
    if motion_code in MOTIONS:
        motion = cast(Motion, motion_code)
    if transition in LIGHT_TRANSITIONS and (
        not flash_ready or accent not in {"main_drop", "energy_rise"} or (transition == "flash" and not energetic)
    ):
        transition = "hard_cut"
    if transition in ACCENT_TRANSITIONS and (
        not energetic or (accent == "none" and not reveal)
    ):
        transition = "hard_cut"
    if motion in ACCENT_MOTIONS and (not energetic or (accent == "none" and not reveal)):
        motion = "none"
    if transition == previous:
        transition = "hard_cut"
    return transition, motion


def slot_pose(slot: TimelineSlot, frame: int, fps: int) -> Pose:
    base = motion_pose(slot.motion, frame / fps, (slot.end_frame - slot.start_frame) / fps)
    hit = bisect_right(slot.beat_motion_frames, frame) - 1
    if hit < 0 or (elapsed := frame - slot.beat_motion_frames[hit]) >= BEAT_ACCENT_FRAMES:
        return base
    pulse = beat_accent_pose(slot.index + hit, elapsed)
    return Pose(scale=base.scale * pulse.scale, x=base.x + pulse.x, y=base.y + pulse.y,
                angle=base.angle + pulse.angle, opacity=base.opacity)


def slot_motion_keyframes(slot: TimelineSlot, fps: int) -> list[tuple[int, Pose]]:
    if slot.motion == "none" and not slot.beat_motion_frames:
        return []
    length = slot.end_frame - slot.start_frame
    frames = {0, length // 4, length // 2, 3 * length // 4, length - 1}
    if slot.motion in QUICK_MOTIONS:
        frames.update(range(min(length, round(0.25 * fps) + 1)))
    for hit in slot.beat_motion_frames:
        frames.update(range(max(0, hit - 1), min(length, hit + BEAT_ACCENT_FRAMES + 1)))
    return [(frame, slot_pose(slot, frame, fps)) for frame in sorted(frames)]


_REMIX_STYLE = re.compile(r"\b(?:remix|dance|vu dao|dieu nhay|speed[ -]up|edm|vinahouse|giat giat)\b")
_GENTLE_STYLE = re.compile(r"\b(?:lang man|romantic|ballad|nhe nhang|chill|lofi|tam trang|dam cuoi|acoustic)\b")
_GENTLE_TRANSITIONS = {"hard_cut", "dissolve", "soft_zoom_blend", "gentle_fade", "dip_to_rose", "dip_to_black"}
_GENTLE_MOTIONS = {
    "none", "slow_zoom", "soft_breathe", "portrait_float", "micro_pull", "arc_left", "arc_right",
    "glide_down", "drift_left", "drift_right", "pull_back",
}
_DIRECTIONAL_HOLDS: tuple[Edit, ...] = (
    ("hard_cut", "arc_left"), ("slide_left", "glide_up"), ("dissolve", "portrait_float"),
    ("hard_cut", "arc_right"), ("lift_away", "detail_scan_left"),
)
_DIRECTIONAL_ACCENTS: tuple[Edit, ...] = (
    ("sweep_northeast", "diagonal_rise_right"), ("roll_right", "shutter_jolt"),
    ("push_up", "glide_up"), ("sweep_southwest", "kick_left"),
)
_ZOOM_TRANSITIONS = {"zoom_through", "zoom_match", "soft_zoom_blend", "pull_match"}


def _edit_style_context(state: AgentState, blueprint: TemplateBlueprint) -> tuple[str, str]:
    track = state.get("trend_track")
    direct = normalized_style(" ".join((state.get("custom_idea", ""), track.title if track else ""))).strip()
    return direct, normalized_style(blueprint.theme)


def gentle_standard_edit(state: AgentState, blueprint: TemplateBlueprint) -> bool:
    if state.get("template_kind") == "capcut_ai":
        return False
    direct, theme = _edit_style_context(state, blueprint)
    if _GENTLE_STYLE.search(direct):
        return True
    if _REMIX_STYLE.search(direct or theme):
        return False
    visual_style = normalized_style(state.get("visual_style", ""))
    return bool(_GENTLE_STYLE.search(theme) or _GENTLE_STYLE.search(visual_style)
                or blueprint.archetype == "lyric_vibe" or state.get("lyric_cues"))


def _remix_beats(state: AgentState, blueprint: TemplateBlueprint, origin: float) -> list[int]:
    if (state.get("template_kind") == "capcut_ai" or not state.get("directed_effects")
            or (state.get("bpm") or 0) < 125):
        return []
    direct, theme = _edit_style_context(state, blueprint)
    if state.get("copy_archetype") != "upbeat" and not _REMIX_STYLE.search(direct or theme):
        return []
    beats = [*state.get("beat_grid_timestamps", []), *state.get("strong_beat_timestamps", []),
             *state.get("beat_drop_timestamps", [])]
    return sorted({round((point - origin) * FPS) for point in beats})


def _standard_edit(
    scene: SceneBlueprint, index: int, count: int, *, energetic: bool, gentle: bool,
    accent: str, use_accent: bool, profile: EditProfile, style: str,
    palette: tuple[tuple[Edit, ...], tuple[Edit, ...]], previous: TimelineSlot | None,
) -> Edit:
    if previous is None:
        return "hard_cut", "none"
    ending = index == count - 1
    if ending and (not energetic or accent != "main_drop"):
        return "hard_cut", "none"

    holds, accents = palette
    holding = holds[(index - 1) % len(holds)]
    direction = _DIRECTIONAL_ACCENTS[(index - 1) % len(_DIRECTIONAL_ACCENTS)]
    hit = accents[(index - 1) % len(accents)]
    transition, motion = holding
    if energetic and accent == "main_drop":
        if re.search(r"\b(?:neon|cyberpunk|chrome|dem|night|sieu xe|khoe xe)\b", style):
            transition = "prism_reveal"
        elif re.search(r"\b(?:du lich|photo dump|recap|travel|hoang hon)\b", style):
            transition = "film_leak"
        else:
            transition = "shutter_reveal"
        motion = "none" if ending else hit[1]
    elif energetic and use_accent and profile != "clean_holds":
        transition = direction[0] if hit[0] in _ZOOM_TRANSITIONS | LIGHT_TRANSITIONS else hit[0]
        motion = hit[1]
    elif profile == "clean_holds" or scene.text_hook_vi.strip():
        transition = "dissolve" if index % 3 == 0 else "hard_cut"
        motion = "portrait_float" if scene.text_hook_vi.strip() else motion

    if profile == "director" and energetic and use_accent and accent != "main_drop":
        motion_hint = scene.capcut_effect.strip().casefold()
        transition_hint = scene.capcut_transition.strip().casefold()
        if motion_hint in QUICK_MOTIONS and motion_hint not in ZOOM_MOTIONS and motion_hint != "bass_bounce":
            motion = cast(Motion, motion_hint)
        if transition_hint in ACCENT_TRANSITIONS and transition_hint not in _ZOOM_TRANSITIONS:
            transition = cast(Transition, transition_hint)

    if motion in ZOOM_MOTIONS or motion == "bass_bounce":
        motion = direction[1] if energetic and use_accent else ("arc_left" if index % 2 else "arc_right")
    if motion == previous.motion and motion != "none":
        motion = "glide_down" if previous.motion != "glide_down" else "arc_right"
    if transition == previous.transition:
        transition = "hard_cut"
    if gentle:
        if transition not in _GENTLE_TRANSITIONS:
            transition = "dissolve" if index % 2 else "hard_cut"
        if motion not in _GENTLE_MOTIONS:
            motion = "portrait_float" if index % 2 else "glide_down"
    return transition, motion


def _ai_reveal_edit(
    state: AgentState, transition_code: str, motion_code: str, accent: str, cues: str,
) -> tuple[Transition, Motion, int]:
    bpm = state.get("bpm") or 0.0
    style = normalized_style(cues)
    driving = state.get("copy_archetype") == "upbeat" or bpm >= 124 or bool(re.search(
        r"\b(?:remix|edm|speed up|giat giat|vinahouse|dance)\b", style,
    ))
    cool = bool(re.search(r"\b(?:cyberpunk|neon|cobalt|chrome|night|dem|racing|sieu xe)\b", style))
    sharp = driving or (accent in {"main_drop", "energy_rise"} and (bpm >= 95 or cool))
    if sharp:
        transition: Transition = "prism_reveal" if cool else "shutter_reveal"
        if transition_code in {"prism_reveal", "shutter_reveal"}:
            transition = cast(Transition, transition_code)
    else:
        transition = "film_leak"
        if cool and transition_code == "prism_reveal":
            transition = "prism_reveal"
    motion: Motion = "reveal_push" if sharp else "reveal_float"
    if state.get("capcut_ai_media") == "video":
        motion = "reveal_settle"
    elif motion_code in {"reveal_push", "reveal_float"}:
        motion = cast(Motion, motion_code)
    frames = TRANSITION_FRAMES[transition]
    if bpm > 0:
        beats = 0.4 if driving else 0.5
        frames = max(4, min(12, round(beats * 60 * FPS / bpm)))
    return transition, motion, frames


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
    ai_reveal = directed and state.get("template_kind") == "capcut_ai"
    lyric_video = bool(state.get("lyric_background_source"))
    standard_direction = (directed and not ai_reveal and not lyric_video
                          and state.get("edit_plan_version") == STANDARD_EDIT_VERSION)
    gentle = gentle_standard_edit(state, blueprint)
    selection = state.get("edit_selection")
    if gentle and selection and selection.profile == "beat_accents":
        selection = None
    profile = selection.profile if selection else "director"
    remix_beats = ([] if standard_direction or gentle or lyric_video or profile == "clean_holds"
                   else _remix_beats(state, blueprint, origin))
    direct_style, theme_style = _edit_style_context(state, blueprint)
    standard_style = normalized_style(state.get("custom_idea", "")).strip() or f"{theme_style} {direct_style}"
    standard_energy = (state.get("copy_archetype") == "upbeat" or blueprint.archetype in MOTION_ARCHETYPES
                       or bool(_REMIX_STYLE.search(f"{direct_style} {theme_style}")) or (state.get("bpm") or 0) >= 128)
    legacy_energy = (
        bool(remix_beats) or blueprint.archetype in MOTION_ARCHETYPES or blueprint.archetype == "pure_beat_sync"
        or (blueprint.archetype == "hook_only" and state.get("copy_archetype") == "upbeat")
    )
    energetic = not gentle and (standard_energy if standard_direction else legacy_energy)
    track = state.get("trend_track")
    palette = theme_edits(state.get("custom_idea", ""), blueprint.theme, track.title if track else "") if directed else None
    last_pulse = -FPS
    last_flash = -FPS
    last_accent = -FPS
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
        reveal_frames = None
        if ai_reveal and i == 1:
            cues = " ".join((state.get("custom_idea", ""), blueprint.theme, track.title if track else "",
                             scene.visual_prompt))
            transition, motion, reveal_frames = _ai_reveal_edit(
                state, scene.capcut_transition.strip().casefold(), scene.capcut_effect.strip().casefold(), accent, cues,
            )
        elif standard_direction:
            accent_gap = round(FPS * (0.85 if profile == "beat_accents" else 1.15))
            near_drop = main_drop_frame is not None and 0 < main_drop_frame - start < accent_gap
            use_accent = accent == "main_drop" or (
                accent != "none" and not near_drop and start - last_accent >= accent_gap
            )
            transition, motion = _standard_edit(
                scene, i, len(slots), energetic=energetic, gentle=gentle, accent=accent, use_accent=use_accent,
                profile=profile, style=standard_style, palette=palette or (_DIRECTIONAL_HOLDS, _DIRECTIONAL_ACCENTS),
                previous=edit_slots[-1] if edit_slots else None,
            )
            if i and energetic and use_accent:
                last_accent = start
        elif directed:
            if 0 < i < len(slots) - 1:
                post_drop = main_drop_frame is not None and start >= main_drop_frame
                theme_default = None
                if palette:
                    holds, accents = palette
                    accent_edits = energetic and accent != "none" and (post_drop or main_drop_frame is None)
                    edits = accents if accent_edits else holds
                    theme_default = edits[(i - 1) % len(edits)]
                transition, motion = _directed_edit(
                    scene.capcut_transition, scene.capcut_effect, index=i, energetic=energetic,
                    post_drop=post_drop, accent=accent,
                    previous=edit_slots[-1].transition, flash_ready=start - last_flash >= FPS,
                    reveal=blueprint.archetype == "ai_transformation" and i % 2 == 1,
                    theme_default=theme_default,
                )
                if profile == "beat_accents":
                    if accent == "main_drop":
                        transition, motion = "zoom_match", "beat_pump"
                    elif i > 1 and accent in {"strong_beat", "energy_rise"}:
                        edit = palette[1][(i - 1) % len(palette[1])] if palette else ("push_up", "snap_pan")
                        transition, motion = edit
                    else:
                        transition = "hard_cut"
                    if transition in LIGHT_TRANSITIONS and (
                        start - last_flash < FPS or accent not in {"energy_rise", "main_drop"}
                    ):
                        transition = "hard_cut"
                elif profile == "clean_holds":
                    transition, motion = "hard_cut", "none"
                    if accent == "main_drop" or (i % 3 == 0 and end - start >= FPS):
                        transition, motion = "soft_zoom_blend", "micro_pull"
                if transition != "hard_cut" and transition == edit_slots[-1].transition:
                    transition = "hard_cut"
            if transition in LIGHT_TRANSITIONS:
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
        if gentle:
            if transition not in _GENTLE_TRANSITIONS:
                transition = "dissolve" if i and slot.duration >= 1.0 else "hard_cut"
            if motion not in _GENTLE_MOTIONS:
                motion = "soft_breathe" if slot.duration >= 1.0 else "none"
        frames = TRANSITION_FRAMES[transition] if reveal_frames is None else reveal_frames
        if lyric_video:
            transition, motion, frames = "dip_to_black", "none", round(0.85 * FPS)
        elif directed:
            frames = min(frames, (end - start) // 2)
        elif transition == "dissolve":
            frames = 5
        elif transition == "flash" and motion != "beat_pump":
            frames = 2
        stem = f"{slot.index:0{digits}d}_slot"
        beat_motion_frames: list[int] = []
        earliest = max(start + round(0.4 * FPS), round(1.8 * FPS))
        latest = min(end - BEAT_ACCENT_FRAMES - 1, boundaries[-1] - round(0.7 * FPS))
        for hit in remix_beats[bisect_right(remix_beats, earliest - 1):bisect_right(remix_beats, latest)]:
            if hit - last_pulse >= FPS:
                beat_motion_frames.append(hit - start)
                last_pulse = hit
        edit_slots.append(TimelineSlot(
            index=slot.index, image=f"{stem}.png", clean_background=f"clean_bg/{stem}.jpg",
            start_frame=start, end_frame=end, transition=transition,
            transition_frames=min(frames, end - start), motion=motion, accent=accent,
            text_hook_vi=scene.text_hook_vi,
            beat_motion_frames=beat_motion_frames,
        ))
    return Timeline(
        source_start_seconds=origin, source_end_seconds=slots[-1].end_time, audio=audio,
        background_video=LYRIC_BACKGROUND_NAME if lyric_video else None,
        audio_edge_fades=audio == "audio.wav",
        theme=blueprint.theme, archetype=blueprint.archetype,
        template_kind=state.get("template_kind", "standard"),
        directed_effects=directed,
        edit_selection=selection,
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
