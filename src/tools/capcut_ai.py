"""Prepare the media plan and authoring handoff for a one-photo CapCut AI template."""

import re
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from src.schemas.state import AgentState, BeatSlot, CapCutAIMedia, SceneBlueprint, TemplateBlueprint
from src.tools.timeline import Timeline

AI_HANDOFF_NAME = "capcut_ai_handoff.json"
CAPCUT_VIDEO_SECONDS = 5
DESKTOP_AI_SOURCE_SECONDS = 4.0
_LEGACY_DESKTOP_SOURCE_MAX_SECONDS = 9.5
MOBILE_PUBLISH_GUIDANCE = (
    "Import the ZIP as an editable draft and use Upload to Space. Open it in CapCut Mobile on the same account. "
    "Select the source photo and paste the supplied prompt into the compatible clip-bound AI authoring tool with the suggested model if available. "
    "Generate only when the current request shows 0 credits. Keep the music on its own track and follow the planned reveal timing. "
    "Use the eligible Create AI Template publishing task when available. The creator controls generation and publishing."
)
AI_MODELS: dict[CapCutAIMedia, tuple[str, ...]] = {
    "image": ("Seedream 4.3", "GPT Image 2", "Seedream 5.5", "Nano Banana 3"),
    "video": ("Dreamina Seedance 1.0 Fast", "Seedance 2.5 Flash", "Dreamina Seedance 2.5"),
}
CAPCUT_PROMPT_DIRECTIONS = {
    "GPT Image 2": "Describe the composition and each visual element's placement. If the design needs lettering, specify the exact short phrase and its position.",
    "Seedream 4.3": "Describe one clear wardrobe or scene edit, with concrete fabric, lighting and framing cues for a natural portrait.",
    "Seedream 5.5": "Describe the main subject, the reference details to retain, and the new styling in separate clauses.",
    "Nano Banana 3": "State the reference-preserving edit first. Specify which features, clothes and surroundings stay and which change.",
    "Dreamina Seedance 1.0 Fast": "Fit one simple movement into five seconds. Use a single continuous shot, one subject, and a stable ending pose.",
    "Seedance 2.5 Flash": "Describe a quick single-shot reveal and one restrained movement. Keep the reference identity stable throughout.",
    "Dreamina Seedance 2.5": "Describe the opening frame, one controlled motion, and a settled end state in sequence.",
}


class CapCutVideoSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    model: str = AI_MODELS["video"][0]
    duration_seconds: int = CAPCUT_VIDEO_SECONDS
    resolution: str = "720p"
    max_credits: int = 0


class CapCutAIHandoff(BaseModel):
    """Februus authoring specification. CapCut does not import this as an AI template."""

    model_config = ConfigDict(extra="forbid", strict=True)

    title: str
    status: str = "prepared_for_capcut_authoring"
    fps: int = Field(gt=0)
    width: int
    height: int
    replaceable_photo_count: int = 1
    sample_photo: str
    demo_after_image: str | None = None
    audio: str
    after_start_frame: int
    after_end_frame: int
    prompt: str
    media_kind: CapCutAIMedia = "image"
    suggested_models: tuple[str, ...] = AI_MODELS["image"]
    aspect_ratio: str = "9:16"
    video_settings: CapCutVideoSettings | None = None
    # Retained for Desktop authoring kits created before the Mobile handoff.
    desktop_source_end_frame: int | None = Field(default=None, gt=0)
    creator_task_publish_route: Literal["desktop_space_mobile", "zip_space_mobile"] = "desktop_space_mobile"
    native_regeneration_verified: bool = False
    acceptance_check: str = (
        "In CapCut, bind one replaceable photo to both the Before scene and the AI input. "
        "When qualifying the authoring workflow, test one replacement and verify that CapCut "
        "generates a new After while retaining the reveal frame and duration."
    )

    @property
    def after_duration(self) -> float:
        return (self.after_end_frame - self.after_start_frame) / self.fps

    @property
    def full_clip_image_effect(self) -> bool:
        return self.media_kind == "image" and self.demo_after_image is None and self.after_start_frame == 0

    @model_validator(mode="after")
    def validate_authoring_window(self) -> "CapCutAIHandoff":
        if self.desktop_source_end_frame is not None and self.desktop_source_end_frame > min(
            self.after_end_frame, int(self.fps * _LEGACY_DESKTOP_SOURCE_MAX_SECONDS),
        ):
            raise ValueError("The initial Desktop AI clip must fit the final timeline and stay within 9.5 seconds.")
        return self


def desktop_ai_source_frames(total_frames: int, fps: int) -> int:
    """Return the single source clip's duration at native AI authoring time."""
    return min(total_frames, int(DESKTOP_AI_SOURCE_SECONDS * fps))


def choose_capcut_ai_media(state: AgentState) -> CapCutAIMedia:
    if media := state.get("capcut_ai_media"):
        return media
    idea = state.get("custom_idea", "").casefold()
    for media, models in AI_MODELS.items():
        if any(model.casefold() in idea for model in models):
            return media
    track = state.get("trend_track")
    motion = r"\b(?:chuyển động|di chuyển|máy quay|nhảy|vũ đạo|image.to.video|camera move)\b"
    if re.search(r"\b(?:ảnh tĩnh|ảnh ai|hình tĩnh|still image|ai image)\b", idea):
        return "image"
    if re.search(motion, idea) or re.search(r"\bvideo\b", idea):
        return "video"
    cues = " ".join((state.get("theme", ""), state.get("visual_style", ""), track.title if track else ""))
    return "video" if re.search(motion, cues.casefold()) else "image"


