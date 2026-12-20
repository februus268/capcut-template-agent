"""Archive a completed CapCut build and deliver it with the Telegram Bot API."""

import logging
import json
import os
import re
from filecmp import cmp
from datetime import UTC, datetime
from io import BytesIO
from math import isfinite
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, LargeZipFile, ZipFile

import requests
from dotenv import load_dotenv
from filelock import FileLock
from PIL import Image

from src.schemas.state import AgentState, DeliveryUpdate
from src.tools.run_checkpoint import DeliveryRecord, delivery_complete, read_delivery, save_delivery
from src.tools.fcpxml import FCPXML_NAME
from src.tools.capcut_ai import AI_HANDOFF_NAME, CapCutAIHandoff
from src.tools.lyrics import LYRICS_NAME
from src.tools.timeline import LYRIC_BACKGROUND_NAME

logger = logging.getLogger(__name__)

TELEGRAM_DOCUMENT_LIMIT = 50 * 1024**2
TELEGRAM_COMPACT_THRESHOLD = 20 * 1024**2
TELEGRAM_CAPTION_LIMIT = 1024
DEFAULT_TELEGRAM_UPLOAD_TIMEOUT = 300.0
DEFAULT_KEEP_LATEST_BUNDLES = 3
INPUT_DIR = Path(__file__).resolve().parents[2] / "input"
BUNDLE_ARCHIVE_NAME = re.compile(r"capcut_\d{8}T\d{12}Z_[a-z0-9_]+\.zip")
RENDER_DIRECTORY_NAME = re.compile(r"capcut_[a-z0-9_]{8}")


def _create_archive(output_dir: Path, asset_dir: Path, files: list[Path]) -> Path:
    if len(set(files)) != len(files):
        raise ValueError("The assets must have distinct paths for the ZIP archive.")

    output_dir.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    with TemporaryDirectory(dir=output_dir, prefix=".package_") as staging:
        staging_dir = Path(staging)
        suffix = staging_dir.name.removeprefix(".package_")
        name = f"capcut_{timestamp}_{suffix}.zip"
        temporary_archive = staging_dir / name
        with ZipFile(temporary_archive, mode="w", compression=ZIP_DEFLATED) as archive:
            for path in files:
                archive.write(path, arcname=path.relative_to(asset_dir).as_posix())
        return temporary_archive.replace(output_dir / name)


def _fit_caption_text(text: str, limit: int) -> str:
    if limit <= 0:
        return ""
    encoded = text.encode("utf-16-le")
    if len(encoded) <= 2 * limit:
        return text
    return encoded[:2 * (limit - 1)].decode("utf-16-le", errors="ignore").rstrip() + "…"


def _summary(state: AgentState, slot_count: int) -> str:
    blueprint = state.get("blueprint")
    theme = blueprint.theme if blueprint else state.get("theme", "")
    native_ai = state.get("template_kind") == "capcut_ai"
    lines = ["Mẫu AI CapCut · Nhập ZIP → Space → dán prompt trên Mobile" if native_ai else "CapCut template ready"]
    if blueprint is not None:
        if blueprint.seo_titles:
            lines.extend(("", "Tiêu đề CapCut gợi ý", *blueprint.seo_titles))
        if blueprint.seo_hashtags:
            lines.extend(("", "Hashtag gợi ý", " ".join(blueprint.seo_hashtags)))
        lines.append(f"Archetype · {blueprint.archetype}")

    media_label = f"{slot_count} {'slot' if slot_count == 1 else 'slots'}"
    if native_ai:
        media_label = ("1 ảnh nguồn · prompt Hiệu ứng AI · nhạc riêng" if slot_count == 1
                       else "1 ảnh nguồn trong draft · kế hoạch Before/After")
    elif state.get("lyric_background_source"):
        media_label = "1 video nền thay được · lời tách lớp"
    details = [media_label]
    if slots := state.get("slots"):
        details.append(f"{slots[-1].end_time - slots[0].start_time:.3f} s")
    if (bpm := state.get("bpm")) is not None:
        details.append(f"{bpm:.2f} BPM")
    if source := state.get("trend_source"):
        details.append(_fit_caption_text(" ".join(source.split()), 48))
    lines.append(" · ".join(details))
    caption = "\n".join(lines)
    # Reserve caption space for the SEO suggestions before trimming optional copy.
    tip = blueprint.capcut_ai_effect_tip if blueprint is not None else ""
    for label, value, maximum in (("Chủ đề", theme, 200), ("Gợi ý CapCut", tip, 500)):
        value = " ".join(value.split())
        if value:
            prefix = f"\n{label} · "
            available = TELEGRAM_CAPTION_LIMIT - len((caption + prefix).encode("utf-16-le")) // 2
            fitted = _fit_caption_text(value, min(maximum, available - (64 if label == "Chủ đề" and tip else 0)))
            if fitted:
                caption += prefix + fitted
    return caption


