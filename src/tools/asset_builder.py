"""Render CapCut slot images, prepare the audio and write the timeline guide."""

import logging
import os
import re
import time
from base64 import b64decode, b64encode
from collections.abc import Callable
from contextlib import nullcontext
from functools import partial
from html import escape
from io import BytesIO
from math import ceil, floor, isclose
from pathlib import Path
from random import randrange
from shutil import copyfile, rmtree
from subprocess import CalledProcessError, TimeoutExpired, run
from tempfile import TemporaryDirectory, mkdtemp
from unicodedata import combining, normalize
from urllib.parse import quote

import numpy as np
import requests
import soundfile as sf
from dotenv import load_dotenv
from imageio_ffmpeg import get_ffmpeg_exe
from openai import APIStatusError, OpenAI, OpenAIError
from openai.types import ImagesResponse
from PIL import Image, ImageColor, ImageDraw, ImageFilter, ImageFont, ImageOps

from src.schemas.state import (
    MOTION_ARCHETYPES, AgentState, AssetBuildUpdate, BeatSlot, SceneBlueprint, TemplateArchetype, TemplateBlueprint,
)
from src.tools.audio_excerpt import fade_excerpt_edges
from src.tools.capcut_ai import AI_HANDOFF_NAME, choose_capcut_ai_media, choose_capcut_ai_model, write_ai_handoff
from src.tools.lyrics import LYRICS_NAME, write_lyrics_srt
from src.tools.preview_video import render_preview
from src.tools.timeline import FPS, LYRIC_BACKGROUND_NAME, Timeline, build_timeline
from src.tools.visual_quality import check_image, image_signature, review_composition

logger = logging.getLogger(__name__)

SLOT_SIZE = (1080, 1920)
DEFAULT_OUTPUT_DIR = Path(__file__).resolve().parents[2] / "output"
FONT_DIR = DEFAULT_OUTPUT_DIR.parent / "assets" / "fonts"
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
DEFAULT_GEMINI_IMAGE_MODEL = "gemini-3.1-flash-image"
GEMINI_MODELS_URL = "https://generativelanguage.googleapis.com/v1beta/models"
MAX_IMAGE_BYTES = 12 * 1024**2
FONT_OPTIONS = {
    "hook_only": ("Quicksand-Bold.ttf", "Quicksand[wght].ttf", "segoeuib.ttf", "arialbd.ttf"),
    "lyric_vibe": ("Lora-BoldItalic.ttf", "Lora-Italic[wght].ttf", "georgiai.ttf", "DejaVuSerif-Italic.ttf"),
}
MODERN_FONT_OPTIONS = ("BeVietnamPro-Bold.ttf", "segoeuib.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf")
BACKDROP_COLOR = (20, 20, 25)
HookLayout = tuple[
    ImageFont.FreeTypeFont, list[str], list[tuple[int, int, int, int]], list[int], int, int, int
]
BackgroundGenerator = Callable[[str, Path | None], Image.Image]


def _load_overlay_font(archetype: TemplateArchetype = "hook_only") -> ImageFont.FreeTypeFont:
    candidates = FONT_OPTIONS.get(archetype, MODERN_FONT_OPTIONS)
    for name in dict.fromkeys((*candidates, *MODERN_FONT_OPTIONS, "Arial Bold.ttf")):
        try:
            path = FONT_DIR / name
            font = ImageFont.truetype(path if path.is_file() else name, size=TEXT_MAX_SIZE)
            if "[wght]" in name:
                font.set_variation_by_axes([700])
            return font
        except OSError:
            continue
    raise RuntimeError("Restore assets/fonts/BeVietnamPro-Bold.ttf or install Segoe UI Bold.")


def _wrap_hook(text: str, font: ImageFont.FreeTypeFont, tracking: int, max_width: int) -> list[str]:
    lines: list[str] = []
    line = ""
    for word in text.split():
        candidate = f"{line} {word}" if line else word
        if line and font.getlength(candidate) + tracking * (len(candidate) - 1) > max_width:
            lines.append(line)
            line = word
        else:
            line = candidate
    return [*lines, line]


def _create_image_client() -> OpenAI | None:
    api_key = os.getenv("OPENAI_API_KEY", "").strip()
    base_url = os.getenv("OPENAI_BASE_URL", "").strip()
    if not api_key or not base_url:
        logger.warning("9router image credentials are missing. Trying configured image fallbacks.")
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


