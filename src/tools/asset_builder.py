"""Render CapCut slot images, prepare the audio and write the timeline guide."""

import logging
import os
import time
from base64 import b64decode
from collections.abc import Callable
from contextlib import nullcontext
from functools import partial
from html import escape
from io import BytesIO
from math import isclose
from pathlib import Path
from random import randrange
from shutil import copyfile, rmtree
from tempfile import mkdtemp
from unicodedata import normalize
from urllib.parse import quote

import requests
import soundfile as sf
from dotenv import load_dotenv
from openai import APIStatusError, OpenAI, OpenAIError
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

from src.schemas.state import AgentState, AssetBuildUpdate, BeatSlot, SceneBlueprint, TemplateBlueprint
from src.tools.preview_video import render_preview

logger = logging.getLogger(__name__)

SLOT_SIZE = (1080, 1920)
DEFAULT_OUTPUT_DIR = Path(__file__).resolve().parents[2] / "output"
OVERLAY_FONT_PATH = DEFAULT_OUTPUT_DIR.parent / "assets" / "fonts" / "BeVietnamPro-Bold.ttf"
# Project safe area defined in src/skills/tiktok_safe_zone_typography.md.
TEXT_SAFE_ZONE = (120, 1200, 900, 1500)
TEXT_SAFE_PADDING = 36
TEXT_WIDTH = TEXT_SAFE_ZONE[2] - TEXT_SAFE_ZONE[0] - 2 * TEXT_SAFE_PADDING
TEXT_HEIGHT = TEXT_SAFE_ZONE[3] - TEXT_SAFE_ZONE[1] - 2 * TEXT_SAFE_PADDING
TEXT_MAX_SIZE = 56
TEXT_MIN_SIZE = 48
IMAGE_URL = "https://gen.pollinations.ai/image/"
IMAGE_MODEL = "flux"
IMAGE_TIMEOUT = 90
IMAGE_PAUSE_SECONDS = 4.0
IMAGE_RETRY_DELAYS = (5, 10, 15)
DEFAULT_9ROUTER_IMAGE_MODEL = "cx/gpt-image-2.5"
MAX_IMAGE_BYTES = 12 * 1024**2


def _load_overlay_font() -> ImageFont.FreeTypeFont:
    for name in (str(OVERLAY_FONT_PATH), "segoeuib.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf", "Arial Bold.ttf"):
        try:
            return ImageFont.truetype(name, size=TEXT_MAX_SIZE)
        except OSError:
            continue
    raise RuntimeError("Restore assets/fonts/BeVietnamPro-Bold.ttf or install Segoe UI Bold.")


def _wrap_hook(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont) -> str:
    lines: list[str] = []
    line = ""
    for word in text.split():
        candidate = f"{line} {word}" if line else word
        if line and draw.textlength(candidate, font=font) > TEXT_WIDTH:
            lines.append(line)
            line = word
        else:
            line = candidate
    return "\n".join([*lines, line])


def _create_image_client() -> OpenAI | None:
    api_key = os.getenv("OPENAI_API_KEY", "").strip()
    base_url = os.getenv("OPENAI_BASE_URL", "").strip()
    if not api_key or not base_url:
        logger.warning("9router image credentials are missing. Using Pollinations.")
        return None
    try:
        return OpenAI(api_key=api_key, base_url=base_url, timeout=IMAGE_TIMEOUT, max_retries=0)
    except (OpenAIError, ValueError) as exc:
        logger.warning("Could not configure the 9router image client (%s).", type(exc).__name__)
        return None


def _fit_background(payload: BytesIO) -> Image.Image:
    payload.seek(0)
    with Image.open(payload, formats=("JPEG", "PNG", "WEBP")) as source:
        ImageOps.exif_transpose(source, in_place=True)
        with source.convert("RGB") as rgb:
            return ImageOps.fit(rgb, SLOT_SIZE, method=Image.Resampling.LANCZOS)