def _ai_delivery_text(caption: str, handoff: CapCutAIHandoff) -> tuple[str, str | None]:
    mode = "Video từ 1 ảnh" if handoff.media_kind == "video" else "Hiệu ứng ảnh từ 1 ảnh"
    notes = f"{mode} · Model gợi ý {handoff.suggested_models[0]} · 9:16"
    if handoff.media_kind == "video":
        notes += f"\nMốc After {handoff.after_start_frame / handoff.fps:.2f}s từ đầu draft"
    prompt = f"{notes}\n\n{handoff.prompt}"
    text = f"{caption}\n\n{prompt}"
    if len(text.encode("utf-16-le")) <= 2 * TELEGRAM_CAPTION_LIMIT:
        return text, None
    tail = "\n\nPrompt đầy đủ trong tin trả lời ZIP và capcut_ai_handoff.json."
    return _fit_caption_text(caption, TELEGRAM_CAPTION_LIMIT - len(tail)) + tail, prompt


def _create_compact_archive(full: Path, files: list[Path], asset_dir: Path) -> Path:
    compact = full.with_name(f"{full.stem}_telegram.zip")
    with TemporaryDirectory(dir=full.parent, prefix=".package-") as temp:
        staged = Path(temp) / compact.name
        with ZipFile(staged, mode="w", compression=ZIP_DEFLATED) as archive:
            for path in files:
                name = path.relative_to(asset_dir).as_posix()
                if name.endswith("_slot.png"):
                    jpg = Path(temp) / path.with_suffix(".jpg").name
                    with Image.open(path) as image, image.convert("RGB") as rgb:
                        rgb.save(jpg, quality=91, optimize=True, subsampling=0)
                    archive.write(jpg, arcname=name.removesuffix(".png") + ".jpg")
                elif name == "timeline.json":
                    timeline = json.loads(path.read_text(encoding="utf-8"))
                    for slot in timeline["slots"]:
                        slot["image"] = slot["image"].removesuffix(".png") + ".jpg"
                    archive.writestr(name, json.dumps(timeline, ensure_ascii=False, indent=2))
                elif name == "timeline_guide.md":
                    guide = path.read_text(encoding="utf-8")
                    archive.writestr(name, re.sub(r"(?<=_slot)\.png(?=`)", ".jpg", guide))
                elif name == FCPXML_NAME:
                    xml = path.read_text(encoding="utf-8")
                    archive.writestr(name, re.sub(r'(?<=_slot)\.png(?=")', ".jpg", xml))
                else:
                    archive.write(path, arcname=name)
        return staged.replace(compact)


def _request_error_details(error: requests.RequestException) -> str:
    details = [type(error).__name__]
    current: BaseException = error
    seen = {id(current)}
    while True:
        cause = getattr(current, "reason", None) or current.__cause__ or current.__context__
        if not isinstance(cause, BaseException) or id(cause) in seen:
            break
        seen.add(id(cause))
        current = cause
        details.append(type(current).__name__)
        for name, label in (("winerror", "Windows error"), ("errno", "errno")):
            code = getattr(current, name, None)
            if isinstance(code, int):
                details[-1] += f", {label} {code}"
                break
    return " → ".join(details)


def _send_document(archive_path: Path, caption: str) -> int:
    if archive_path.stat().st_size > TELEGRAM_DOCUMENT_LIMIT:
        raise ValueError("The ZIP exceeds Telegram's 50 MB document upload limit.")
    with archive_path.open("rb") as document:
        return _telegram_request("sendDocument", {"caption": caption},
                                 files={"document": (archive_path.name, document, "application/zip")})


def _send_ai_prompt(prompt: str, document_message_id: int) -> int:
    reply = {"reply_parameters": json.dumps({"message_id": document_message_id})}
    if len(prompt.encode("utf-16-le")) <= 2 * 4096:
        return _telegram_request("sendMessage", {**reply, "text": prompt})
    with BytesIO(prompt.encode("utf-8")) as document:
        return _telegram_request("sendDocument", {**reply, "caption": "Prompt đầy đủ cho CapCut Mobile"},
                                 files={"document": ("capcut_ai_prompt.txt", document, "text/plain")})