def _generate_gemini_background(prompt: str, reference: Path | None, *, api_key: str, model: str) -> Image.Image:
    if not re.fullmatch(r"gemini-[a-z0-9]+(?:[.-][a-z0-9]+)*", model):
        raise ValueError("GEMINI_IMAGE_MODEL must be a Gemini image model ID.")
    parts: list[dict[str, str | dict[str, str]]] = [{"text": prompt}]
    if reference is not None:
        with reference.open("rb") as source:
            data = source.read(MAX_IMAGE_BYTES + 1)
        if len(data) > MAX_IMAGE_BYTES:
            raise ValueError("The Gemini reference image is too large.")
        parts[0]["text"] = "Preserve the subject's identity, pose and framing in the reference image. " + prompt
        parts.append({"inlineData": {"mimeType": "image/jpeg", "data": b64encode(data).decode("ascii")}})
    with requests.post(
        f"{GEMINI_MODELS_URL}/{model}:generateContent",
        headers={"x-goog-api-key": api_key},
        json={"contents": [{"parts": parts}], "generationConfig": {
            "responseModalities": ["IMAGE"], "imageConfig": {"aspectRatio": "9:16"},
        }},
        timeout=IMAGE_TIMEOUT,
        allow_redirects=False,
    ) as response:
        response.raise_for_status()
        result = response.json()
    if not isinstance(result, dict):
        raise ValueError("Gemini returned an invalid image response.")
    for candidate in result.get("candidates", []):
        for part in candidate.get("content", {}).get("parts", []):
            image = part.get("inlineData")
            if part.get("thought") or not isinstance(image, dict):
                continue
            if image.get("mimeType") not in {"image/png", "image/jpeg", "image/webp"}:
                continue
            encoded = image.get("data")
            if not isinstance(encoded, str) or len(encoded) > 4 * ((MAX_IMAGE_BYTES + 2) // 3):
                raise ValueError("Gemini returned invalid or oversized image data.")
            data = b64decode(encoded, validate=True)
            if len(data) > MAX_IMAGE_BYTES:
                raise ValueError("Gemini returned an oversized image.")
            with BytesIO(data) as payload:
                return _fit_background(payload)
    raise ValueError("Gemini returned no final image.")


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


def _generate_background(client: OpenAI, model: str, prompt: str, reference: Path | None = None) -> Image.Image:
    if reference is not None:
        with reference.open("rb") as source:
            response = client.images.edit(
                model=model, image=source, prompt=(
                    "Preserve the original subject's identity, pose and framing. " + prompt
                ),
            )
        return _decode_image_response(response)
    try:
        response = client.images.generate(model=model, prompt=prompt, size="1024x1792")
    except APIStatusError as exc:
        detail = f"{exc.param} {exc.message}".lower()
        if exc.status_code not in (400, 422) or not ("size" in detail or "1024x1792" in detail):
            raise
        time.sleep(IMAGE_PAUSE_SECONDS)
        response = client.images.generate(model=model, prompt=prompt, size="1024x1024")
    return _decode_image_response(response)


def _decode_image_response(response: ImagesResponse) -> Image.Image:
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

def _generate_cloudflare_background(prompt: str, reference: Path | None, *, account_id: str, api_token: str) -> Image.Image:
    if not re.fullmatch(r"[0-9a-fA-F]{32}", account_id):
        raise ValueError("Invalid Cloudflare account ID.")
    fields = {"prompt": (None, prompt), "width": (None, "576"), "height": (None, "1024")}
    if reference is not None:
        with reference.open("rb") as source:
            data = source.read(MAX_IMAGE_BYTES + 1)
        if len(data) > MAX_IMAGE_BYTES:
            raise ValueError("The Cloudflare reference image is too large.")
        fields["input_image_0"] = ("reference", data, "application/octet-stream")
        fields["prompt"] = (None, "Preserve the subject's identity, pose and framing in image 0. " + prompt)
    url = f"https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/run/@cf/black-forest-labs/flux-2-klein-4b"
    with requests.post(url, headers={"Authorization": f"Bearer {api_token}"}, files=fields, timeout=IMAGE_TIMEOUT, allow_redirects=False) as response:
        response.raise_for_status()
        result = response.json()
    if not isinstance(result, dict) or not isinstance(result.get("result"), dict):
        raise ValueError("Cloudflare returned an invalid image response.")
    encoded = result["result"].get("image")
    if not isinstance(encoded, str) or not encoded or len(encoded) > 4 * ((MAX_IMAGE_BYTES + 2) // 3):
        raise ValueError("Cloudflare returned an invalid or oversized image.")
    payload = b64decode(encoded, validate=True)
    if len(payload) > MAX_IMAGE_BYTES:
        raise ValueError("The Cloudflare image is too large.")
    return _fit_background(BytesIO(payload))

def _fetch_background(
    scene: SceneBlueprint, client: OpenAI | None, model: str, pollinations_key: str,
    *, look: str, reference: Path | None, validate: Callable[[Image.Image], None],
    gemini: BackgroundGenerator | None = None,
    gemini_router_model: str = "",
) -> Image.Image:
    prompt = (f"{scene.visual_prompt.strip()}\nVertical 9:16 photograph, without text, logos or watermarks."
              f"\nShared visual direction: {look}")
    providers: dict[str, Callable[[], Image.Image]] = {}
    account_id = os.getenv("CLOUDFLARE_ACCOUNT_ID", "").strip()
    api_token = os.getenv("CLOUDFLARE_API_TOKEN", "").strip()
    if account_id and api_token:
        if reference:
            providers["Cloudflare reference edit"] = partial(_generate_cloudflare_background, prompt, reference, account_id=account_id, api_token=api_token)
        providers["Cloudflare"] = partial(_generate_cloudflare_background, prompt, None, account_id=account_id, api_token=api_token)

    if client is not None:
        if reference:
            providers["9router reference edit"] = partial(_generate_background, client, model, prompt, reference)
        providers["9router"] = partial(_generate_background, client, model, prompt)
    if gemini_router_model:
        if client is not None:
            providers["Gemini via 9router"] = partial(_generate_background, client, gemini_router_model, prompt)
    elif gemini is not None:
        providers["Gemini"] = partial(gemini, prompt, reference)
    if pollinations_key:
        providers["Pollinations Flux"] = partial(_generate_pollinations_background, prompt, pollinations_key)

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
                try:
                    validate(background)
                except (OSError, ValueError):
                    background.close()
                    raise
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


def _hook_layout(hook: str, base_font: ImageFont.FreeTypeFont, tracking: int) -> HookLayout | None:
    layouts: list[HookLayout] = []
    # Tracked lyric lines leave extra room for the soft halo.
    extra_margin = 40 if tracking else 0
    max_width, max_height = TEXT_WIDTH - extra_margin, TEXT_HEIGHT - extra_margin
    for size in range(TEXT_MAX_SIZE, TEXT_MIN_SIZE - 1, -4):
        font = base_font.font_variant(size=size)
        if "[wght]" in str(base_font.path):
            font.set_variation_by_axes([700])
        lines = _wrap_hook(hook, font, tracking, max_width)
        bounds = [font.getbbox(line, anchor="ls") for line in lines]
        widths = [right - left + tracking * (len(line) - 1)
                  for line, (left, _, right, _) in zip(lines, bounds, strict=True)]
        step = round(size * 1.28)
        top = min(i * step + bbox[1] for i, bbox in enumerate(bounds))
        bottom = max(i * step + bbox[3] for i, bbox in enumerate(bounds))
        if max(widths) <= max_width and bottom - top <= max_height and len(lines) <= 3:
            layouts.append((font, lines, bounds, widths, step, top, bottom))
            if len(lines) == 1:
                break
    if not layouts:
        return None
    return min(layouts, key=lambda layout: len(layout[1]))


def _luminance(colors: np.ndarray) -> np.ndarray:
    srgb = colors / 255.0
    linear = np.where(srgb <= 0.04045, srgb / 12.92, ((srgb + 0.055) / 1.055) ** 2.4)
    return linear @ np.array((0.2126, 0.7152, 0.0722))


def _draw_hook_panel(
    image: Image.Image, bounds: tuple[int, int, int, int], opacity: float, *, frosted: bool,
) -> None:
    left, top, right, bottom = bounds
    box = (left - 26, top - 14, right + 26, bottom + 14)
    width, height = box[2] - box[0], box[3] - box[1]
    frame = (0, 0, width - 1, height - 1)
    with Image.new("L", (width, height)) as mask:
        draw = ImageDraw.Draw(mask)
        if frosted:
            draw.rounded_rectangle(frame, radius=24, fill=255)
            with image.crop(box) as crop, crop.filter(ImageFilter.GaussianBlur(12)) as soft, \
                    Image.new("RGB", crop.size, BACKDROP_COLOR) as dark, Image.blend(soft, dark, opacity) as tint:
                image.paste(tint, box, mask)
            with Image.new("RGBA", (width, height)) as border:
                ImageDraw.Draw(border).rounded_rectangle(frame, radius=24, outline=(255, 255, 255, 64))
                image.paste(border, box, border)
        else:
            draw.polygon(((16, 0), (width - 1, 0), (width - 17, height - 1), (0, height - 1)),
                         fill=round(255 * opacity))
            image.paste(BACKDROP_COLOR, box, mask)


def _draw_spaced_line(
    draw: ImageDraw.ImageDraw, position: tuple[float, float], line: str, font: ImageFont.FreeTypeFont,
    fill: str | int, tracking: int,
) -> None:
    if not tracking:
        draw.text(position, line, font=font, fill=fill, anchor="ls")
        return

    x, y = position
    starts = [i for i, char in enumerate(line) if not combining(char)]
    for index, (start, end) in enumerate(zip(starts, [*starts[1:], len(line)])):
        offset = font.getlength(line[:start]) + index * tracking
        draw.text((x + offset, y), line[start:end], font=font, fill=fill, anchor="ls")


def _draw_hook(
    image: Image.Image, scene: SceneBlueprint, base_font: ImageFont.FreeTypeFont,
    archetype: TemplateArchetype = "hook_only",
) -> None:
    hook = normalize("NFC", scene.text_hook_vi).strip()
    if not hook:
        return
    lifestyle = archetype == "hook_only"
    lyric = archetype == "lyric_vibe"
    action = archetype in MOTION_ARCHETYPES
    hook = hook.upper() if action else hook
    tracking = 1 if lyric else 0
    layout = _hook_layout(hook, base_font, tracking)
    if layout is None:
        raise ValueError(f"The text hook for slot {scene.slot_index} is too long for the overlay.")

    font, lines, bounds, widths, step, top, bottom = layout
    safe_left, safe_top, safe_right, safe_bottom = TEXT_SAFE_ZONE
    cx = (safe_left + safe_right) / 2
    cy = (safe_top + safe_bottom) / 2
    y = cy - (top + bottom) / 2
    half_width = max(widths) / 2
    box = (floor(cx - half_width), floor(y + top), ceil(cx + half_width), ceil(y + bottom))
    positions = [(cx - width / 2 - bbox[0], y + i * step)
                 for i, (width, bbox) in enumerate(zip(widths, bounds, strict=True))]
    with image.crop(box) as region:
        luminance = _luminance(np.asarray(region, dtype=float))
    brightness, peak = float(luminance.mean()), float(luminance.max())
    if lifestyle:
        # The blur can sample light pixels outside the glyph bounds.
        with image.crop((box[0] - 26, box[1] - 14, box[2] + 26, box[3] + 14)) as region:
            peak = float(_luminance(np.asarray(region, dtype=float)).max())
    text_color = "#FFFDF7" if lifestyle else "#F0F4FF" if lyric else "#FFE600" if action else "#FFFFFF"
    accent = "#FFD88F" if brightness < 0.26 else "#FFBEA3"
    colors = (text_color, accent) if lifestyle else (text_color,)
    text_luma = float(_luminance(np.array([ImageColor.getrgb(color) for color in colors])).min())
    ceiling = (text_luma + 0.05) / 4.5 - 0.05
    dark_luma = float(_luminance(np.array([BACKDROP_COLOR])).item())
    minimum_opacity = (peak - ceiling) / (peak - dark_luma) if peak > ceiling else 0.0

    if lifestyle or action:
        base_opacity = 0.45 if lifestyle else 0.62
        opacity = max(base_opacity + brightness * 0.1, minimum_opacity)
        _draw_hook_panel(image, box, opacity, frosted=lifestyle)
    elif minimum_opacity:
        # Feather darkening around the glyphs to keep the photo visible between lines.
        left, top, right, bottom = box
        halo_box = (left - 32, top - 32, right + 32, bottom + 32)
        halo_left, halo_top, halo_right, halo_bottom = halo_box
        with Image.new("L", (halo_right - halo_left, halo_bottom - halo_top)) as glyphs:
            glyph_draw = ImageDraw.Draw(glyphs)
            for line, (x, baseline) in zip(lines, positions, strict=True):
                _draw_spaced_line(glyph_draw, (x - halo_left, baseline - halo_top), line, font, 255, tracking)
            strength = min(1.0, minimum_opacity + 0.06)
            with glyphs.filter(ImageFilter.MaxFilter(25)) as expanded, \
                    expanded.filter(ImageFilter.GaussianBlur(7)) as softened, \
                    softened.point(lambda value: round(value * strength)) as halo:
                image.paste(BACKDROP_COLOR, halo_box, halo)

    if not lifestyle:
        with Image.new("L", image.size) as shadow:
            shadow_draw = ImageDraw.Draw(shadow)
            for line, (x, baseline) in zip(lines, positions, strict=True):
                _draw_spaced_line(shadow_draw, (x, baseline + 5), line, font,
                                  min(255, round(170 + 85 * brightness)), tracking)
            with shadow.filter(ImageFilter.GaussianBlur(9 if lyric else 5)) as blurred:
                image.paste((0, 0, 0), (0, 0, *image.size), blurred)

    accent_word = max(re.findall(r"\b[^\W\d_]+\b", hook), key=len, default="") if lifestyle else ""
    draw = ImageDraw.Draw(image)
    for line, position in zip(lines, positions, strict=True):
        _draw_spaced_line(draw, position, line, font, text_color, tracking)
        if accent_word and (match := re.search(rf"\b{re.escape(accent_word)}\b", line)):
            x, baseline = position
            draw.text((x + font.getlength(line[:match.start()]), baseline), accent_word,
                      font=font, fill=accent, anchor="ls")
            accent_word = ""


def _render_slot(
    path: Path,
    clean_path: Path,
    scene: SceneBlueprint,
    vignette: Image.Image,
    base_font: ImageFont.FreeTypeFont | None,
    client: OpenAI | None,
    image_model: str,
    pollinations_key: str,
    archetype: TemplateArchetype,
    *, look: str, reference: Path | None, validate: Callable[[Image.Image], None],
    gemini: BackgroundGenerator | None = None,
    gemini_router_model: str = "",
) -> None:
    with _fetch_background(scene, client, image_model, pollinations_key,
                           look=look, reference=reference, validate=validate, gemini=gemini,
                           gemini_router_model=gemini_router_model) as image:
        with TemporaryDirectory(dir=path.parent, prefix=".slot-") as temp:
            staged = Path(temp)
            image.paste((0, 0, 0), (0, 0, *image.size), vignette)
            image.save(staged / clean_path.name, quality=92, optimize=True)
            if base_font is not None:
                _draw_hook(image, scene, base_font, archetype)
            image.save(staged / path.name, optimize=True)
            path.unlink(missing_ok=True)
            (staged / clean_path.name).replace(clean_path)
            (staged / path.name).replace(path)


def _valid_slot(path: Path, clean_path: Path) -> bool:
    try:
        for image_path, kind in ((path, "PNG"), (clean_path, "JPEG")):
            with Image.open(image_path, formats=(kind,)) as image:
                if image.size != SLOT_SIZE:
                    return False
                image.load()
    except (OSError, ValueError):
        return False
    return True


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
            fade_excerpt_edges(samples, sample_rate)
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
    timeline: Timeline,
    blueprint: TemplateBlueprint,
) -> None:
    lines = ["# Hướng dẫn ráp template CapCut", ""]
    if timeline.seo_titles or timeline.seo_hashtags:
        lines.extend(("## SEO khi đăng trên CapCut", ""))
        if timeline.seo_titles:
            lines.extend(("**Tiêu đề gợi ý**", ""))
            lines.extend(f"{index}. {_markdown_text(title)}" for index, title in enumerate(timeline.seo_titles, 1))
            lines.append("")
        if timeline.seo_hashtags:
            lines.extend(("**Hashtag gợi ý**", "", f"`{' '.join(timeline.seo_hashtags)}`", ""))
        lines.extend(("## Thông tin dựng", ""))
    selection = timeline.edit_selection
    selected_profile = (f"**Phương án dựng** — `{selection.profile}`",) if selection else ()
    lines.extend((
        f"**Chủ đề** — {_markdown_text(timeline.theme)}",
        f"**Archetype** — `{timeline.archetype}`",
        f"**Gợi ý CapCut** — {_markdown_text(timeline.capcut_ai_effect_tip)}",
        *selected_profile,
        "",
        "1. Tạo dự án dọc 9:16, 1080 × 1920, 30 fps.",
        f"2. Đặt `{timeline.audio}` ở frame 0. Dùng các mốc frame dưới đây để canh ảnh.",
        "3. Dùng ảnh slot có chữ sẵn, hoặc lấy ảnh trong `clean_bg/` và thêm chữ từ cột Hook.",
        "4. Giữ nguyên mốc cắt. Với Dissolve, Whip và Zoom Match, dùng hình trước trên lớp phụ. "
        "Với Flash hoặc Dip, dùng một lớp trắng hoặc đen rồi giảm độ mờ theo số frame ghi ở bảng.",
        "5. Nếu dựng bằng Final Cut Pro, giải nén cả gói và nhập `timeline.fcpxml` để giữ nhịp cắt và keyframe chuyển động.",
        "",
        f"Đoạn nhạc gốc: {timeline.source_start_seconds:.3f}–{timeline.source_end_seconds:.3f} giây.",
        "Mốc frame tính từ đầu đoạn xuất. Frame kết thúc là mốc bắt đầu của slot kế tiếp.",
        "",
        "| Slot | Ảnh | Frame đầu | Frame kết thúc | Bắt đầu (s) | Thời lượng (s) | Hook | Chuyển cảnh | Chuyển động |",
        "| ---: | --- | ---: | ---: | ---: | ---: | --- | --- | --- |",
    ))
    labels = {"hard_cut": "Cắt thẳng", "dissolve": "Dissolve", "flash": "Flash trắng",
              "dip_to_black": "Dip đen", "whip_left": "Whip trái", "whip_right": "Whip phải",
              "zoom_match": "Zoom Match", "pull_match": "Thu khung nối cảnh",
              "roll_reveal": "Xoay hé lộ", "push_up": "Đẩy khung lên",
              "prism_reveal": "Vệt sáng xanh tím", "shutter_reveal": "Quét sáng kiểu màn trập",
              "film_leak": "Ánh phim hổ phách", "reveal_push": "Tiến khung 100–106%",
              "reveal_float": "Nâng khung nhẹ", "reveal_settle": "Thu khung 103,5–100%",
              "none": "Giữ khung", "slow_zoom": "Zoom nhẹ 100–105%", "punch_in": "Punch-in",
              "drift_left": "Trôi trái", "drift_right": "Trôi phải", "tilt_pulse": "Nghiêng theo nhịp",
              "beat_pump": "Beat-pump 122% → 102% trong 0,25 giây",
              "pull_back": "Thu zoom", "snap_pan": "Lắc ngang theo nhịp", "lift": "Nâng khung"}
    for slot in timeline.slots:
        transition = labels.get(slot.transition, slot.transition)
        motion = labels.get(slot.motion, slot.motion)
        if slot.beat_motion_frames:
            moments = ", ".join(f"{(slot.start_frame + point) / timeline.fps:.2f}s"
                                for point in slot.beat_motion_frames)
            motion += f" · Nhấn beat tại {moments}"
        if slot.transition == "flash" and slot.motion == "beat_pump":
            transition += " 0,08 giây"
        lines.append(
            f"| {slot.index} | `{slot.image}` | {slot.start_frame} | {slot.end_frame} | "
            f"{slot.start_frame / timeline.fps:.3f} | {(slot.end_frame - slot.start_frame) / timeline.fps:.3f} | "
            f"{_markdown_text(slot.text_hook_vi)} | {transition} ({slot.transition_frames} frame) | "
            f"{motion} |"
        )

    lines.extend(("", "## Gợi ý hình ảnh"))
    for scene in blueprint.scenes:
        lines.extend((
            "",
            f"### Slot {scene.slot_index}",
            "",
            _markdown_text(scene.description),
            "",
            f"**Prompt ảnh** — {_markdown_text(scene.visual_prompt)}",
        ))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def prepare_lyric_background(source: Path, asset_dir: Path, frames: int) -> Path:
    """Normalize an uploaded clip into one silent, replaceable video file."""
    if source.suffix.lower() not in {".mp4", ".mov"} or not source.is_file():
        raise ValueError("Chọn một video nền MP4 hoặc MOV.")
    destination = asset_dir / LYRIC_BACKGROUND_NAME
    if destination.is_file():
        return destination
    with TemporaryDirectory(dir=asset_dir, prefix=".lyric-video-") as temp:
        staged = Path(temp) / destination.name
        try:
            run([get_ffmpeg_exe(), "-nostdin", "-v", "error", "-stream_loop", "-1", "-i", str(source),
                 "-map", "0:V:0", "-an", "-vf",
                 f"fps={FPS},scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,setsar=1",
                 "-frames:v", str(frames), "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "veryfast",
                 "-crf", "23", "-maxrate", "3M", "-bufsize", "6M", "-movflags", "+faststart", str(staged)],
                check=True, timeout=240, capture_output=True)
        except (CalledProcessError, TimeoutExpired) as exc:
            raise ValueError("Không thể đọc hoặc chuẩn hóa video nền. Hãy chọn một MP4 hoặc MOV phát được.") from exc
        staged.replace(destination)
    return destination


def asset_builder_node(state: AgentState) -> AssetBuildUpdate:
    """Build the assets for a contiguous range of beat slots."""
    from src.tools.fcpxml import FCPXML_NAME, write_fcpxml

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
    asset_dir = state.get("asset_dir") or Path(mkdtemp(dir=output_dir, prefix="capcut_"))
    asset_dir.mkdir(parents=True, exist_ok=True)
    logger.info("Building assets for %d slots in %s", len(slots), asset_dir)
    try:
        audio_path = _prepare_audio(
            audio_source, asset_dir, slots[0].start_time, slots[-1].end_time
        )
        width = max(2, len(str(slots[-1].index)))
        image_paths = [asset_dir / f"{slot.index:0{width}d}_slot.png" for slot in slots]
        clean_dir = asset_dir / "clean_bg"
        clean_dir.mkdir(exist_ok=True)
        clean_paths = [clean_dir / path.with_suffix(".jpg").name for path in image_paths]
        ai_media = choose_capcut_ai_media(state) if state.get("template_kind") == "capcut_ai" else None
        full_clip_image_effect = ai_media == "image" and len(slots) == 1
        timeline = build_timeline(slots, blueprint, audio_path.name, state)
        lyric_source = state.get("lyric_background_source")
        if lyric_source is not None:
            background = prepare_lyric_background(lyric_source, asset_dir, timeline.slots[-1].end_frame)
            from moviepy import VideoFileClip

            with VideoFileClip(str(background), audio=False) as clip:
                with Image.fromarray(clip.get_frame(min(1.0, clip.duration / 2))) as frame:
                    frame.save(image_paths[0])
                    frame.save(clean_paths[0], quality=91)
        font = (_load_overlay_font(blueprint.archetype)
                if any(scene.text_hook_vi.strip() for scene in blueprint.scenes) else None)
        load_dotenv(DEFAULT_OUTPUT_DIR.parent / ".env")
        image_model = os.getenv("OPENAI_IMAGE_MODEL", "").strip() or DEFAULT_9ROUTER_IMAGE_MODEL
        gemini_key = os.getenv("GEMINI_API_KEY", "").strip()
        gemini_model = os.getenv("GEMINI_IMAGE_MODEL", "").strip() or DEFAULT_GEMINI_IMAGE_MODEL
        gemini_router_model = os.getenv("OPENAI_GEMINI_IMAGE_MODEL", "").strip()
        gemini = partial(_generate_gemini_background, api_key=gemini_key, model=gemini_model) if gemini_key else None
        pollinations_key = os.getenv("POLLINATIONS_API_KEY", "").strip()
        vision_model = os.getenv("OPENAI_VISION_MODEL", "").strip()
        look = state.get("visual_style") or blueprint.theme
        if full_clip_image_effect:
            look = "A natural reference portrait with an unobstructed face, even light and true skin colors."
        previous: list[np.ndarray] = []
        # Validate measurable copy fit before paying for image generation.
        if font is not None:
            for scene in blueprint.scenes:
                hook = normalize("NFC", scene.text_hook_vi).strip()
                if hook and _hook_layout(hook, font, int(blueprint.archetype == "lyric_vibe")) is None:
                    raise ValueError(f"Text does not fit in the safe area for slot {scene.slot_index}.")
        with (
            (nullcontext() if lyric_source else _create_image_client() or nullcontext()) as image_client,
            (Image.new("L", SLOT_SIZE) if full_clip_image_effect else
             Image.radial_gradient("L").resize(SLOT_SIZE).point(lambda tone: 36 + 73 * tone // 255)) as vignette,
        ):
            generated = False
            for index, (path, clean_path, scene) in enumerate(
                zip(image_paths, clean_paths, blueprint.scenes, strict=True)
            ):
                if ai_media == "video" and index == 1 and not _valid_slot(path, clean_path):
                    # The editor needs a still to hold the After timing until a native video is available.
                    copyfile(image_paths[0], path)
                    copyfile(clean_paths[0], clean_path)
                    continue
                if _valid_slot(path, clean_path):
                    logger.info("Resuming with completed slot %d.", scene.slot_index)
                else:
                    if generated:
                        time.sleep(IMAGE_PAUSE_SECONDS)
                    reference = (clean_paths[index - 1]
                                 if blueprint.archetype == "ai_transformation" and index % 2 else None)

                    def validate(image: Image.Image) -> None:
                        nonlocal vision_model
                        has_hook = bool(scene.text_hook_vi.strip())
                        with image.copy() as comparable:
                            comparable.paste((0, 0, 0), (0, 0, *comparable.size), vignette)
                            check_image(comparable, previous, needs_copy_space=has_hook)
                        if vision_model and image_client is not None:
                            if not review_composition(image_client, vision_model, image,
                                                      has_hook=has_hook, reference=reference,
                                                      hook_only_copy=(scene.text_hook_vi
                                                                      if blueprint.archetype == "hook_only" else "")):
                                logger.warning("Vision review is unavailable. Using local image checks.")
                                vision_model = ""

                    _render_slot(
                        path, clean_path, scene, vignette, font, image_client, image_model,
                        pollinations_key, blueprint.archetype, look=look, reference=reference,
                        validate=validate,
                        gemini=gemini,
                        gemini_router_model=gemini_router_model,
                    )
                    generated = True
                with Image.open(clean_path) as finished:
                    previous.append(image_signature(finished))
        if ai_media == "video":
            logger.info("Prepared one AI reference photo and reserved the After scene for CapCut Video.")
        elif ai_media == "image" and len(slots) == 1:
            logger.info("Prepared one source photo for CapCut's native AI image effect.")
        elif lyric_source is None:
            logger.info("Rendered %d AI backgrounds.", len(slots))
        manifest_path = asset_dir / "timeline.json"
        manifest = timeline.model_dump_json(indent=2) + "\n"
        preview_path = asset_dir / "preview_video.mp4"
        if not (preview_path.is_file() and manifest_path.is_file()
                and manifest_path.read_text(encoding="utf-8") == manifest):
            logger.info("Rendering %s", preview_path.name)
            with TemporaryDirectory(dir=asset_dir, prefix=".preview-") as temp:
                staged_preview = Path(temp) / preview_path.name
                render_preview(staged_preview, timeline, asset_dir)
                staged_preview.replace(preview_path)
        manifest_path.write_text(manifest, encoding="utf-8")
        fcpxml_path = asset_dir / FCPXML_NAME
        write_fcpxml(fcpxml_path, timeline)
        guide_path = asset_dir / "timeline_guide.md"
        _write_guide(guide_path, timeline, blueprint)
        if timeline.background_video:
            with guide_path.open("a", encoding="utf-8") as guide:
                guide.write("\n## Mẫu lyric một clip\n\n"
                            "Thay clip trên lớp Video nền. Nhạc, lời và lớp mở sáng nằm riêng. "
                            f"Nguồn video trong ZIP là `{LYRIC_BACKGROUND_NAME}`.\n")
        if timeline.lyrics:
            write_lyrics_srt(asset_dir / LYRICS_NAME, timeline.lyrics, timeline.fps)
            with guide_path.open("a", encoding="utf-8") as guide:
                guide.write(
                    "\n## Lời bài hát\n\n"
                    "Draft CapCut có lớp chữ Lời bài hát. Có thể nhập lại `lyrics.srt` từ đầu timeline "
                    "để dùng đúng mốc của track nhạc trong gói.\n"
                )
        if ai_media:
            handoff = write_ai_handoff(asset_dir / AI_HANDOFF_NAME, timeline, blueprint, ai_media,
                                       model=choose_capcut_ai_model(state, ai_media))
            mode = "Image to video" if handoff.media_kind == "video" else "AI image"
            models = " / ".join(handoff.suggested_models)
            video_note = ""
            if settings := handoff.video_settings:
                video_note = (
                    f"- Cấu hình đề xuất: **{settings.model} · {settings.duration_seconds}s · "
                    f"{settings.resolution} · {handoff.aspect_ratio}**.\n"
                )
            guide = guide_path.read_text(encoding="utf-8")
            authoring_note = (
                "- Mẫu hoàn chỉnh dùng một ảnh nguồn xuyên suốt đoạn nhạc. Preview chỉ hiển thị ảnh đầu vào Image 1.\n"
                if handoff.full_clip_image_effect else
                f"- After: khung {handoff.after_start_frame}–{handoff.after_end_frame} "
                f"(mốc cuối không tính), kéo dài {handoff.after_duration:.2f} giây.\n"
                "- Kế hoạch Before/After, chuyển cảnh và chuyển động tại điểm rơi nằm trong `timeline.json`. "
                "Preview dùng ảnh nguồn để minh họa vị trí After.\n"
            )
            drop_note = (
                f"- Điểm rơi nhạc: **{timeline.main_drop_frame / timeline.fps:.2f}s** tính từ đầu draft.\n"
                if timeline.main_drop_frame is not None else ""
            )
            guide_path.write_text(
                "# Gói soạn Mẫu AI CapCut\n\n"
                f"- Chế độ: **{mode}** · 9:16. Prompt viết cho **{handoff.suggested_models[0]}**. "
                f"Model tham khảo: {models}.\n" + video_note +
                f"- Nhập ZIP như Mẫu thường. Draft có một ảnh nguồn (`{handoff.sample_photo}`) và một track nhạc, "
                f"cùng dài **{timeline.slots[-1].end_frame / timeline.fps:.2f}s**. Đưa draft lên CapCut Space.\n" +
                drop_note + authoring_note +
                "- Mở draft trên CapCut Mobile. Chọn ảnh nguồn trong luồng Hiệu ứng AI hỗ trợ nhập prompt. "
                f"Dán prompt từ Telegram hoặc `{AI_HANDOFF_NAME}`, chọn model tương thích và chỉ Generate khi hiện 0 credit.\n"
                "- Với video, căn kết quả theo mốc After. Nếu clip AI ngắn hơn cảnh After, giữ khung hình cuối "
                "đến hết nhạc. Khi hoàn tất, creator tự đăng bằng luồng Mẫu AI "
                "nếu tùy chọn đó khả dụng trên tài khoản.\n\n" + guide,
                encoding="utf-8",
            )
    except Exception as exc:
        if "asset_dir" not in state and asset_dir.resolve() == asset_dir and asset_dir.parent == output_dir:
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
        "timeline_manifest_path": manifest_path,
        "fcpxml_path": fcpxml_path,
    }
