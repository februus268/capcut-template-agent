"""Archive a completed CapCut build and deliver it with the Telegram Bot API."""

import logging
import os
from datetime import UTC, datetime
from math import isfinite
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, LargeZipFile, ZipFile

import requests
from dotenv import load_dotenv

from src.schemas.state import AgentState, DeliveryUpdate

logger = logging.getLogger(__name__)

TELEGRAM_DOCUMENT_LIMIT = 50 * 1024**2
DEFAULT_TELEGRAM_UPLOAD_TIMEOUT = 300.0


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


def _summary(state: AgentState, slot_count: int) -> str:
    blueprint = state.get("blueprint")
    theme = blueprint.theme if blueprint else state.get("theme", "")
    lines = ["CapCut template ready"]
    if theme.strip():
        lines.append(" ".join(theme.split())[:200])
    if blueprint is not None:
        lines.append(f"Archetype · {blueprint.archetype}")
        tip = " ".join(blueprint.capcut_ai_effect_tip.split())[:500]
        lines.append(f"CapCut AI effect tip · {tip}")

    details = [f"{slot_count} {'slot' if slot_count == 1 else 'slots'}"]
    if slots := state.get("slots"):
        details.append(f"{slots[-1].end_time - slots[0].start_time:.3f} s")
    if (bpm := state.get("bpm")) is not None:
        details.append(f"{bpm:.2f} BPM")
    lines.append(" · ".join(details))
    return "\n".join(lines)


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
    load_dotenv(Path(__file__).resolve().parents[2] / ".env")
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    proxy_url = os.getenv("TELEGRAM_PROXY_URL", "").strip()
    if not token or not chat_id:
        raise ValueError("Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in .env.")
    if archive_path.stat().st_size > TELEGRAM_DOCUMENT_LIMIT:
        raise ValueError("The ZIP exceeds Telegram's 50 MB document upload limit.")
    timeout_setting = os.getenv("TELEGRAM_UPLOAD_TIMEOUT", "").strip()
    try:
        timeout = float(timeout_setting) if timeout_setting else DEFAULT_TELEGRAM_UPLOAD_TIMEOUT
        if not isfinite(timeout) or timeout <= 0:
            raise ValueError
    except ValueError:
        raise ValueError("Set TELEGRAM_UPLOAD_TIMEOUT to a positive number of seconds.") from None

    try:
        with archive_path.open("rb") as document:
            response = requests.post(
                f"https://api.telegram.org/bot{token}/sendDocument",
                data={"chat_id": chat_id, "caption": caption},
                files={"document": (archive_path.name, document, "application/zip")},
                timeout=timeout,
                proxies={"https": proxy_url} if proxy_url else None,
                allow_redirects=False,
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


def packager_delivery_node(state: AgentState) -> DeliveryUpdate:
    """Save a ZIP locally and upload it with a summary as the document caption."""
    asset_dir = state.get("asset_dir")
    images = state.get("slot_image_paths")
    audio = state.get("rendered_audio_path")
    guide = state.get("timeline_guide_path")
    preview = state.get("preview_video_path")
    clean_backgrounds = state.get("clean_background_paths")
    if asset_dir is None or not images or audio is None or guide is None:
        raise ValueError("Packaging requires the asset directory, slot images, audio, and timeline guide.")

    asset_dir = asset_dir.resolve()
    root_files = [*images, audio, guide]
    if preview is not None:
        root_files.append(preview)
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
    try:
        archive_path = _create_archive(output_dir, asset_dir, files)
    except (OSError, LargeZipFile) as exc:
        raise RuntimeError(f"Could not create the ZIP in '{output_dir}': {exc}") from exc
    logger.info("ZIP saved to %s", archive_path)

    try:
        message_id = _send_document(archive_path, _summary(state, len(images)))
    except (OSError, RuntimeError, ValueError) as exc:
        raise RuntimeError(f"ZIP saved to '{archive_path}'. {exc}") from None
    logger.info("Telegram confirmed delivery with message ID %d", message_id)
    return {"archive_path": archive_path, "telegram_message_id": message_id}