def _telegram_request(method: str, data: dict, **kwargs) -> int:
    load_dotenv(Path(__file__).resolve().parents[2] / ".env")
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    proxy_url = os.getenv("TELEGRAM_PROXY_URL", "").strip()
    if not token or not chat_id:
        raise ValueError("Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in .env.")
    timeout_setting = os.getenv("TELEGRAM_UPLOAD_TIMEOUT", "").strip()
    try:
        timeout = float(timeout_setting) if timeout_setting else DEFAULT_TELEGRAM_UPLOAD_TIMEOUT
        if not isfinite(timeout) or timeout <= 0:
            raise ValueError
    except ValueError:
        raise ValueError("Set TELEGRAM_UPLOAD_TIMEOUT to a positive number of seconds.") from None

    try:
        response = requests.post(
            f"https://api.telegram.org/bot{token}/{method}",
            data={**data, "chat_id": chat_id},
            timeout=timeout,
            proxies={"https": proxy_url} if proxy_url else None,
            allow_redirects=False,
            **kwargs,
        )
    except requests.RequestException as exc:
        # Raw exception text may contain the bot token or proxy credentials.
        details = _request_error_details(exc)
        route = "configured Telegram proxy" if proxy_url else "default network route"
        raise RuntimeError(f"Telegram upload failed via the {route} ({details}).") from None

    try:
        payload = response.json()
    except ValueError:
        payload = None
    if not isinstance(payload, dict):
        raise RuntimeError(f"Telegram returned an invalid response (HTTP {response.status_code}).")
    if not response.ok or payload.get("ok") is not True:
        description = payload.get("description")
        detail = description.replace(token, "[redacted]") if isinstance(description, str) else ""
        message = f"Telegram rejected the upload (HTTP {response.status_code})."
        raise RuntimeError(f"{message} {detail}".rstrip())

    result = payload.get("result")
    message_id = result.get("message_id") if isinstance(result, dict) else None
    if type(message_id) is not int:
        raise RuntimeError("Telegram returned an invalid or missing message ID.")
    return message_id


def _retention_count() -> int:
    setting = os.getenv("KEEP_LATEST_BUNDLES", str(DEFAULT_KEEP_LATEST_BUNDLES)).strip()
    try:
        count = int(setting)
        if count >= 0:
            return count
    except ValueError:
        pass
    raise ValueError("Set KEEP_LATEST_BUNDLES to a non-negative integer.")


def _remove_local_file(path: Path) -> int:
    try:
        if not path.is_file() or path.resolve() != path:
            return 0
        size = path.stat().st_size
        path.unlink()
        return size
    except OSError as exc:
        logger.warning("Could not clean up %s (%s).", path, exc)
        return 0


def _cleanup_delivered_bundle(
    state: AgentState, output_dir: Path, asset_dir: Path, files: list[Path], keep: int,
) -> None:
    freed_bytes = 0
    if (
        asset_dir.parent == output_dir
        and RENDER_DIRECTORY_NAME.fullmatch(asset_dir.name)
        and Path(state["asset_dir"]).absolute() == asset_dir
    ):
        freed_bytes += sum(_remove_local_file(path) for path in files)
        for directory in (asset_dir / "clean_bg", asset_dir):
            try:
                if directory.is_dir() and directory.resolve() == directory:
                    directory.rmdir()
            except OSError as exc:
                logger.warning("Could not remove render directory %s (%s).", directory, exc)

    try:
        pending: set[str] = set()
        for directory in (output_dir / ".runs").glob("*/"):
            record = read_delivery(directory)
            if record and not delivery_complete(record):
                pending.update((record["archive"], record["upload"]))
        archives = sorted(
            (path for path in output_dir.glob("capcut_*.zip")
             if BUNDLE_ARCHIVE_NAME.fullmatch(path.name) and path.is_file() and path.resolve() == path
             and path.name not in pending and not path.stem.endswith("_telegram")),
            reverse=True,
        )
        freed_bytes += sum(_remove_local_file(path) for path in archives[keep:])
    except (OSError, ValueError) as exc:
        logger.warning("Could not rotate ZIPs in %s (%s).", output_dir, exc)

    working_audio = INPUT_DIR / "trending_auto.mp3"
    original = Path(state.get("working_audio_path", state.get("audio_path", ""))).absolute()
    snapshot = Path(state.get("audio_path", ""))
    if (state.get("trend_track") is not None and original == working_audio
            and working_audio.is_file() and snapshot.is_file()):
        try:
            if cmp(working_audio, snapshot, shallow=False):
                freed_bytes += sum(_remove_local_file(path) for path in INPUT_DIR.glob("trending_auto.*"))
        except OSError as exc:
            logger.warning("Could not list temporary trend audio (%s).", exc)
    logger.info("Post-delivery cleanup freed %.2f MB.", freed_bytes / 1_000_000)


