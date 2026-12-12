"""Render CapCut slot images, prepare the audio and write the timeline guide."""

import logging
import os
from concurrent.futures import ThreadPoolExecutor
from html import escape
from io import BytesIO
from math import isclose
from pathlib import Path
from shutil import copyfile, rmtree
from tempfile import mkdtemp
from unicodedata import normalize
from urllib.parse import quote

import requests
import soundfile as sf
from dotenv import load_dotenv
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

from src.schemas.state import AgentState, AssetBuildUpdate, BeatSlot, SceneBlueprint, TemplateBlueprint

logger = logging.getLogger(__name__)

SLOT_SIZE = (1080, 1920)
DEFAULT_OUTPUT_DIR = Path(__file__).resolve().parents[2] / "output"
TEXT_WIDTH = 840
TEXT_HEIGHT = 306
CLASSIC_IMAGE_URL = "https://image.pollinations.ai/prompt/"
AUTHENTICATED_IMAGE_URL = "https://gen.pollinations.ai/image/"
IMAGE_MODEL = "black-forest-labs/flux.1-schnell"
IMAGE_TIMEOUT = (3.05, 20)
MAX_IMAGE_WORKERS = 3
MAX_IMAGE_BYTES = 12 * 1024**2
PALETTES = (
    ("#466783", "#111924"),
    ("#615374", "#1B1425"),
    ("#3F6D64", "#0F201C"),
    ("#805E51", "#211712"),
)


def _load_overlay_font() -> ImageFont.FreeTypeFont:
    for name in ("segoeuib.ttf", "DejaVuSans-Bold.ttf", "Arial Bold.ttf", "arialbd.ttf"):
        try:
            return ImageFont.truetype(name, size=92)
        except OSError:
            continue
    raise RuntimeError("Install a Vietnamese-capable font such as Segoe UI or DejaVu Sans.")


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


def _fetch_background(scene: SceneBlueprint, api_key: str) -> Image.Image | None:
    prompt = f"{scene.visual_prompt.strip()}\nCinematic vertical 9:16 background, without text or logos."
    params: dict[str, str | int] = {"width": SLOT_SIZE[0], "height": SLOT_SIZE[1], "nologo": "true"}
    headers = {"Accept": "image/*"}
    endpoint = CLASSIC_IMAGE_URL
    if api_key:
        endpoint = AUTHENTICATED_IMAGE_URL
        params["model"] = IMAGE_MODEL
        headers["Authorization"] = f"Bearer {api_key}"

    try:
        with requests.get(
            endpoint + quote(prompt, safe=""),
            params=params,
            headers=headers,
            timeout=IMAGE_TIMEOUT,
            stream=True,
        ) as response, BytesIO() as payload:
            response.raise_for_status()
            for chunk in response.iter_content(chunk_size=64 * 1024):
                if payload.tell() + len(chunk) > MAX_IMAGE_BYTES:
                    raise ValueError("Image response is too large.")
                payload.write(chunk)
            payload.seek(0)
            with Image.open(payload, formats=("JPEG", "PNG", "WEBP")) as source:
                ImageOps.exif_transpose(source, in_place=True)
                with source.convert("RGB") as rgb:
                    return ImageOps.fit(rgb, SLOT_SIZE, method=Image.Resampling.LANCZOS)
    except requests.RequestException as exc:
        status = exc.response.status_code if exc.response is not None else None
        reason = f"HTTP {status}" if status is not None else type(exc).__name__
    except (OSError, ValueError, Image.DecompressionBombError):
        reason = "unusable image response"

    logger.warning("Slot %d uses a gradient background (%s)", scene.slot_index, reason)
    return None


