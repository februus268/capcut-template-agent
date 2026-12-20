"""Shared data contracts for the CapCut template pipeline."""

from math import isclose
from pathlib import Path
from typing import Annotated, Literal, NotRequired, Self, get_args
from unicodedata import normalize

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationInfo, field_validator, model_validator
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
    text_hook_vi: str = Field(description="Vietnamese overlay, or an empty string for an intentional pause.")
    capcut_transition: Annotated[str, Field(min_length=1)]
    capcut_effect: Annotated[str, Field(min_length=1)]
    visual_prompt: Annotated[str, Field(min_length=1)]


TemplateArchetype = Literal[
    "ai_transformation", "ai_video_motion", "pure_beat_sync", "hook_only", "lyric_vibe"
]
TEMPLATE_ARCHETYPES = get_args(TemplateArchetype)
TEXT_FREE_ARCHETYPES = frozenset({"ai_transformation", "ai_video_motion", "pure_beat_sync"})
MOTION_ARCHETYPES = frozenset({"ai_transformation", "ai_video_motion"})
SeoTitle = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
SeoHashtag = Annotated[str, StringConstraints(strip_whitespace=True, max_length=32, pattern=r"^#\w+$")]


class TemplateBlueprint(BaseModel):
    """The ordered scenes for a CapCut template and their theme."""

    model_config = ConfigDict(extra="forbid", strict=True)

    theme: Annotated[str, Field(min_length=1)]
    scenes: Annotated[list[SceneBlueprint], Field(min_length=1)]
    archetype: TemplateArchetype = "hook_only"
    hook_candidates_vi: list[str] = Field(default_factory=list, max_length=5)
    seo_titles: list[SeoTitle] = Field(default_factory=list, max_length=3)
    seo_hashtags: list[SeoHashtag] = Field(default_factory=list, max_length=5)
    capcut_ai_effect_tip: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)] = (
        "Đặt từng ảnh đúng mốc nhạc rồi xem lại nhịp cắt trong CapCut."
    )

    @field_validator("seo_titles", "seo_hashtags")
    @classmethod
    def validate_seo_suggestions(cls, values: list[str], info: ValidationInfo) -> list[str]:
        normalized = [normalize("NFC", " ".join(value.split())) for value in values]
        expected_count = 3 if info.field_name == "seo_titles" else 5
        if normalized and len(normalized) != expected_count:
            raise ValueError(f"Expected {expected_count} SEO suggestions.")
        if len({value.casefold() for value in normalized}) != len(normalized):
            raise ValueError("SEO suggestions must be distinct.")
        return normalized

    def with_archetype_pacing(self) -> Self:
        """Apply the caption layout before any copy review or rendering."""
        if "archetype" not in self.model_fields_set:
            return self

        if self.archetype in TEXT_FREE_ARCHETYPES:
            keep: set[int] = set()
        elif self.archetype == "hook_only":
            keep = {0}
        else:
            written = [i for i, scene in enumerate(self.scenes) if scene.text_hook_vi.strip()]
            max_written = len(self.scenes) * 3 // 5
            if len(written) <= max_written:
                return self
            keep = {
                written[i * (len(written) - 1) // max(1, max_written - 1)]
                for i in range(max_written)
            }

        scenes = [
            scene if i in keep else scene.model_copy(update={"text_hook_vi": ""})
            for i, scene in enumerate(self.scenes)
        ]
        return self.model_copy(update={"scenes": scenes})


class WinningTemplateExample(BaseModel):
    """A creator-curated reference example for the Director."""

    model_config = ConfigDict(extra="forbid", strict=True)

    theme: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    archetype: TemplateArchetype
    hook: Annotated[str, StringConstraints(strip_whitespace=True, max_length=120)]
    slot_count: Annotated[int, Field(ge=1)]
    notes: Annotated[str, StringConstraints(strip_whitespace=True, max_length=400)]


class TrendTrack(BaseModel):
    """Metadata for a selected video or audio track."""

    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)

    video_id: Annotated[str, Field(pattern=r"^(?:[A-Za-z0-9_-]{11}|[0-9]{12,30}|soundcloud:[0-9]{1,30})$")]
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    view_count: Annotated[int, Field(ge=0)]
    duration: Annotated[float, Field(gt=0)] | None
    upload_date: str | None = None


class TrendCreative(BaseModel):
    """Vietnamese theme and a consistent visual direction for a track."""

    model_config = ConfigDict(extra="forbid", strict=True)

    theme: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    visual_style: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    trend_context: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class TrendHunterUpdate(TypedDict):
    audio_path: Path
    theme: str
    visual_style: str
    trend_track: TrendTrack
    trend_context: str
    trend_source: str
    trend_url: str
    audio_fingerprint: list[int]
    working_audio_path: Path
    lyric_cues: NotRequired[list["LyricCue"]]


