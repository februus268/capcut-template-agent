"""Prepare the media plan and authoring handoff for a one-photo CapCut AI template."""

from pathlib import Path

from pydantic import BaseModel, ConfigDict

from src.schemas.state import BeatSlot, TemplateBlueprint
from src.tools.timeline import Timeline

AI_HANDOFF_NAME = "capcut_ai_handoff.json"


class CapCutAIHandoff(BaseModel):
    """Februus authoring specification. CapCut does not import this as an AI template."""

    model_config = ConfigDict(extra="forbid", strict=True)

    title: str
    status: str = "prepared_for_capcut_authoring"
    fps: int
    width: int
    height: int
    replaceable_photo_count: int = 1
    sample_photo: str
    demo_after_image: str
    audio: str
    after_start_frame: int
    after_end_frame: int
    prompt: str
    acceptance_check: str = (
        "In CapCut, bind one replaceable photo to both the Before scene and the AI input. "
        "Replace sample photo A with a visibly different photo B. Verify that CapCut generates "
        "a new After from photo B while retaining the reveal frame and duration."
    )


def single_photo_slots(slots: list[BeatSlot], drop: float | None) -> list[BeatSlot]:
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
        reveal = start + length / 2
    boundaries = (excerpt_start, reveal, excerpt_start + length)
    return [
        BeatSlot(index=index, start_time=left, end_time=right, duration=right - left)
        for index, (left, right) in enumerate(zip(boundaries[:-1], boundaries[1:], strict=True), 1)
    ]


def write_ai_handoff(path: Path, timeline: Timeline, blueprint: TemplateBlueprint) -> None:
    before, after = timeline.slots
    style = blueprint.scenes[1].visual_prompt
    handoff = CapCutAIHandoff(
        title=timeline.theme, fps=timeline.fps, width=timeline.width, height=timeline.height,
        sample_photo=before.clean_background, demo_after_image=after.clean_background, audio=timeline.audio,
        after_start_frame=after.start_frame, after_end_frame=after.end_frame,
        prompt=(
            "Transform the person in the supplied photo. Preserve their facial features, pose and framing. "
            "Use the following description only for costume, lighting and art direction. Keep the input "
            f"person's identity and avoid captions or logos. Style description: {style}"
        ),
    )
    path.write_text(handoff.model_dump_json(indent=2) + "\n", encoding="utf-8")
