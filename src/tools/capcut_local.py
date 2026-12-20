"""Prepare native CapCut Desktop import media for a zero-credit reveal."""

import json
import re
from hashlib import sha256
from math import ceil, isfinite
from pathlib import Path
from shutil import copyfile
from tempfile import mkdtemp
from unicodedata import normalize

import soundfile as sf
from filelock import FileLock
from PIL import Image, ImageOps

from src.tools.asset_builder import _prepare_audio
from src.tools.beat_analyzer import beat_analyzer_node
from src.tools.fcpxml import FCPXML_NAME, write_fcpxml
from src.tools.timeline import Timeline, TimelineSlot

FPS = 30
SIZE = (1080, 1920)
ROOT = Path(__file__).resolve().parents[2]
PORTRAIT_LIBRARY = ROOT / "input" / "portraits"
REVEAL_PLAN = "desktop_plan.json"


def _open_portrait(path: Path) -> Image.Image:
    with Image.open(path) as original:
        return ImageOps.fit(ImageOps.exif_transpose(original).convert("RGB"), SIZE)


def _portrait_digest(path: Path) -> str:
    with _open_portrait(path) as image:
        return sha256(image.tobytes()).hexdigest()


def _prior_inputs(output: Path) -> tuple[set[str], frozenset[str]]:
    photos: set[str] = set()
    videos: set[str] = set()
    for plan in output.glob(f"capcut_local_*/{REVEAL_PLAN}"):
        try:
            saved = json.loads(plan.read_text(encoding="utf-8-sig"))
            digest = saved.get("portrait_digest") or _portrait_digest(plan.parent / "portrait.jpg")
        except (OSError, ValueError, AttributeError):
            continue
        photos.add(digest)
        if (trend := saved.get("trend")) and isinstance(trend, dict) and trend.get("id"):
            videos.add(str(trend["id"]))
    return photos, frozenset(videos)


def auto_local_reveal(
    theme: str,
    output: Path,
    *,
    portrait_library: Path = PORTRAIT_LIBRARY,
    url: str = "",
    hashtags: tuple[str, ...] = (),
) -> Path:
    """Run discovery, 9router briefing, and edit preparation with an unused source portrait."""
    from src.agents import trend_hunter

    theme = " ".join(theme.split())
    if not theme:
        raise ValueError("Enter a theme for the new template.")
    _validate_hashtags(hashtags)
    output.mkdir(parents=True, exist_ok=True)
    history = trend_hunter.PROCESSED_TRENDS_PATH.parent
    history.mkdir(parents=True, exist_ok=True)
    with FileLock(history / "trend_hunter.lock", timeout=0):
        used_portraits, used_videos = _prior_inputs(output)
        portrait = None
        for candidate in sorted(portrait_library.iterdir()) if portrait_library.is_dir() else ():
            if not candidate.is_file() or candidate.suffix.casefold() not in {".jpg", ".jpeg", ".png"}:
                continue
            try:
                if _portrait_digest(candidate) not in used_portraits:
                    portrait = candidate
                    break
            except (OSError, ValueError):
                continue
        if portrait is None:
            raise ValueError(f"No unused JPG or PNG portrait in {portrait_library}. Add a new source portrait.")
        trend = trend_hunter.trend_hunter_node(
            {"custom_idea": theme, "custom_url": url, "forced_archetype": "hook_only"},
            excluded_video_ids=used_videos,
        )
        track = trend["trend_track"]
        profile = "film" if re.search(r"recap|film|kỷ niệm|tổng (kết|lược)|hằng năm|hoài niệm", theme, re.I) else "reveal"
        return prepare_local_reveal(
            portrait, trend["audio_path"], theme, output, hashtags=hashtags, profile=profile,
            trend={"id": track.video_id, "title": track.title, "source": trend.get("trend_source", ""),
                   "url": trend.get("trend_url", ""), "brief": trend.get("trend_context", "")},
        )


def _validate_hashtags(hashtags: tuple[str, ...]) -> None:
    if any(not re.fullmatch(r"#[\w-]+", tag) for tag in hashtags):
        raise ValueError("Separate hashtags with spaces. Use letters, numbers, underscores or hyphens.")
    if len(set(hashtags)) != len(hashtags):
        raise ValueError("Enter each hashtag once.")