class BeatAnalysisUpdate(TypedDict):
    bpm: float | None
    audio_duration: float
    beat_drop_timestamps: list[float]
    main_drop_timestamp: float | None
    strong_beat_timestamps: list[float]
    beat_grid_timestamps: NotRequired[list[float]]
    cut_timestamps: list[float]
    slots: list[BeatSlot]


CopyArchetype = Literal["upbeat", "chill", "slow"]
CapCutAIMedia = Literal["image", "video"]


class DirectorUpdate(TypedDict):
    blueprint: TemplateBlueprint
    copy_archetype: NotRequired[CopyArchetype]
    directed_effects: NotRequired[bool]
    edit_plan_version: NotRequired[int]
    capcut_ai_media: NotRequired[CapCutAIMedia]
    capcut_ai_model: NotRequired[str]


class AssetBuildUpdate(TypedDict):
    asset_dir: Path
    slot_image_paths: list[Path]
    clean_background_paths: list[Path]
    preview_video_path: Path
    rendered_audio_path: Path
    timeline_guide_path: Path
    timeline_manifest_path: Path
    fcpxml_path: NotRequired[Path]


class DeliveryUpdate(TypedDict):
    archive_path: Path | None
    telegram_message_id: int
    capcut_import_zip: NotRequired[Path | None]


class LyricCue(BaseModel):
    """Lyrics timed against the original audio source, in milliseconds."""

    start_ms: Annotated[int, Field(ge=0)]
    end_ms: Annotated[int, Field(gt=0)]
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]

    @model_validator(mode="after")
    def validate_interval(self) -> Self:
        if self.end_ms <= self.start_ms:
            raise ValueError("Lyric end must follow its start.")
        return self


EditProfile = Literal["director", "beat_accents", "clean_holds"]


class EditSelection(BaseModel):
    profile: EditProfile
    scores: dict[EditProfile, float]
    reference_ids: list[str] = Field(default_factory=list)


class AgentState(TypedDict):
    edit_selection: NotRequired[EditSelection]
    template_kind: NotRequired[Literal["standard", "capcut_ai"]]
    capcut_ai_media: NotRequired[CapCutAIMedia]
    capcut_ai_model: NotRequired[str]
    review_image_count: NotRequired[bool]
    approved_image_count: NotRequired[Annotated[int, Field(strict=True, ge=1)]]
    lyric_cues: NotRequired[list[LyricCue]]
    lyric_background_source: NotRequired[Path]
    auto_lyrics: NotRequired[bool]
    lyric_song: NotRequired[str]
    custom_url: NotRequired[str]
    custom_idea: NotRequired[str]
    forced_archetype: NotRequired[str]
    audio_path: NotRequired[str | Path]
    theme: NotRequired[str]
    visual_style: NotRequired[str]
    trend_track: NotRequired[TrendTrack]
    trend_context: NotRequired[str]
    trend_source: NotRequired[str]
    trend_url: NotRequired[str]
    audio_fingerprint: NotRequired[list[int]]
    bpm: NotRequired[float | None]
    copy_archetype: NotRequired[CopyArchetype]
    directed_effects: NotRequired[bool]
    edit_plan_version: NotRequired[int]
    audio_duration: NotRequired[float]
    beat_drop_timestamps: NotRequired[list[float]]
    main_drop_timestamp: NotRequired[float | None]
    strong_beat_timestamps: NotRequired[list[float]]
    beat_grid_timestamps: NotRequired[list[float]]
    cut_timestamps: NotRequired[list[float]]
    slots: NotRequired[list[BeatSlot]]
    blueprint: NotRequired[TemplateBlueprint]
    output_dir: NotRequired[str | Path]
    asset_dir: NotRequired[Path]
    slot_image_paths: NotRequired[list[Path]]
    clean_background_paths: NotRequired[list[Path]]
    preview_video_path: NotRequired[Path]
    rendered_audio_path: NotRequired[Path]
    timeline_guide_path: NotRequired[Path]
    timeline_manifest_path: NotRequired[Path]
    fcpxml_path: NotRequired[Path]
    run_dir: NotRequired[Path]
    draft_root: NotRequired[Path]
    capcut_draft_path: NotRequired[Path]
    working_audio_path: NotRequired[Path]
    archive_path: NotRequired[Path | None]
    telegram_message_id: NotRequired[int]
    open_capcut_after_delivery: NotRequired[bool]
    capcut_import_zip: NotRequired[Path | None]
