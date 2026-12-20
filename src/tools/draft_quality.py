"""Validate generated CapCut projects and record creator playback checks."""

import json
from datetime import datetime, timezone
from hashlib import file_digest, sha256
from pathlib import Path

from PIL import Image, ImageChops, ImageOps, ImageStat

from src.tools.capcut_ai import AI_HANDOFF_NAME, CapCutAIHandoff
from src.tools.edit_effects import REVEAL_GRAPHICS, TRANSITION_FILLS
from src.tools.lyrics import LYRIC_FONT
from src.tools.run_checkpoint import atomic_text
from src.tools.timeline import Timeline, slot_motion_keyframes

QUALITY_NAME = "februus_draft_quality.json"
PLAYBACK_NAME = "februus_playback_check.json"
CATALOG_GROUPS = (
    "effects", "video_effects", "transitions", "material_animations", "text_templates", "stickers", "plugin_effects",
)


def _check_tracks(content: dict, timeline: Timeline) -> None:
    def micros(frame: int) -> int:
        return round(frame * 1_000_000 / timeline.fps)

    def timings(ranges: list[tuple[int, int]]) -> list[tuple[int, int]]:
        return [(micros(start), micros(end) - micros(start)) for start, end in ranges]

    tracks = {track["name"]: track for track in content["tracks"]}

    def segments(name: str, kind: str) -> list[dict]:
        if name not in tracks:
            return []
        if tracks[name]["type"] != kind:
            raise ValueError(f"Draft track {name} must be {kind}.")
        return tracks[name]["segments"]

    def check(name: str, ranges: list[tuple[int, int]], kind: str) -> list[dict]:
        actual = segments(name, kind)
        if [(s["target_timerange"]["start"], s["target_timerange"]["duration"]) for s in actual] != timings(ranges):
            raise ValueError(f"Draft track {name} does not match the approved timeline.")
        return actual

    slots = timeline.slots
    visual_name = "Video nền" if timeline.background_video else "Ảnh và clip"
    if timeline.template_kind == "capcut_ai":
        check(visual_name, [(0, slots[-1].end_frame)], "video")
        if sum(len(track["segments"]) for track in content["tracks"] if track["type"] == "video") != 1:
            raise ValueError("CapCut AI authoring requires only one replaceable source clip.")
    else:
        visual = check(visual_name, [(slot.start_frame, slot.end_frame) for slot in slots], "video")
        if len({segment["material_id"] for segment in visual}) != len(slots):
            raise ValueError("Draft slots must have independently replaceable media.")
        if any(slot_motion_keyframes(slot, timeline.fps) and not segment.get("common_keyframes")
               for slot, segment in zip(slots, visual, strict=True)):
            raise ValueError("Draft is missing editable motion keyframes.")
        transitions = check("Hiệu ứng chuyển cảnh", [
            (s.start_frame, s.start_frame + s.transition_frames)
            for i, s in enumerate(slots) if s.transition_frames and s.transition != "hard_cut"
            and (i or s.transition in TRANSITION_FILLS or s.transition in REVEAL_GRAPHICS)
        ], "video")
        if any(not segment.get("common_keyframes") for segment in transitions):
            raise ValueError("Draft transitions must have editable keyframes.")
    check("Chữ", [(s.start_frame, s.end_frame) for s in slots if s.text_hook_vi.strip()], "text")
    check("Lời bài hát", [(cue.start_frame, cue.end_frame) for cue in timeline.lyrics], "text")
    music = segments("Nhạc", "audio")
    end_us = micros(slots[-1].end_frame)
    if len(music) != 1 or music[0]["target_timerange"]["start"] != 0 or not (
        end_us - micros(1) <= music[0]["target_timerange"]["duration"] <= end_us
    ):
        raise ValueError("Draft music must be one continuous clip covering the timeline within one frame.")