def choose_capcut_ai_model(state: AgentState, media: CapCutAIMedia) -> str:
    models = AI_MODELS[media]
    if (saved := state.get("capcut_ai_model")) in models:
        return saved
    idea = state.get("custom_idea", "").casefold()
    for model in models:
        if model.casefold() in idea:
            return model
    if media == "image":
        cues = f"{idea} {state.get('theme', '')} {state.get('visual_style', '')}".casefold()
        if re.search(r"\b(?:poster|collage|typography|ghép bố cục|chữ trên ảnh|chữ trong ảnh)\b", cues):
            return "GPT Image 2"
    return models[0]


def single_photo_slots(
    slots: list[BeatSlot], drop: float | None, *, beats: list[float] | None = None,
    media_kind: CapCutAIMedia = "image",
) -> list[BeatSlot]:
    """Keep the analyzed excerpt for an image effect, or two shots for video."""
    start, end = slots[0].start_time, slots[-1].end_time
    if media_kind == "image":
        return [BeatSlot(index=1, start_time=start, end_time=end, duration=end-start)]
    length = end - start
    if length < 4.0:
        raise ValueError("The CapCut AI authoring draft needs at least four seconds of audio.")
    if drop is not None and start + 2.0 <= drop <= end - 2.0:
        reveal = drop
    else:
        midpoint = start + length / 2
        candidates = [point for point in beats or [] if start + 2.0 <= point <= end - 2.0]
        reveal = min(candidates, key=lambda point: abs(point - midpoint), default=midpoint)
    boundaries = (start, reveal, end)
    return [
        BeatSlot(index=index, start_time=left, end_time=right, duration=right - left)
        for index, (left, right) in enumerate(zip(boundaries[:-1], boundaries[1:], strict=True), 1)
    ]


def build_capcut_ai_prompt(
    scene: SceneBlueprint, media_kind: CapCutAIMedia, *, full_clip_image_effect: bool = False,
) -> str:
    """Format an After scene for CapCut's image or image-to-video generator."""
    if full_clip_image_effect:
        return "\n\n".join((
            "Use the supplied Image 1 as the identity reference for this photo edit. Preserve the "
            "person's recognizable facial proportions, skin tone and identity. Apply the target design "
            "to that person, following its wardrobe, pose, composition and lighting instructions. "
            "Keep the source outfit where the design explicitly calls for it.",
            f"Target design: {scene.description.strip()}",
            "Create one still image in vertical 9:16. If the design includes multiple views of the same "
            "person, preserve their identity in every view. Keep face integration natural, skin texture "
            "realistic and hands anatomically consistent. Avoid unrelated people, extra limbs, borders "
            "and invented lettering. Include only typography explicitly requested in the target design.",
        ))
    reference = (
        "Use one supplied photo as the sole identity reference. Preserve the same recognizable face, "
        "facial proportions, skin tone and gaze. Keep the initial pose, camera angle and framing. "
        "Apply the requested transformation to that person. Compose vertically in 9:16. Keep the "
        "face fully visible with breathing room around the head and a clean silhouette."
    )
    if media_kind == "image":
        shot = "Create one still image of the finished transformation in a single frame."
    else:
        shot = (
            f"Create one continuous {CAPCUT_VIDEO_SECONDS}-second image-to-video shot. "
            "Show the completed transformation in the first "
            "frame. Perform one smooth movement, then settle on a clear final pose. Keep the face, "
            "outfit, background and light consistent throughout. Avoid cuts, morphing, flicker, "
            "lip-sync and generated audio.\n"
            f"Motion direction: {scene.description.strip()}"
        )
    return "\n\n".join((
        reference,
        f"Transformed look: {scene.visual_prompt.strip()}",
        shot,
        "Keep one subject. Avoid extra people, duplicated limbs, obscured faces, logos and borders. "
        "Do not add text unless the transformed look explicitly specifies an exact phrase in the design.",
    ))


def write_ai_handoff(
    path: Path, timeline: Timeline, blueprint: TemplateBlueprint, media_kind: CapCutAIMedia = "image",
    *, model: str | None = None,
) -> CapCutAIHandoff:
    before, after = timeline.slots[0], timeline.slots[-1]
    full_clip_image_effect = media_kind == "image" and len(timeline.slots) == 1
    models = AI_MODELS[media_kind]
    model = model if model in models else models[0]
    handoff = CapCutAIHandoff(
        title=timeline.theme, fps=timeline.fps, width=timeline.width, height=timeline.height,
        sample_photo=before.clean_background,
        demo_after_image=None if full_clip_image_effect else after.clean_background, audio=timeline.audio,
        after_start_frame=after.start_frame, after_end_frame=after.end_frame,
        media_kind=media_kind, suggested_models=(model, *(other for other in models if other != model)),
        video_settings=CapCutVideoSettings(model=model) if media_kind == "video" else None,
        creator_task_publish_route="zip_space_mobile",
        prompt=build_capcut_ai_prompt(blueprint.scenes[-1], media_kind,
                                      full_clip_image_effect=full_clip_image_effect),
    )
    handoff.acceptance_check = MOBILE_PUBLISH_GUIDANCE
    if handoff.video_settings:
        handoff.acceptance_check += (
            " Fit the generated video to the After range. If it ends early, hold its final frame through the music ending."
        )
    path.write_text(handoff.model_dump_json(indent=2) + "\n", encoding="utf-8")
    return handoff