def _download_background(
    url: str, params: dict[str, str | int] | None = None, *, api_key: str = "",
) -> Image.Image:
    headers = {"Accept": "image/*"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    with requests.get(
        url, params=params, headers=headers, timeout=IMAGE_TIMEOUT, stream=True
    ) as response, BytesIO() as payload:
        response.raise_for_status()
        for chunk in response.iter_content(chunk_size=64 * 1024):
            if payload.tell() + len(chunk) > MAX_IMAGE_BYTES:
                raise ValueError("Image response is too large.")
            payload.write(chunk)
        return _fit_background(payload)


def _generate_background(client: OpenAI, model: str, prompt: str) -> Image.Image:
    try:
        response = client.images.generate(model=model, prompt=prompt, size="1024x1792")
    except APIStatusError as exc:
        detail = f"{exc.param} {exc.message}".lower()
        if exc.status_code not in (400, 422) or not ("size" in detail or "1024x1792" in detail):
            raise
        time.sleep(IMAGE_PAUSE_SECONDS)
        response = client.images.generate(model=model, prompt=prompt, size="1024x1024")
    if not response.data:
        raise ValueError("The image response is empty.")
    result = response.data[0]
    if result.b64_json:
        if len(result.b64_json) > 4 * ((MAX_IMAGE_BYTES + 2) // 3):
            raise ValueError("Image response is too large.")
        data = b64decode(result.b64_json, validate=True)
        if len(data) > MAX_IMAGE_BYTES:
            raise ValueError("Image response is too large.")
        with BytesIO(data) as payload:
            return _fit_background(payload)
    if result.url:
        return _download_background(result.url)
    raise ValueError("The image response contains neither base64 data nor a URL.")


def _generate_pollinations_background(visual_prompt: str, api_key: str) -> Image.Image:
    prompt = f"{visual_prompt.strip()}\nVertical 9:16 photograph without text or logos."
    url = IMAGE_URL + quote(prompt, safe="")
    params = {
        "width": SLOT_SIZE[0], "height": SLOT_SIZE[1],
        "model": IMAGE_MODEL, "seed": randrange(2**31),
    }
    return _download_background(url, params, api_key=api_key)


def _fetch_background(
    scene: SceneBlueprint, client: OpenAI | None, model: str, pollinations_key: str,
) -> Image.Image:
    providers: dict[str, Callable[[], Image.Image]] = {}
    if client is not None:
        providers["9router"] = partial(_generate_background, client, model, scene.visual_prompt)
    if pollinations_key:
        providers["Pollinations Flux"] = partial(_generate_pollinations_background, scene.visual_prompt, pollinations_key)

    failures: dict[str, str] = {}
    if client is None:
        failures["9router"] = "credentials unavailable"
    if not pollinations_key:
        failures["Pollinations Flux"] = "POLLINATIONS_API_KEY is unset"

    delays = (0, *IMAGE_RETRY_DELAYS)
    for attempt, delay in enumerate(delays, start=1):
        if not providers:
            break
        if delay:
            time.sleep(delay)
        for index, (name, generate) in enumerate(tuple(providers.items())):
            if index:
                time.sleep(IMAGE_PAUSE_SECONDS)
            try:
                background = generate()
            except (OpenAIError, OSError, ValueError, Image.DecompressionBombError) as exc:
                status = None
                if isinstance(exc, APIStatusError):
                    status = exc.status_code
                elif isinstance(exc, requests.HTTPError) and exc.response is not None:
                    status = exc.response.status_code
                reason = f"HTTP {status}" if status is not None else type(exc).__name__
                failures[name] = reason
                logger.warning(
                    "%s failed for slot %d on attempt %d/%d (%s).",
                    name, scene.slot_index, attempt, len(delays), reason,
                )
                if status is not None and 400 <= status < 500 and status not in (408, 409, 425, 429):
                    del providers[name]
            else:
                logger.info("Generated slot %d background via %s.", scene.slot_index, name)
                return background

    details = ", ".join(f"{name}: {reason}" for name, reason in failures.items())
    raise RuntimeError(f"Could not generate an AI background for slot {scene.slot_index} ({details}).")


def _draw_hook(
    image: Image.Image, scene: SceneBlueprint, base_font: ImageFont.FreeTypeFont
) -> None:
    hook = normalize("NFC", scene.text_hook_vi).strip()
    if not hook:
        return
    draw = ImageDraw.Draw(image)
    layouts = []
    for size in range(TEXT_MAX_SIZE, TEXT_MIN_SIZE - 1, -4):
        font = base_font.font_variant(size=size)
        text = _wrap_hook(draw, hook, font)
        spacing = size // 5
        left, top, right, bottom = draw.multiline_textbbox(
            (0, 0), text, font=font, align="center", spacing=spacing
        )
        line_count = text.count("\n") + 1
        if right - left <= TEXT_WIDTH and bottom - top <= TEXT_HEIGHT and line_count <= 3:
            layouts.append((line_count, font, text, spacing, (left, top, right, bottom)))
            if line_count == 1:
                break
    if not layouts:
        raise ValueError(f"The text hook for slot {scene.slot_index} is too long for the overlay.")

    _, font, text, spacing, (left, top, right, bottom) = min(layouts, key=lambda layout: layout[0])
    safe_left, safe_top, safe_right, safe_bottom = TEXT_SAFE_ZONE
    x = (safe_left + safe_right - left - right) / 2
    y = (safe_top + safe_bottom - top - bottom) / 2
    with Image.new("L", image.size) as shadow:
        ImageDraw.Draw(shadow).multiline_text(
            (x, y + 4), text, font=font, fill=200, align="center", spacing=spacing
        )
        with shadow.filter(ImageFilter.GaussianBlur(radius=5)) as blurred:
            image.paste((0, 0, 0), (0, 0, *image.size), blurred)
    draw.multiline_text((x, y), text, font=font, fill="white", align="center", spacing=spacing)


def _render_slot(
    path: Path,
    clean_path: Path,
    scene: SceneBlueprint,
    vignette: Image.Image,
    base_font: ImageFont.FreeTypeFont | None,
    client: OpenAI | None,
    image_model: str,
    pollinations_key: str,
) -> None:
    with _fetch_background(scene, client, image_model, pollinations_key) as image:
        image.paste((0, 0, 0), (0, 0, *image.size), vignette)
        image.save(clean_path, quality=92, optimize=True)
        if base_font is not None:
            _draw_hook(image, scene, base_font)
        image.save(path, optimize=True)


def _prepare_audio(source: Path, asset_dir: Path, start: float, end: float) -> Path:
    with sf.SoundFile(source) as audio:
        sample_rate = audio.samplerate
        first_sample = round(start * sample_rate)
        end_sample = round(end * sample_rate)
        if not 0 <= first_sample < end_sample <= audio.frames:
            raise ValueError("The beat slot range falls outside the source audio.")

        if first_sample != 0 or end_sample != audio.frames:
            audio.seek(first_sample)
            samples = audio.read(end_sample - first_sample, dtype="float32", always_2d=True)
            if len(samples) != end_sample - first_sample:
                raise RuntimeError("The source audio ended before the last beat slot.")
            trimmed = asset_dir / "audio.wav"
            sf.write(trimmed, samples, sample_rate, subtype="PCM_16")
            return trimmed

    original = asset_dir / "audio.mp3"
    copyfile(source, original)
    return original


def _markdown_text(value: str) -> str:
    text = escape(" ".join(value.split()), quote=False)
    return text.translate(str.maketrans({char: f"&#{ord(char)};" for char in "|\\`*_[]"}))


def _write_guide(
    path: Path,
    audio_path: Path,
    slots: list[BeatSlot],
    image_paths: list[Path],
    blueprint: TemplateBlueprint,
) -> None:
    start = slots[0].start_time
    end = slots[-1].end_time
    lines = [
        "# CapCut timeline guide",
        "",
        f"**Theme** — {_markdown_text(blueprint.theme)}",
        f"**Archetype** — `{blueprint.archetype}`",
        f"**CapCut AI effect tip** — {_markdown_text(blueprint.capcut_ai_effect_tip)}",
        "",
        "1. Create a 9:16 project at 1080 × 1920.",
        f"2. Import `{audio_path.name}` and place it at 0.000000 s on the timeline.",
        "3. Import the PNGs. Place each image between the start and end times below.",
        "4. Apply transitions between slots at their listed start times. Add each effect within its slot.",
        "",
        f"The exported audio covers {start:.6f}–{end:.6f} s of the source MP3.",
        "All times in the table are measured from the start of the exported audio.",
        "The Vietnamese hooks are already rendered into the PNGs.",
        "",
        "| Slot | Image | Start (s) | End (s) | Duration (s) | Hook | Transition | Effect |",
        "| ---: | --- | ---: | ---: | ---: | --- | --- | --- |",
    ]
    for slot, image_path, scene in zip(slots, image_paths, blueprint.scenes, strict=True):
        lines.append(
            f"| {slot.index} | `{image_path.name}` | {slot.start_time - start:.6f} | "
            f"{slot.end_time - start:.6f} | {slot.duration:.6f} | "
            f"{_markdown_text(scene.text_hook_vi)} | {_markdown_text(scene.capcut_transition)} | "
            f"{_markdown_text(scene.capcut_effect)} |"
        )

    lines.extend(("", "## Scene directions"))
    for scene in blueprint.scenes:
        lines.extend((
            "",
            f"### Slot {scene.slot_index}",
            "",
            _markdown_text(scene.description),
            "",
            f"**Visual prompt** — {_markdown_text(scene.visual_prompt)}",
        ))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def asset_builder_node(state: AgentState) -> AssetBuildUpdate:
    """Build the assets for a contiguous range of beat slots."""
    slots = state.get("slots")
    blueprint = state.get("blueprint")
    if not slots or blueprint is None:
        raise ValueError("The asset builder requires beat slots and a template blueprint.")
    blueprint = blueprint.with_archetype_pacing()
    if [scene.slot_index for scene in blueprint.scenes] != [slot.index for slot in slots]:
        raise ValueError("Each beat slot must have a corresponding scene in input order.")
    if any(
        right.index != left.index + 1
        or not isclose(left.end_time, right.start_time, rel_tol=0, abs_tol=1e-9)
        for left, right in zip(slots, slots[1:])
    ):
        raise ValueError("Beat slots must be consecutive and contiguous.")

    audio_source = Path(state["audio_path"])
    if audio_source.suffix.lower() != ".mp3":
        raise ValueError(f"Expected an .mp3 file: {audio_source}")
    if not audio_source.is_file():
        raise FileNotFoundError(f"MP3 file not found: {audio_source}")

    output_dir = Path(state.get("output_dir", DEFAULT_OUTPUT_DIR)).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    asset_dir = Path(mkdtemp(dir=output_dir, prefix="capcut_"))
    logger.info("Building %d slot images in %s", len(slots), asset_dir)
    try:
        audio_path = _prepare_audio(
            audio_source, asset_dir, slots[0].start_time, slots[-1].end_time
        )
        width = max(2, len(str(slots[-1].index)))
        image_paths = [asset_dir / f"{slot.index:0{width}d}_slot.png" for slot in slots]
        clean_dir = asset_dir / "clean_bg"
        clean_dir.mkdir()
        clean_paths = [clean_dir / path.with_suffix(".jpg").name for path in image_paths]
        font = _load_overlay_font() if any(scene.text_hook_vi.strip() for scene in blueprint.scenes) else None
        load_dotenv(DEFAULT_OUTPUT_DIR.parent / ".env")
        image_model = os.getenv("OPENAI_IMAGE_MODEL", "").strip() or DEFAULT_9ROUTER_IMAGE_MODEL
        pollinations_key = os.getenv("POLLINATIONS_API_KEY", "").strip()
        with (
            (_create_image_client() or nullcontext()) as image_client,
            Image.radial_gradient("L").resize(SLOT_SIZE).point(
                lambda tone: 36 + 73 * tone // 255
            ) as vignette,
        ):
            for index, (path, clean_path, scene) in enumerate(
                zip(image_paths, clean_paths, blueprint.scenes, strict=True)
            ):
                if index:
                    time.sleep(IMAGE_PAUSE_SECONDS)
                _render_slot(
                    path, clean_path, scene, vignette, font, image_client, image_model, pollinations_key
                )
        logger.info("Rendered %d AI backgrounds.", len(slots))
        guide_path = asset_dir / "timeline_guide.md"
        _write_guide(guide_path, audio_path, slots, image_paths, blueprint)
        preview_path = asset_dir / "preview_video.mp4"
        logger.info("Rendering %s", preview_path.name)
        render_preview(preview_path, image_paths, slots, audio_path, archetype=blueprint.archetype)
    except Exception as exc:
        rmtree(asset_dir, ignore_errors=True)
        raise RuntimeError(f"Could not build assets in '{asset_dir}': {exc}") from exc

    logger.info("Built %d slots with %s and %s", len(slots), audio_path.name, guide_path.name)
    return {
        "asset_dir": asset_dir,
        "slot_image_paths": image_paths,
        "clean_background_paths": clean_paths,
        "preview_video_path": preview_path,
        "rendered_audio_path": audio_path,
        "timeline_guide_path": guide_path,
    }
