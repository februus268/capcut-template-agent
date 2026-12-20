"""Assemble a local CapCut Desktop draft from an edit plan and source media."""

import json
import logging
import os
import re
import shutil
import subprocess
import sys
from copy import deepcopy
from hashlib import file_digest
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep, time_ns
from typing import cast
from uuid import UUID, uuid4
from zipfile import ZipExtFile, ZipFile

from filelock import FileLock
from PIL import Image, ImageColor, ImageDraw, ImageFont

from src.schemas.state import MOTION_ARCHETYPES, TemplateArchetype
from src.tools.capcut_ai import AI_HANDOFF_NAME, CapCutAIHandoff
from src.tools.draft_quality import validate_generated_draft
from src.tools.edit_effects import REVEAL_GRAPHICS, TRANSITION_FILLS, Pose, Transition, reveal_graphic, transition_pose
from src.tools.lyrics import LYRIC_CENTER, LYRIC_COLOR, LYRIC_FONT, lyric_entry_frames, lyric_layout
from src.tools.run_checkpoint import atomic_text
from src.tools.timeline import Timeline, slot_motion_keyframes

logger = logging.getLogger(__name__)
HOOK_FONT = Path(__file__).resolve().parents[2] / "assets" / "fonts" / "Quicksand-Bold.ttf"
HOOK_FONT_LICENSE = HOOK_FONT.with_name("OFL-Quicksand.txt")
MIB = 1024 * 1024


class CapCutIsOpenError(RuntimeError):
    """CapCut must release its project index before a new draft can be registered."""


