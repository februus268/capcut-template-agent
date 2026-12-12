"""Render CapCut placeholders, prepare the audio and write the timeline guide."""

import logging
from html import escape
from math import isclose
from pathlib import Path
from shutil import copyfile, rmtree
from tempfile import mkdtemp
from unicodedata import normalize

import soundfile as sf
from PIL import Image, ImageDraw, ImageFont, ImageOps

from src.schemas.state import AgentState, AssetBuildUpdate, BeatSlot, TemplateBlueprint

logger = logging.getLogger(__name__)

SLOT_SIZE = (1080, 1920)
DEFAULT_OUTPUT_DIR = Path(__file__).resolve().parents[2] / "output"
TEXT_WIDTH = 840
TEXT_HEIGHT = 306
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


def _render_slot(
    path: Path,
    index: int,
    hook: str,
    gradient: Image.Image,
    base_font: ImageFont.FreeTypeFont,
) -> None:
    top_color, bottom_color = PALETTES[(index - 1) % len(PALETTES)]
    with ImageOps.colorize(gradient, black=top_color, white=bottom_color) as image:
        draw = ImageDraw.Draw(image)
        for size in range(92, 31, -4):
            font = base_font.font_variant(size=size)
            text = _wrap_hook(draw, normalize("NFC", hook), font)
            spacing = size // 5
            left, top, right, bottom = draw.multiline_textbbox(
                (0, 0), text, font=font, align="center", spacing=spacing
            )
            if right - left <= TEXT_WIDTH and bottom - top <= TEXT_HEIGHT:
                x = (SLOT_SIZE[0] - left - right) / 2
                y = SLOT_SIZE[1] * 0.70 - (top + bottom) / 2
                draw.multiline_text(
                    (x, y), text, font=font, fill="#FAF8F2", align="center", spacing=spacing
                )
                image.save(path)
                return
    raise ValueError(f"The text hook for slot {index} is too long for the overlay.")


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
        font = _load_overlay_font()
        with Image.linear_gradient("L").resize(SLOT_SIZE) as gradient:
            for scene, image_path in zip(blueprint.scenes, image_paths, strict=True):
                _render_slot(image_path, scene.slot_index, scene.text_hook_vi, gradient, font)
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
