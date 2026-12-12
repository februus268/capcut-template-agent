"""Shared data contracts for the CapCut template pipeline."""

from math import isclose
from pathlib import Path
from typing import Annotated, NotRequired, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from typing_extensions import TypedDict


class BeatSlot(BaseModel):
    """A one-based clip slot with timing in seconds from the start of the MP3."""

    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)

    index: Annotated[int, Field(ge=1)]
    start_time: Annotated[float, Field(ge=0)]
    end_time: Annotated[float, Field(gt=0)]
    duration: Annotated[float, Field(gt=0)]

    @model_validator(mode="after")
    def validate_timing(self) -> Self:
        if self.end_time <= self.start_time:
            raise ValueError("end_time must be greater than start_time")
        if not isclose(self.duration, self.end_time - self.start_time, abs_tol=1e-9):
            raise ValueError("duration must equal end_time minus start_time")
        return self


class SceneBlueprint(BaseModel):
    """Creative direction for the scene associated with a beat slot."""

    model_config = ConfigDict(extra="forbid", strict=True)

    slot_index: Annotated[int, Field(ge=1)]
    description: Annotated[str, Field(min_length=1)]
    text_hook_vi: Annotated[str, Field(min_length=1)]
    capcut_transition: Annotated[str, Field(min_length=1)]
    capcut_effect: Annotated[str, Field(min_length=1)]
    visual_prompt: Annotated[str, Field(min_length=1)]


class TemplateBlueprint(BaseModel):
    """The ordered scenes for a CapCut template and their theme."""

    model_config = ConfigDict(extra="forbid", strict=True)

    theme: Annotated[str, Field(min_length=1)]
    scenes: Annotated[list[SceneBlueprint], Field(min_length=1)]


class TrendTrack(BaseModel):
    """Metadata for a short YouTube result."""

    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)

    video_id: Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{11}$")]
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    view_count: Annotated[int, Field(ge=0)]
    duration: Annotated[float, Field(ge=15, le=45)]


class TrendCreative(BaseModel):
    """Vietnamese theme and a consistent visual direction for a track."""

    model_config = ConfigDict(extra="forbid", strict=True)

    theme: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    visual_style: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class TrendHunterUpdate(TypedDict):
    audio_path: Path
    theme: str
    visual_style: str
    trend_track: TrendTrack


class BeatAnalysisUpdate(TypedDict):
    bpm: float | None
    audio_duration: float
    beat_drop_timestamps: list[float]
    slots: list[BeatSlot]


class DirectorUpdate(TypedDict):
    blueprint: TemplateBlueprint


class AssetBuildUpdate(TypedDict):
    asset_dir: Path
    slot_image_paths: list[Path]
    clean_background_paths: list[Path]
    preview_video_path: Path
    rendered_audio_path: Path
    timeline_guide_path: Path


class DeliveryUpdate(TypedDict):
    archive_path: Path
    telegram_message_id: int


class AgentState(TypedDict):
    audio_path: NotRequired[str | Path]
    theme: NotRequired[str]
    visual_style: NotRequired[str]
    trend_track: NotRequired[TrendTrack]
    bpm: NotRequired[float | None]
    audio_duration: NotRequired[float]
    beat_drop_timestamps: NotRequired[list[float]]
    slots: NotRequired[list[BeatSlot]]
    blueprint: NotRequired[TemplateBlueprint]
    output_dir: NotRequired[str | Path]
    asset_dir: NotRequired[Path]
    slot_image_paths: NotRequired[list[Path]]
    clean_background_paths: NotRequired[list[Path]]
    preview_video_path: NotRequired[Path]
    rendered_audio_path: NotRequired[Path]
    timeline_guide_path: NotRequired[Path]
    archive_path: NotRequired[Path]
    telegram_message_id: NotRequired[int]