def validate_generated_draft(content: dict, timeline: Timeline, stage: Path, target: Path) -> None:
    _check_tracks(content, timeline)
    materials = content["materials"]
    ids = {item["id"] for group in ("videos", "audios", "texts") for item in materials[group]}
    for track in content["tracks"]:
        if track["type"] in {"video", "audio", "text"} and any(
            segment["material_id"] not in ids for segment in track["segments"]
        ):
            raise ValueError(f"Draft track {track['name']} references missing media.")
    for group in ("videos", "audios"):
        for item in materials[group]:
            source = (stage / Path(item["path"]).relative_to(target)).resolve()
            if not source.is_relative_to(stage.resolve()) or not source.is_file():
                raise ValueError("Draft media must resolve to a file inside the project.")
    if timeline.template_kind == "standard":
        if any(materials.get(group) for group in CATALOG_GROUPS):
            raise ValueError("Standard drafts must use local media and keyframes instead of catalog resources.")
        for item in materials["texts"]:
            styles = json.loads(item["content"]).get("styles", [])
            for font in (style["font"] for style in styles if style.get("font")):
                if font.get("id") or Path(font["path"]).name not in {"Quicksand-Bold.ttf", LYRIC_FONT.name}:
                    raise ValueError("Standard draft captions must use the default or bundled fonts.")
                source = (stage / Path(font["path"]).relative_to(target)).resolve()
                if not source.is_relative_to(stage.resolve()) or not source.is_file():
                    raise ValueError("Draft is missing a bundled caption font.")
    else:
        if len(materials["videos"]) != 1 or materials["videos"][0]["type"] != "photo":
            raise ValueError("CapCut AI authoring requires exactly one imported source photo.")
        if any(materials.get(group) for group in CATALOG_GROUPS):
            raise ValueError("CapCut AI authoring source must be free of unverified catalog resources.")
    quality = {
        "structure": "passed",
        "template_kind": timeline.template_kind,
        "replaceable_media_count": 1 if timeline.template_kind == "capcut_ai" else len(timeline.slots),
        "catalog_resources": "absent",
        "playback_confirmation": PLAYBACK_NAME,
    }
    if timeline.template_kind == "capcut_ai":
        quality["native_ai_regeneration"] = "pending"
        quality["desktop_source_end_frame"] = timeline.slots[-1].end_frame
        quality["final_timeline_end_frame"] = timeline.slots[-1].end_frame
    atomic_text(stage / QUALITY_NAME, json.dumps(quality, indent=2) + "\n")


def record_playback(project: Path, *, second_photo: Path | None = None) -> Path:
    """Record the creator's explicit CapCut UI confirmation separately from the automatic QA."""
    timeline = Timeline.model_validate_json((project / "timeline.json").read_bytes())
    handoff = None
    if timeline.template_kind == "capcut_ai":
        handoff = CapCutAIHandoff.model_validate_json((project / AI_HANDOFF_NAME).read_bytes())
        if not handoff.native_regeneration_verified:
            raise ValueError(
                "Native CapCut AI regeneration is pending. A source-photo draft is not proof of a reusable AI effect."
            )
    # CapCut can save to either timeline name, depending on the installed version.
    drafts = [path for name in ("draft_content.json", "draft_info.json") if (path := project / name).is_file()]
    if not drafts:
        raise ValueError("The project does not contain a CapCut draft.")
    native = max(drafts, key=lambda path: path.stat().st_mtime_ns).read_bytes()
    _check_tracks(json.loads(native), timeline)
    receipt: dict[str, object] = {
        "result": "creator_confirmed_replacement_and_playback",
        "confirmed_at": datetime.now(timezone.utc).isoformat(),
        "draft_content_sha256": sha256(native).hexdigest(),
    }
    if handoff is not None:
        if second_photo is None:
            raise ValueError("AI confirmation needs the visibly different second photo used in CapCut.")
        sample = (project / handoff.sample_photo).resolve()
        if not sample.is_relative_to(project.resolve()):
            raise ValueError("The sample photo must be in the project folder.")
        with Image.open(sample) as before, Image.open(second_photo) as after:
            a, b = (ImageOps.fit(ImageOps.exif_transpose(image).convert("RGB"), (64, 64)) for image in (before, after))
            if sum(ImageStat.Stat(ImageChops.difference(a, b)).mean) / 3 < 5:
                raise ValueError("Use a second photo visibly different from the original sample.")
        with second_photo.open("rb") as photo:
            receipt["second_photo_sha256"] = file_digest(photo, "sha256").hexdigest()
        receipt.update(result="creator_confirmed_native_regeneration",
                       after_start_frame=handoff.after_start_frame, after_end_frame=handoff.after_end_frame)
    elif second_photo is not None:
        raise ValueError("A second-photo file is required only for AI drafts.")
    else:
        receipt["free_export"] = "creator_confirmed"
    path = project / PLAYBACK_NAME
    atomic_text(path, json.dumps(receipt, indent=2) + "\n")
    return path