def style_hook_captions(draft: dict, font_path: Path) -> int:
    """Mirror the preview's hook styling on native, editable text clips."""
    hooks = [
        segment for track in draft["tracks"] if track["type"] == "text" and track.get("name") == "Chữ"
        for segment in track["segments"]
    ]
    materials = {material["id"]: material for material in draft["materials"]["texts"]}
    font = ImageFont.truetype(HOOK_FONT, 56)
    for hook in hooks:
        material = materials[hook["material_id"]]
        content = json.loads(material["content"])
        text = content["text"]
        width = max(font.getlength(line) for line in text.splitlines())
        size = round(min(11.5, 11.5 * 725 / max(1, width)), 2)
        base = deepcopy(content["styles"][0])
        base.update(size=size, bold=True, strokes=[],
                    font={"id": "", "path": font_path.as_posix()})
        words = re.finditer(r"\b[^\W\d_]+\b", text)
        accent = max(words, key=lambda word: len(word[0]), default=None)
        spans = [(0, len(text), "#FFFDF7")] if accent is None else [
            (0, accent.start(), "#FFFDF7"),
            (accent.start(), accent.end(), "#FFD88F"),
            (accent.end(), len(text), "#FFFDF7"),
        ]
        styles = []
        for start, end, color in spans:
            if start < end:
                style = deepcopy(base)
                # Native rich-text ranges count UTF-16 code units.
                style["range"] = [len(text[:i].encode("utf-16-le")) // 2 for i in (start, end)]
                style["fill"] = {
                    "alpha": 1.0, "content": {"render_type": "solid", "solid": {
                        "alpha": 1.0, "color": [value / 255 for value in ImageColor.getrgb(color)],
                    }},
                }
                styles.append(style)
        content["styles"] = styles
        material.update(
            content=json.dumps(content, ensure_ascii=False), type="text", alignment=1,
            font_path=font_path.as_posix(), font_name="Quicksand", font_size=size,
            check_flag=(material.get("check_flag", 7) & ~8) | 16,
            background_style=1, background_color="#141419", background_alpha=0.80,
            background_round_radius=0.32, background_height=0.12, background_width=0.17,
            background_horizontal_offset=0.0, background_vertical_offset=0.0,
        )
        hook["clip"]["transform"].update(x=-0.0556, y=-0.40625)
    return len(hooks)


def register_draft(project: Path) -> bool:
    """Add a generated project to the CapCut home-screen index."""
    project = project.resolve(strict=True)
    root = project.parent
    index = root / "root_meta_info.json"
    if not index.is_file():
        raise FileNotFoundError(f"No CapCut project index at {index}.")
    metadata = json.loads((project / "draft_meta_info.json").read_text(encoding="utf-8"))
    draft_id = str(UUID(metadata["draft_id"])).upper()
    draft_file = project / "draft_content.json"
    if not (project / "timeline.json").is_file() or not draft_file.is_file() or (
        Path(metadata["draft_fold_path"]).resolve() != project
    ):
        raise ValueError("The draft must stay in the folder where it was generated.")
    with FileLock(root / ".capcut-agent-index.lock"):
        original = index.read_text(encoding="utf-8-sig")
        data = json.loads(original)
        entries = data.get("all_draft_store")
        if (not isinstance(entries, list) or any(not isinstance(entry, dict) for entry in entries)
                or Path(data.get("root_path") or "").resolve() != root):
            raise ValueError("Unknown CapCut project index format.")
        if any(entry.get("draft_id") == metadata["draft_id"]
               or Path(entry.get("draft_fold_path") or "").resolve() == project for entry in entries):
            return False
        if _capcut_is_open():
            raise CapCutIsOpenError("Close CapCut, then import the same ZIP again to finish registration.")
        row = {key: metadata[key] for key in (
            "draft_id", "draft_name", "draft_fold_path", "draft_root_path", "draft_cover",
            "draft_type", "draft_new_version", "draft_is_invisible", "tm_draft_create",
            "tm_draft_modified", "tm_draft_removed", "tm_duration",
        )}
        row.update(draft_json_file=draft_file.as_posix(), draft_timeline_materials_size=draft_file.stat().st_size,
                   cloud_draft_sync=False, cloud_draft_cover=False)
        entries.insert(0, row)
        data["draft_ids"] = len(entries)
        atomic_text(root / f".capcut-agent-index-{draft_id}.bak", original)
        atomic_text(index, json.dumps(data, ensure_ascii=False, indent=2))
    return True


def export_draft(
    timeline: Timeline,
    root: Path,
    name: str,
    audio: Path,
    images: dict[int, Path] | None = None,
    *,
    bundle_hash: str | None = None,
    ai_handoff: CapCutAIHandoff | None = None,
    background_video: Path | None = None,
) -> Path:
    try:
        import pycapcut as cc
    except ImportError as exc:
        raise RuntimeError("Install the draft exporter with pip install -r requirements-capcut.txt.") from exc

    if not re.fullmatch(r"[A-Za-z0-9_-]+", name):
        raise ValueError("Invalid CapCut draft name.")
    if bool(timeline.background_video) != bool(background_video):
        raise ValueError("The draft requires the video background named in its timeline.")
    if not timeline.slots or any(
        slot.index != i or slot.start_frame != previous or slot.end_frame <= slot.start_frame
        for i, (slot, previous) in enumerate(
            zip(timeline.slots, [0, *(s.end_frame for s in timeline.slots[:-1])], strict=True), 1
        )
    ):
        raise ValueError("CapCut draft requires consecutive, positive-length slots from frame zero.")
    ai_authoring = timeline.template_kind == "capcut_ai"
    if ai_authoring and (len(timeline.slots) not in {1, 2} or background_video is not None):
        raise ValueError("CapCut AI authoring requires one continuous photo or two planned Before/After scenes.")
    root = root.resolve()
    root.mkdir(parents=True, exist_ok=True)
    target = root / name
    if target.exists():
        raise FileExistsError(f"A draft already exists at {target}.")

    def micros(frame: int) -> int:
        return round(frame * 1_000_000 / timeline.fps)

    def add_pose_keyframes(segment: cc.VideoSegment, frames: list[tuple[int, Pose]]) -> None:
        for field, property_, neutral in (
            ("scale", cc.KeyframeProperty.uniform_scale, 1.0),
            ("x", cc.KeyframeProperty.position_x, 0.0),
            ("y", cc.KeyframeProperty.position_y, 0.0),
            ("angle", cc.KeyframeProperty.rotation, 0.0),
            ("opacity", cc.KeyframeProperty.alpha, 1.0),
        ):
            values = [(offset, getattr(pose, field)) for offset, pose in frames]
            if any(value != neutral for _, value in values):
                for offset, value in values:
                    segment.add_keyframe(property_, offset, value)

    with TemporaryDirectory(dir=root, prefix=".draft-") as temp:
        stage = Path(temp) / name
        project = cc.DraftFolder(temp).create_draft(name, timeline.width, timeline.height, timeline.fps)
        media = stage / "media"
        media.mkdir()
        if audio.suffix.lower() not in {".wav", ".mp3"}:
            raise ValueError("Draft audio must be WAV or MP3.")
        music = media / f"audio{audio.suffix.lower()}"
        shutil.copyfile(audio, music)
        audio_material = cc.AudioMaterial(str(music))
        duration = micros(timeline.slots[-1].end_frame)
        audio_duration = min(duration, audio_material.duration)
        visual_track = "Video nền" if background_video else "Ảnh và clip"
        project.add_track(cc.TrackType.video, visual_track)
        project.add_track(cc.TrackType.audio, "Nhạc")
        project.add_segment(cc.AudioSegment(audio_material, cc.Timerange(0, audio_duration)), "Nhạc")
        if any(slot.text_hook_vi.strip() for slot in timeline.slots):
            from src.tools.asset_builder import _hook_layout, _load_overlay_font

            hook_style = cast(TemplateArchetype, timeline.archetype)
            hook_font = _load_overlay_font(hook_style)
            hook_tracking = int(hook_style == "lyric_vibe")
            project.add_track(cc.TrackType.text, "Chữ")
        has_transitions = not ai_authoring and any(slot.transition != "hard_cut" for slot in timeline.slots)
        if has_transitions:
            project.add_track(cc.TrackType.video, "Hiệu ứng chuyển cảnh", relative_index=1)
        fills: dict[Transition, cc.VideoMaterial] = {}
        if has_transitions:
            for transition, color in TRANSITION_FILLS.items():
                if any(slot.transition == transition for slot in timeline.slots):
                    fill_path = media / f"{transition}.png"
                    with Image.new("RGB", (timeline.width, timeline.height), color) as fill:
                        fill.save(fill_path)
                    fills[transition] = cc.VideoMaterial(str(fill_path))
            for transition in REVEAL_GRAPHICS:
                if any(slot.transition == transition for slot in timeline.slots):
                    graphic_path = media / f"{transition}.png"
                    with reveal_graphic(transition, (timeline.width, timeline.height)) as graphic:
                        graphic.save(graphic_path)
                    fills[transition] = cc.VideoMaterial(str(graphic_path), material_name=transition)

        previous = None
        for slot in timeline.slots:
            if images is not None:
                source = images[slot.index]
                photo = media / f"slot-{slot.index:02d}{source.suffix.lower()}"
                shutil.copyfile(source, photo)
            elif not ai_authoring or slot.index == 1:
                photo = media / f"slot-{slot.index:02d}.jpg"
                with Image.new("RGB", (timeline.width, timeline.height), "#252a33") as placeholder:
                    ImageDraw.Draw(placeholder).text(
                        (timeline.width // 2, timeline.height // 2), f"SLOT {slot.index:02d}",
                        font=ImageFont.load_default(size=72), fill="white", anchor="mm",
                    )
                    placeholder.save(photo, quality=90)
            start = micros(slot.start_frame)
            length = micros(slot.end_frame) - start
            timing = cc.Timerange(start, length)
            # The After artwork is only a reference file for the handoff.
            # Import one replaceable photo for the entire AI authoring project.
            if not ai_authoring or slot.index == 1:
                if background_video is not None:
                    clip_path = media / background_video.name
                    shutil.copyfile(background_video, clip_path)
                    material = cc.VideoMaterial(str(clip_path), material_name="Video nền · thay clip")
                else:
                    material_name = "Ảnh nguồn" if ai_authoring else f"Slot {slot.index:02d}"
                    material = cc.VideoMaterial(str(photo), material_name=material_name)
                if slot.index == 1:
                    with Image.open(photo) as cover:
                        cover.thumbnail((270, 480))
                        cover.convert("RGB").save(stage / "draft_cover.jpg", quality=88)
                if ai_authoring:
                    # Keep the source visible through the whole edit for the Space-to-Mobile handoff.
                    segment = cc.VideoSegment(material, cc.Timerange(0, micros(timeline.slots[-1].end_frame)))
                else:
                    segment = cc.VideoSegment(material, timing)
                    # CapCut interpolates between samples of the shared motion curve.
                    poses = [(micros(slot.start_frame + frame) - start, pose)
                             for frame, pose in slot_motion_keyframes(slot, timeline.fps)]
                    add_pose_keyframes(segment, poses)
                project.add_segment(segment, visual_track)
            if slot.text_hook_vi.strip():
                hook = slot.text_hook_vi.strip()
                if hook_style in MOTION_ARCHETYPES:
                    hook = hook.upper()
                hook_layout = _hook_layout(hook, hook_font, hook_tracking)
                # Older bundles can contain hooks that exceed the current editor's limits.
                if hook_layout is None:
                    wrapped, _, scale = lyric_layout(hook, timeline.width, timeline.height)
                else:
                    wrapped = "\n".join(hook_layout[1])
                    scale = 1.0
                title = cc.TextSegment(
                    wrapped, timing,
                    style=cc.TextStyle(size=8 * scale, bold=True, align=1,
                                       auto_wrapping=False, max_line_width=1.0),
                    clip_settings=cc.ClipSettings(transform_y=-0.40),
                    border=cc.TextBorder(width=12.0, alpha=0.65),
                )
                project.add_segment(title, "Chữ")
            if ai_authoring:
                continue
            overlay_source = fills.get(slot.transition, previous)
            if slot.transition != "hard_cut" and slot.transition_frames and overlay_source is not None:
                overlay_length = micros(slot.start_frame + slot.transition_frames) - start
                overlay = cc.VideoSegment(overlay_source, cc.Timerange(start, overlay_length))
                if timeline.directed_effects:
                    frames = [(micros(slot.start_frame + frame) - start,
                               transition_pose(slot.transition, frame, slot.transition_frames))
                              for frame in range(slot.transition_frames)]
                    add_pose_keyframes(overlay, frames)
                else:
                    opacity = 0.88 if slot.transition == "flash" else 0.83
                    overlay.add_keyframe(cc.KeyframeProperty.alpha, 0, opacity)
                    overlay.add_keyframe(cc.KeyframeProperty.alpha, overlay_length - 1, 0.0)
                project.add_segment(overlay, "Hiệu ứng chuyển cảnh")
            previous = material

        if timeline.lyrics:
            project.add_track(cc.TrackType.text, "Lời bài hát")
            lyric_x, lyric_y = LYRIC_CENTER[0] * 2 - 1, 1 - LYRIC_CENTER[1] * 2
            lyric_color = tuple(value / 255 for value in ImageColor.getrgb(LYRIC_COLOR))
            for cue in timeline.lyrics:
                start = micros(cue.start_frame)
                duration_us = micros(cue.end_frame) - start
                text, _, scale = lyric_layout(cue.text, timeline.width, timeline.height)
                lyric = cc.TextSegment(
                    text, cc.Timerange(start, duration_us),
                    style=cc.TextStyle(size=round(10 * scale, 2), align=1, bold=True, italic=True,
                                       color=lyric_color, auto_wrapping=False, max_line_width=1.0),
                    clip_settings=cc.ClipSettings(transform_x=lyric_x, transform_y=lyric_y),
                    shadow=cc.TextShadow(alpha=0.85, diffuse=32.0, distance=3.0),
                )
                if entry_frames := lyric_entry_frames(cue.end_frame - cue.start_frame):
                    entry_us = micros(cue.start_frame + entry_frames) - start
                    lyric.add_keyframe(cc.KeyframeProperty.alpha, 0, 0.82)
                    lyric.add_keyframe(cc.KeyframeProperty.alpha, entry_us, 1.0)
                    lyric.add_keyframe(cc.KeyframeProperty.position_y, 0, lyric_y - 0.01)
                    lyric.add_keyframe(cc.KeyframeProperty.position_y, entry_us, lyric_y)
                project.add_segment(lyric, "Lời bài hát")

        project.save()
        content_file = stage / "draft_content.json"
        content = json.loads(content_file.read_text(encoding="utf-8"))
        content["id"] = str(uuid4()).upper()
        if (timeline.archetype == "hook_only" and HOOK_FONT.is_file()
                and any(slot.text_hook_vi.strip() for slot in timeline.slots)):
            relative_font = Path("media") / HOOK_FONT.name
            shutil.copyfile(HOOK_FONT, stage / relative_font)
            if HOOK_FONT_LICENSE.is_file():
                shutil.copyfile(HOOK_FONT_LICENSE, media / HOOK_FONT_LICENSE.name)
            style_hook_captions(content, target / relative_font)
        if timeline.lyrics and LYRIC_FONT.is_file():
            relative_font = Path("media") / LYRIC_FONT.name
            shutil.copyfile(LYRIC_FONT, stage / relative_font)
            license_file = LYRIC_FONT.with_name("OFL-Lora.txt")
            if license_file.is_file():
                shutil.copyfile(license_file, media / license_file.name)
            font_path = (target / relative_font).as_posix()
            lyric_ids = {
                segment["material_id"] for track in content["tracks"] if track.get("name") == "Lời bài hát"
                for segment in track["segments"]
            }
            for material in content["materials"]["texts"]:
                if material["id"] not in lyric_ids:
                    continue
                native = json.loads(material["content"])
                style = native["styles"][0]
                style.update(font={"id": "", "path": font_path},
                             range=[0, len(native["text"].encode("utf-16-le")) // 2])
                material.update(content=json.dumps(native, ensure_ascii=False), font_path=font_path, font_name="Lora")
        for group in ("videos", "audios"):
            for material in content["materials"][group]:
                rel = Path(material["path"]).relative_to(stage)
                material["path"] = (target / rel).as_posix()
        validate_generated_draft(content, timeline, stage, target)
        content_file.write_text(json.dumps(content, ensure_ascii=False), encoding="utf-8")
        # CapCut versions also use draft_info.json as their timeline filename.
        shutil.copyfile(content_file, stage / "draft_info.json")
        metadata_file = stage / "draft_meta_info.json"
        metadata = json.loads(metadata_file.read_text(encoding="utf-8"))
        now = time_ns() // 1000
        fallback_name = name.removesuffix("-Free") if name.startswith("CapCut-") else name
        display_name = (" ".join(timeline.theme.split())[:72] or fallback_name) if bundle_hash else fallback_name
        if ai_authoring and bundle_hash:
            suffix = " · Ảnh nguồn AI"
            display_name = display_name[:72 - len(suffix)] + suffix
        metadata.update(draft_id=str(uuid4()).upper(), draft_name=display_name, draft_fold_path=target.as_posix(),
                        draft_root_path=root.as_posix(), draft_cover=(target / "draft_cover.jpg").as_posix(),
                        tm_draft_create=now, tm_draft_modified=now, tm_duration=duration)
        metadata_file.write_text(json.dumps(metadata, ensure_ascii=False), encoding="utf-8")
        (stage / "timeline.json").write_text(timeline.model_dump_json(indent=2), encoding="utf-8")
        if ai_handoff is not None and images is not None:
            before, after = timeline.slots[0], timeline.slots[-1]
            demo_after_image = (f"media/slot-{after.index:02d}{images[after.index].suffix.lower()}"
                                if ai_handoff.demo_after_image is not None else None)
            draft_handoff = ai_handoff.model_copy(update={
                "sample_photo": f"media/slot-{before.index:02d}{images[before.index].suffix.lower()}",
                "demo_after_image": demo_after_image,
                "audio": f"media/{music.name}",
                "native_regeneration_verified": False,
            })
            (stage / AI_HANDOFF_NAME).write_text(draft_handoff.model_dump_json(indent=2) + "\n", encoding="utf-8")
        if bundle_hash:
            (stage / "bundle.sha256").write_text(bundle_hash + "\n", encoding="ascii")
        stage.rename(target)
    if bundle_hash is None and (root / "root_meta_info.json").is_file():
        try:
            register_draft(target)
        except (OSError, RuntimeError, ValueError, KeyError, subprocess.SubprocessError) as exc:
            logger.warning('Draft saved. Register it with --register-draft "%s" (%s).', target, exc)
    return target


def _bundle_entry(archive: ZipFile, name: str, maximum: int) -> ZipExtFile:
    entry = archive.getinfo(name)
    if not 0 < entry.file_size <= maximum:
        raise ValueError(f"Invalid size for ZIP entry {name}.")
    return archive.open(entry)


def _bundle_timeline(archive: ZipFile) -> Timeline:
    with _bundle_entry(archive, "timeline.json", MIB) as manifest:
        timeline = Timeline.model_validate_json(manifest.read())
    if "template_kind" not in timeline.model_fields_set and AI_HANDOFF_NAME in archive.namelist():
        return timeline.model_copy(update={"template_kind": "capcut_ai"})
    return timeline


def _draft_name(key: str, timeline: Timeline) -> str:
    # Legacy imports can still contain catalog filters or two independent AI slots.
    suffix = "-Free" if timeline.template_kind == "standard" else "-AI-Authoring"
    return f"CapCut-{key}{suffix}"


def draft_from_bundle(bundle: Path, root: Path, *, bundle_hash: str | None = None) -> Path:
    """Read the clean images, AI authoring handoff and edit plan from a ZIP."""
    with ZipFile(bundle) as archive, TemporaryDirectory() as temp:
        folder = Path(temp)
        timeline = _bundle_timeline(archive)
        if not re.fullmatch(r"audio\.(wav|mp3)", timeline.audio):
            raise ValueError("The bundle timeline does not name a valid audio asset.")
        audio = folder / timeline.audio
        with _bundle_entry(archive, timeline.audio, 32 * MIB) as zipped, audio.open("wb") as destination:
            shutil.copyfileobj(zipped, destination)
        images: dict[int, Path] = {}
        for slot in timeline.slots:
            if not re.fullmatch(r"clean_bg/\d+_slot\.(jpg|png)", slot.clean_background):
                raise ValueError(f"Slot {slot.index} does not name a clean background.")
            destination = folder / Path(slot.clean_background).name
            with _bundle_entry(archive, slot.clean_background, 16 * MIB) as zipped, destination.open("wb") as image:
                shutil.copyfileobj(zipped, image)
            images[slot.index] = destination
        background_video = None
        if timeline.background_video:
            background_video = folder / timeline.background_video
            with _bundle_entry(archive, timeline.background_video, 32 * MIB) as zipped, background_video.open("wb") as video:
                shutil.copyfileobj(zipped, video)
        stem = re.sub(r"[^A-Za-z0-9_-]", "-", bundle.stem)
        name = _draft_name(bundle_hash[:16] if bundle_hash else stem, timeline)
        ai_handoff = None
        if timeline.template_kind == "capcut_ai" and AI_HANDOFF_NAME in archive.namelist():
            with _bundle_entry(archive, AI_HANDOFF_NAME, MIB) as specification:
                ai_handoff = CapCutAIHandoff.model_validate_json(specification.read())
        return export_draft(timeline, root, name, audio, images, bundle_hash=bundle_hash, ai_handoff=ai_handoff,
                            background_video=background_video)


def default_draft_root() -> Path:
    local = os.getenv("LOCALAPPDATA")
    if not local:
        raise ValueError("Pass --draft-root with the CapCut Desktop drafts directory.")
    return Path(local) / "CapCut" / "User Data" / "Projects" / "com.lveditor.draft"


def _capcut_is_open() -> bool:
    if sys.platform != "win32":
        return False
    powershell = shutil.which("pwsh") or str(
        Path(os.environ.get("SystemRoot", "C:/Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    )
    processes = subprocess.run(
        [powershell, "-NoProfile", "-NonInteractive", "-Command",
         "[bool](Get-Process -Name CapCut -ErrorAction SilentlyContinue)"],
        capture_output=True, text=True, check=True, timeout=15,
    )
    return processes.stdout.strip().casefold() == "true"


def _open_capcut() -> None:
    local = os.getenv("LOCALAPPDATA")
    if sys.platform != "win32" or not local or _capcut_is_open():
        return
    installation = Path(local) / "CapCut"
    launcher = installation / "CapCut.exe"
    if launcher.is_file():
        subprocess.Popen([str(launcher)], cwd=installation)
        return
    apps = installation / "Apps"
    releases = sorted(
        (folder for folder in apps.glob("*") if re.fullmatch(r"\d+(\.\d+)+", folder.name)
         and (folder / "CapCut.exe").is_file()),
        key=lambda folder: tuple(map(int, folder.name.split("."))), reverse=True,
    )
    if not releases:
        logger.info("Open CapCut Desktop to find the draft under Projects.")
        return
    subprocess.Popen([str(releases[0] / "CapCut.exe")], cwd=releases[0])


def import_capcut_bundle(bundle: Path, root: Path, *, launch: bool = True) -> tuple[Path, bool]:
    """Import a Telegram ZIP once and register it without rebuilding on retry."""
    root = root.resolve()
    if not (root / "root_meta_info.json").is_file():
        raise FileNotFoundError(f"CapCut's project index was not found in {root}. Use --draft-root for a custom location.")
    with bundle.open("rb") as source:
        bundle_hash = file_digest(source, "sha256").hexdigest()
    with ZipFile(bundle) as archive:
        draft = root / _draft_name(bundle_hash[:16], _bundle_timeline(archive))
    with FileLock(root / ".capcut-agent-import.lock"):
        if draft.exists():
            if (draft / "bundle.sha256").read_text(encoding="ascii").strip() != bundle_hash:
                raise FileExistsError(f"An unrelated project already exists at {draft}.")
        else:
            draft = draft_from_bundle(bundle, root, bundle_hash=bundle_hash)
        try:
            register_draft(draft)
        except CapCutIsOpenError as exc:
            logger.warning("%s", exc)
            return draft, False
    try:
        if launch:
            _open_capcut()
    except (OSError, subprocess.SubprocessError) as exc:
        logger.warning("Draft registered. Open CapCut Desktop manually (%s).", exc)
    return draft, True


def open_delivered_bundle(bundle: Path) -> Path:
    """Register the exact Telegram ZIP and open its editor on the Windows desktop."""
    from src.tools.capcut_desktop import CapCutDesktop

    root = default_draft_root().resolve()
    installation = Path(os.environ["LOCALAPPDATA"]) / "CapCut"
    logger.info("Opening the delivered bundle in CapCut Desktop.")
    with FileLock(root / ".capcut-agent-desktop.lock", timeout=0):
        desktop = CapCutDesktop(installation)
        if _capcut_is_open():
            desktop.close()
            deadline = monotonic() + 12
            while _capcut_is_open():
                if monotonic() > deadline:
                    raise CapCutIsOpenError("Close CapCut completely and resume this run to register the draft.")
                sleep(0.5)
        draft, registered = import_capcut_bundle(bundle, root)
        if not registered:
            raise CapCutIsOpenError(f"Draft saved at '{draft}'. Close CapCut and resume to finish registration.")
        title = json.loads((draft / "draft_meta_info.json").read_text(encoding="utf-8-sig"))["draft_name"]
        if not desktop.open_project(draft, title):
            raise RuntimeError(f'Draft registered. Open "{title}" under CapCut Desktop > Projects.')
    return draft