def prepare_local_reveal(
    portrait: Path,
    audio: Path,
    theme: str,
    output: Path,
    *,
    background: Path | None = None,
    source_drop: float | None = None,
    hashtags: tuple[str, ...] = (),
    profile: str = "reveal",
    trend: dict[str, str] | None = None,
) -> Path:
    """Create one source photo and a frame-based edit plan spanning the recording."""
    theme = " ".join(theme.split())
    if not theme or audio.suffix.casefold() != ".mp3":
        raise ValueError("Supply a non-empty theme and a source MP3.")
    _validate_hashtags(hashtags)
    if background is not None and (
        not background.is_file() or background.suffix.casefold() not in {".jpg", ".jpeg", ".png", ".mp4", ".mov"}
    ):
        raise ValueError("Background must be an existing JPG, PNG, MP4, or MOV.")
    audio_duration = sf.info(audio).duration
    total_frames = ceil(audio_duration * FPS - 1e-9)
    if total_frames < 10 * FPS:
        raise ValueError("The source must contain at least 10 seconds of audio.")
    if source_drop is None:
        analysis = beat_analyzer_node({"audio_path": audio})
        source_drop = analysis.get("main_drop_timestamp")
        if source_drop is None:
            raise ValueError("No reliable drop was detected. Supply --source-drop in seconds.")
    if not isfinite(source_drop) or not 0 < source_drop < audio_duration:
        raise ValueError("The drop must fall inside the source MP3.")

    reveal = round(source_drop * FPS)
    if not FPS <= reveal <= total_frames - FPS:
        raise ValueError("Choose a drop with at least one second of audio on each side.")

    output.mkdir(parents=True, exist_ok=True)
    directory = Path(mkdtemp(prefix="capcut_local_", dir=output))
    with _open_portrait(portrait) as normalized:
        digest = sha256(normalized.tobytes()).hexdigest()
        normalized.save(directory / "portrait.jpg", quality=95)
    music = _prepare_audio(audio, directory, 0, audio_duration)
    background_name = None
    if background is not None:
        background_name = f"background{background.suffix.lower()}"
        copyfile(background, directory / background_name)

    topic_tag = "".join(char for char in normalize("NFC", theme).casefold() if char.isalnum())[:42]
    tags = ["#capcut", "#template", "#trend", "#bienhinh", "#beatsync", "#capcutvietnam"]
    if topic_tag and f"#{topic_tag}" not in tags:
        tags.append(f"#{topic_tag}")
    metadata = {
        "title": f"{theme} | Biến hình tại điểm rơi",
        "hashtags": list(hashtags) or tags,
    }
    film = profile == "film"
    plan = {
        "status": "PREPARED_FOR_DESKTOP",
        "width": SIZE[0],
        "height": SIZE[1],
        "fps": FPS,
        "max_credits": 0,
        "import_method": "CapCut Desktop > Media > Import",
        "replaceable_photo": "portrait.jpg",
        "portrait_digest": digest,
        "portrait_segments": [{"start_frame": 0, "end_frame": reveal}, {"start_frame": reveal, "end_frame": total_frames}],
        "audio": {"file": music.name, "start_frame": 0, "end_frame": total_frames, "source_start_frame": 0},
        "after": {
            "start_frame": reveal,
            "end_frame": total_frames,
            "optional_background": background_name,
            "effect_track_count": [1, 2],
            "effect_search": ["Vintage Film", "Film Grain", "Light Leak"] if film else ["Comic", "Manga", "Neon"],
            "transition": {"choices": ["Film Burn", "Flash White"] if film else ["Flash White", "Zoom"],
                           "cut_frame": reveal, "duration_frames": 6},
            "scale_keyframes": [{"frame": reveal, "percent": 112}, {"frame": reveal + 8, "percent": 102}],
        },
        "checks_pending": ["desktop_edit", "free_effects", "space_sync"],
        "seo": metadata,
    }
    if trend is not None:
        plan["trend"] = trend
    write_fcpxml(
        directory / FCPXML_NAME,
        Timeline(
            source_start_seconds=0, source_end_seconds=audio_duration,
            audio=music.name, theme=theme, archetype="pure_beat_sync",
            capcut_ai_effect_tip="Use free CapCut timeline effects at the beat drop.",
            strong_beat_frames=[reveal], energy_rise_frames=[], main_drop_frame=reveal,
            slots=[
                TimelineSlot(index=1, image="portrait.jpg", clean_background="portrait.jpg",
                             start_frame=0, end_frame=reveal, transition="hard_cut", transition_frames=0,
                             motion="none", accent="none", text_hook_vi=""),
                TimelineSlot(index=2, image="portrait.jpg", clean_background="portrait.jpg",
                             start_frame=reveal, end_frame=total_frames, transition="film_leak" if film else "flash",
                             transition_frames=6, motion="portrait_float" if film else "beat_pump",
                             accent="main_drop", text_hook_vi=""),
            ],
        ),
    )
    (directory / "publish_metadata.txt").write_text(
        f"{metadata['title']}\n\n{' '.join(metadata['hashtags'])}\n", encoding="utf-8"
    )
    (directory / REVEAL_PLAN).write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return directory