def _draw_hook(
    image: Image.Image, scene: SceneBlueprint, base_font: ImageFont.FreeTypeFont
) -> None:
    draw = ImageDraw.Draw(image)
    hook = normalize("NFC", scene.text_hook_vi)
    for size in range(92, 31, -4):
        font = base_font.font_variant(size=size)
        text = _wrap_hook(draw, hook, font)
        spacing = size // 5
        left, top, right, bottom = draw.multiline_textbbox(
            (0, 0), text, font=font, align="center", spacing=spacing
        )
        if right - left <= TEXT_WIDTH and bottom - top <= TEXT_HEIGHT:
            break
    else:
        raise ValueError(f"The text hook for slot {scene.slot_index} is too long for the overlay.")

    x = (image.width - left - right) / 2
    y = (image.height - top - bottom) / 2
    with Image.new("L", image.size) as shadow:
        ImageDraw.Draw(shadow).multiline_text(
            (x, y + 5), text, font=font, fill=230, align="center", spacing=spacing, stroke_width=3
        )
        with shadow.filter(ImageFilter.GaussianBlur(radius=5)) as blurred:
            image.paste((0, 0, 0), (0, 0, *image.size), blurred)
    draw.multiline_text(
        (x, y), text, font=font, fill="#FAF8F2", align="center", spacing=spacing,
        stroke_width=1, stroke_fill="#202025",
    )


def _render_slot(
    path: Path,
    scene: SceneBlueprint,
    gradient: Image.Image,
    vignette: Image.Image,
    base_font: ImageFont.FreeTypeFont,
    api_key: str,
) -> bool:
    image = _fetch_background(scene, api_key)
    generated = image is not None
    if image is None:
        top_color, bottom_color = PALETTES[(scene.slot_index - 1) % len(PALETTES)]
        image = ImageOps.colorize(gradient, black=top_color, white=bottom_color)
    with image:
        if generated:
            image.paste((0, 0, 0), (0, 0, *image.size), vignette)
        _draw_hook(image, scene, base_font)
        image.save(path, optimize=True)
    return generated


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
    if [scene.slot_index for scene in blueprint.scenes] != [slot.index for slot in slots]:
        raise ValueError("Each beat slot must have a corresponding scene in input order.")
    if any(
        right.index != left.index + 1
        or not isclose(left.end_time, right.start_time, rel_tol=0, abs_tol=1e-9)
        for left, right in zip(slots, slots[1:])
    ):
        raise ValueError("Beat slots must be consecutive and contiguous.")
    if any(not scene.text_hook_vi.strip() for scene in blueprint.scenes):
        raise ValueError("Each scene needs a Vietnamese text hook.")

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
        load_dotenv(DEFAULT_OUTPUT_DIR.parent / ".env")
        api_key = os.getenv("POLLINATIONS_API_KEY", "").strip()
        font = _load_overlay_font()
        with (
            Image.linear_gradient("L").resize(SLOT_SIZE) as gradient,
            Image.radial_gradient("L").resize(SLOT_SIZE).point(
                lambda tone: 36 + 73 * tone // 255
            ) as vignette,
            ThreadPoolExecutor(max_workers=MAX_IMAGE_WORKERS) as executor,
        ):
            jobs = [
                executor.submit(_render_slot, path, scene, gradient, vignette, font, api_key)
                for path, scene in zip(image_paths, blueprint.scenes, strict=True)
            ]
            generated_count = sum(job.result() for job in jobs)
        logger.info(
            "Rendered %d AI backgrounds and %d gradient fallbacks",
            generated_count, len(slots) - generated_count,
        )
        guide_path = asset_dir / "timeline_guide.md"
        _write_guide(guide_path, audio_path, slots, image_paths, blueprint)
    except Exception as exc:
        rmtree(asset_dir, ignore_errors=True)
        raise RuntimeError(f"Could not build assets in '{asset_dir}': {exc}") from exc

    logger.info("Built %d slots with %s and %s", len(slots), audio_path.name, guide_path.name)
    return {
        "asset_dir": asset_dir,
        "slot_image_paths": image_paths,
        "rendered_audio_path": audio_path,
        "timeline_guide_path": guide_path,
    }