def _deliver_archive(
    record: DeliveryRecord, output_dir: Path, run_dir: Path | None,
) -> int:
    archive_path = output_dir / record["upload"]
    suggestion = f' Resume with --resume "{run_dir}".' if run_dir else ""
    if record["message_id"] is None:
        try:
            message_id = _send_document(archive_path, record["caption"])
        except (OSError, RuntimeError, ValueError) as exc:
            raise RuntimeError(f"ZIP saved to '{archive_path}'. {exc}{suggestion}") from None
        record["message_id"] = message_id
        if run_dir:
            try:
                save_delivery(run_dir, record)
            except OSError as exc:
                raise RuntimeError(
                    f"Telegram confirmed message {message_id}, but the delivery receipt could not be saved. "
                    "Check the delivered message before retrying the upload."
                ) from exc
        logger.info("Telegram confirmed delivery with message ID %d", message_id)
    message_id = record["message_id"]
    prompt = record.get("ai_prompt_reply")
    if not prompt or record.get("ai_prompt_message_id") is not None:
        return message_id
    try:
        record["ai_prompt_message_id"] = _send_ai_prompt(prompt, message_id)
    except (OSError, RuntimeError, ValueError) as exc:
        raise RuntimeError(f"Telegram received the ZIP (#{message_id}). Could not send the AI prompt. {exc}{suggestion}") from None
    if run_dir:
        save_delivery(run_dir, record)
    return message_id


def _stage_capcut_upload(state: AgentState, upload_path: Path) -> Path | None:
    """Preserve the exact upload across Telegram cleanup and ZIP rotation."""
    run_dir = state.get("run_dir")
    if not state.get("open_capcut_after_delivery") or run_dir is None:
        return None
    handoff = run_dir / upload_path.name
    if handoff.is_file():
        return handoff
    if not upload_path.is_file():
        return None
    with TemporaryDirectory(dir=run_dir, prefix=".capcut-import-") as temp:
        candidate = Path(temp) / handoff.name
        copyfile(upload_path, candidate)
        return candidate.replace(handoff)


def resend_zip(path: Path) -> int:
    path = path.resolve(strict=True)
    with ZipFile(path) as archive:
        if not archive.namelist() or archive.testzip() is not None:
            raise ValueError("The ZIP is empty or corrupted.")
        if AI_HANDOFF_NAME in archive.namelist():
            handoff = CapCutAIHandoff.model_validate_json(archive.read(AI_HANDOFF_NAME))
            caption, prompt = _ai_delivery_text("Mẫu AI CapCut · Nhập ZIP → Space → dán prompt trên Mobile", handoff)
            message_id = _send_document(path, caption)
            if prompt:
                _send_ai_prompt(prompt, message_id)
            return message_id
    return _send_document(path, "CapCut template bundle")


