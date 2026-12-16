"""Prepare the media plan and authoring handoff for a one-photo CapCut AI template."""

import re
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from src.schemas.state import AgentState, BeatSlot, CapCutAIMedia, TemplateBlueprint
from src.tools.timeline import Timeline

AI_HANDOFF_NAME = "capcut_ai_handoff.json"
AI_MODELS: dict[CapCutAIMedia, tuple[str, ...]] = {
    "image": ("Seedream 4.3", "Seedream 5.5", "Nano Banana 3"),
    "video": ("Seedance 2.5 Flash", "Dreamina Seedance 2.5"),
}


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
    demo_after_image: str
    audio: str
    after_start_frame: int
    after_end_frame: int
    prompt: str
    media_kind: CapCutAIMedia = "image"
    suggested_models: tuple[str, ...] = AI_MODELS["image"]
    aspect_ratio: str = "9:16"
    native_regeneration_verified: bool = False
    acceptance_check: str = (
        "In CapCut, bind one replaceable photo to both the Before scene and the AI input. "
        "Replace sample photo A with a visibly different photo B. Verify that CapCut generates "
        "a new After from photo B while retaining the reveal frame and duration."
    )

    @property
    def after_duration(self) -> float:
        return (self.after_end_frame - self.after_start_frame) / self.fps


def choose_capcut_ai_media(state: AgentState) -> CapCutAIMedia:
    if media := state.get("capcut_ai_media"):
        return media
    track = state.get("trend_track")
    motion = r"\b(?:chuyển động|di chuyển|máy quay|nhảy|vũ đạo|image.to.video|camera move)\b"
    idea = state.get("custom_idea", "").casefold()
    if re.search(r"\b(?:ảnh tĩnh|ảnh ai|hình tĩnh|still image|ai image)\b", idea):
        return "image"
    if re.search(motion, idea) or re.search(r"\bvideo\b", idea):
        return "video"
    cues = " ".join((state.get("theme", ""), state.get("visual_style", ""), track.title if track else ""))
    return "video" if re.search(motion, cues.casefold()) else "image"


def single_photo_slots(
    slots: list[BeatSlot], drop: float | None, *, beats: list[float] | None = None,
    media_kind: CapCutAIMedia = "image",
) -> list[BeatSlot]:
    """Keep up to 15 seconds around a usable drop, with time for both shots."""
    start, end = slots[0].start_time, slots[-1].end_time
    length = min(15.0, end - start)
    if length < 4.0:
        raise ValueError("The CapCut AI authoring draft needs at least four seconds of audio.")
    if drop is not None and start + 2.0 <= drop <= end - 2.0:
        excerpt_start = min(max(drop - 4.0, start), end - length)
        reveal = drop
    else:
        excerpt_start = start
        midpoint = start + length / 2
        candidates = [point for point in beats or [] if start + 2.0 <= point <= start + length - 2.0]
        reveal = min(candidates, key=lambda point: abs(point - midpoint), default=midpoint)
    excerpt_end = excerpt_start + length
    if media_kind == "video":
        excerpt_end = min(excerpt_end, reveal + 8.0)
    boundaries = (excerpt_start, reveal, excerpt_end)
    return [
        BeatSlot(index=index, start_time=left, end_time=right, duration=right - left)
        for index, (left, right) in enumerate(zip(boundaries[:-1], boundaries[1:], strict=True), 1)
    ]


def write_ai_handoff(
    path: Path, timeline: Timeline, blueprint: TemplateBlueprint, media_kind: CapCutAIMedia = "image",
) -> CapCutAIHandoff:
    before, after = timeline.slots
    style = blueprint.scenes[1].visual_prompt
    prompt = (
        "Use the supplied photo as the sole reference for the person. Preserve their identity, "
        "facial features and composition. Transform only the costume, environment and lighting "
        "as described below. Use a vertical 9:16 composition. Avoid captions, logos and other people. "
    )
    if media_kind == "video":
        prompt += (
            "Create one continuous shot. Begin with the transformed person visible immediately, "
            "then carry out one controlled movement. Keep the camera and face stable enough to read clearly. "
            "Avoid scene cuts and keep the clip silent. "
        )
        prompt += f"Shot direction: {blueprint.scenes[1].description} "
    else:
        prompt += "Generate a single still image. Keep the subject's pose and framing. "
    handoff = CapCutAIHandoff(
        title=timeline.theme, fps=timeline.fps, width=timeline.width, height=timeline.height,
        sample_photo=before.clean_background, demo_after_image=after.clean_background, audio=timeline.audio,
        after_start_frame=after.start_frame, after_end_frame=after.end_frame,
        media_kind=media_kind, suggested_models=AI_MODELS[media_kind],
        prompt=f"{prompt}Art direction: {style}",
    )
    path.write_text(handoff.model_dump_json(indent=2) + "\n", encoding="utf-8")
    return handoff