def packager_delivery_node(state: AgentState) -> DeliveryUpdate:
    """Save a ZIP locally and upload it with a summary as the document caption."""
    asset_dir = state.get("asset_dir")
    images = state.get("slot_image_paths")
    audio = state.get("rendered_audio_path")
    guide = state.get("timeline_guide_path")
    preview = state.get("preview_video_path")
    clean_backgrounds = state.get("clean_background_paths")
    manifest = state.get("timeline_manifest_path")
    if asset_dir is None or not images or audio is None or guide is None:
        raise ValueError("Packaging requires the asset directory, slot images, audio, and timeline guide.")

    asset_dir = asset_dir.resolve()
    root_files = [*images, audio, guide]
    if preview is not None:
        root_files.append(preview)
    if manifest is not None:
        root_files.append(manifest)
    if fcpxml := state.get("fcpxml_path"):
        root_files.append(fcpxml)
    if state.get("template_kind") == "capcut_ai":
        root_files.append(asset_dir / AI_HANDOFF_NAME)
    if state.get("lyric_cues"):
        root_files.append(asset_dir / LYRICS_NAME)
    if state.get("lyric_background_source"):
        root_files.append(asset_dir / LYRIC_BACKGROUND_NAME)
    files = [path.resolve(strict=True) for path in root_files]
    if any(path.parent != asset_dir or not path.is_file() for path in files):
        raise ValueError("Every packaged file must be a file in the asset directory.")
    if preview is not None or clean_backgrounds is not None:
        if preview is None or not clean_backgrounds or len(clean_backgrounds) != len(images):
            raise ValueError("Packaging requires the preview and one clean background per slot.")
        backgrounds = [path.resolve(strict=True) for path in clean_backgrounds]
        if any(path.parent != asset_dir / "clean_bg" or not path.is_file() for path in backgrounds):
            raise ValueError("Clean backgrounds must be files in the clean_bg directory.")
        files.extend(backgrounds)
    output_dir = Path(state.get("output_dir", asset_dir.parent)).resolve()
    load_dotenv(Path(__file__).resolve().parents[2] / ".env")
    keep = _retention_count()
    output_dir.mkdir(parents=True, exist_ok=True)
    # A concurrent delivery must finish before another run can rotate its ZIP.
    with FileLock(output_dir / ".delivery.lock"):
        run_dir = state.get("run_dir")
        try:
            archive_path = _create_archive(output_dir, asset_dir, files)
        except (OSError, LargeZipFile) as exc:
            raise RuntimeError(f"Could not create the ZIP in '{output_dir}': {exc}") from exc
        logger.info("ZIP saved to %s", archive_path)
        upload_path = archive_path
        if archive_path.stat().st_size > TELEGRAM_COMPACT_THRESHOLD:
            upload_path = _create_compact_archive(archive_path, files, asset_dir)
            logger.info("Prepared compact Telegram ZIP at %s", upload_path)
        record: DeliveryRecord = {
            "archive": archive_path.name, "upload": upload_path.name,
            "caption": _summary(state, len(images)), "message_id": None,
        }
        if state.get("template_kind") == "capcut_ai":
            spec = CapCutAIHandoff.model_validate_json((asset_dir / AI_HANDOFF_NAME).read_bytes())
            record["caption"], prompt = _ai_delivery_text(record["caption"], spec)
            if prompt:
                record["ai_prompt_reply"] = prompt
        if run_dir:
            save_delivery(run_dir, record)
        handoff = _stage_capcut_upload(state, upload_path)
        message_id = _deliver_archive(record, output_dir, run_dir)
        if upload_path != archive_path:
            _remove_local_file(upload_path)
        _cleanup_delivered_bundle(state, output_dir, asset_dir, files, keep)
        return {"archive_path": archive_path if archive_path.is_file() else None,
                "telegram_message_id": message_id, "capcut_import_zip": handoff}


def resume_delivery(state: AgentState, record: DeliveryRecord) -> DeliveryUpdate:
    output_dir = Path(state["output_dir"])
    asset_dir = state["asset_dir"]
    run_dir = state["run_dir"]
    archive_path = output_dir / record["archive"]
    upload_path = output_dir / record["upload"]
    # A retained archive might already have been rotated after a confirmed upload.
    with FileLock(output_dir / ".delivery.lock"):
        keep = _retention_count()
        handoff = _stage_capcut_upload(state, upload_path)
        message_id = _deliver_archive(record, output_dir, run_dir)
        if upload_path != archive_path:
            _remove_local_file(upload_path)
        files = [asset_dir / name for name in (
            "audio.mp3", "audio.wav", "preview_video.mp4", "timeline_guide.md", "timeline.json", FCPXML_NAME,
            AI_HANDOFF_NAME, LYRICS_NAME, LYRIC_BACKGROUND_NAME,
        )]
        files.extend(path for path in asset_dir.glob("*_slot.png") if re.fullmatch(r"\d+_slot\.png", path.name))
        files.extend(path for path in (asset_dir / "clean_bg").glob("*_slot.jpg")
                     if re.fullmatch(r"\d+_slot\.jpg", path.name))
        _cleanup_delivered_bundle(state, output_dir, asset_dir, files, keep)
    return {"archive_path": archive_path if archive_path.is_file() else None,
            "telegram_message_id": message_id, "capcut_import_zip": handoff}
