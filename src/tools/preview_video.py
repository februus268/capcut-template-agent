"""Render a vertical preview with the same slot boundaries as the timeline."""

from bisect import bisect_right
from functools import lru_cache
from math import ceil, cos, floor, inf, nextafter, radians, sin
from pathlib import Path
from textwrap import fill

import numpy as np
from moviepy import AudioFileClip, VideoClip
from numpy.typing import NDArray
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from src.tools.edit_effects import Pose, motion_pose, transition_pose
from src.tools.lyrics import LYRIC_CENTER, LYRIC_COLOR, LYRIC_FONT, lyric_entry_frames
from src.tools.timeline import FLASH_SECONDS, Motion, Timeline

def _lyric_overlay(text: str, width: int, height: int) -> Image.Image:
    size = max(9, round(width * 0.052))

    def load_font(px: int) -> ImageFont.FreeTypeFont:
        if LYRIC_FONT.is_file():
            font = ImageFont.truetype(LYRIC_FONT, px)
            font.set_variation_by_axes([700])
            return font
        return ImageFont.load_default(size=px)

    font = load_font(size)
    limit = round(width * 0.65)
    halo = max(2, round(width * 0.009))
    padding = 3 * halo
    chars = max(8, int(limit / max(1, font.getlength("a"))))
    wrapped = "\n".join(fill(row, width=chars) for row in text.splitlines())
    with Image.new("L", (1, 1)) as probe:
        measure = ImageDraw.Draw(probe)
        bounds = measure.multiline_textbbox((0, 0), wrapped, font=font, align="center")
        fit = min(1.0, limit / max(1, bounds[2] - bounds[0]), height * 0.11 / max(1, bounds[3] - bounds[1]))
        if fit < 1.0:
            font = load_font(max(6, int(size * fit)))
            bounds = measure.multiline_textbbox((0, 0), wrapped, font=font, align="center")
    left, top, right, bottom = floor(bounds[0]), floor(bounds[1]), ceil(bounds[2]), ceil(bounds[3])
    overlay = Image.new("RGBA", (right - left + 2 * padding, bottom - top + 2 * padding))
    x, y = padding - left, padding - top
    with Image.new("L", overlay.size) as shadow:
        ImageDraw.Draw(shadow).multiline_text(
            (x, y + halo // 2), wrapped, font=font, align="center", fill=235,
            stroke_width=max(1, halo // 2), stroke_fill=235,
        )
        with shadow.filter(ImageFilter.GaussianBlur(halo)) as softened:
            overlay.putalpha(softened)
    ImageDraw.Draw(overlay).multiline_text(
        (x, y), wrapped, font=font, align="center", fill=LYRIC_COLOR,
    )
    return overlay


def _zoom_factor(motion: Motion, elapsed: float, duration: float) -> float:
    return motion_pose(motion, elapsed, duration).scale


def _move_image(image: Image.Image, pose: Pose) -> Image.Image:
    if pose.scale == 1.0 and pose.x == 0.0 and pose.y == 0.0 and pose.angle == 0.0:
        return image.copy()
    cx, cy = image.width / 2.0, image.height / 2.0
    angle = radians(pose.angle)
    c, s = cos(angle) / pose.scale, sin(angle) / pose.scale
    x = cx * (1.0 + pose.x)
    y = cy * (1.0 - pose.y)
    matrix = (c, s, cx - c * x - s * y, -s, c, cy + s * x - c * y)
    return image.transform(image.size, Image.Transform.AFFINE, matrix, Image.Resampling.BICUBIC)


def render_preview(
    path: Path, timeline: Timeline, asset_dir: Path,
) -> None:
    starts = [slot.start_frame for slot in timeline.slots]
    fps = timeline.fps
    lyric_starts = [cue.start_frame for cue in timeline.lyrics]
    lyric_overlay = lru_cache(maxsize=16)(_lyric_overlay)
    duration = timeline.source_end_seconds - timeline.source_start_seconds
    video_duration = nextafter(timeline.slots[-1].end_frame / fps, inf)

    @lru_cache(maxsize=3)
    def load_image(index: int, clean: bool) -> Image.Image:
        slot = timeline.slots[index]
        with Image.open(asset_dir / (slot.clean_background if clean else slot.image)) as source:
            return source.convert("RGB")

    def zoom_frame(index: int, frame: int, *, clean: bool = False) -> Image.Image:
        slot = timeline.slots[index]
        image = load_image(index, clean)
        return _move_image(image, motion_pose(slot.motion, (frame - slot.start_frame) / fps,
                                             (slot.end_frame - slot.start_frame) / fps))

    def edit_frame(frame: int) -> NDArray[np.uint8]:
        index = bisect_right(starts, frame) - 1
        slot = timeline.slots[index]
        offset = frame - slot.start_frame
        with zoom_frame(index, frame) as current:
            if timeline.directed_effects and offset < slot.transition_frames:
                pose = transition_pose(slot.transition, offset, slot.transition_frames)
                if slot.transition in {"flash", "dip_to_black"}:
                    tone = 255 if slot.transition == "flash" else 0
                    with Image.new("RGB", current.size, (tone, tone, tone)) as fill:
                        with Image.blend(current, fill, pose.opacity) as mixed:
                            return np.array(mixed)
                with load_image(index - 1, True).convert("RGBA") as previous:
                    with _move_image(previous, pose) as outgoing:
                        with outgoing.getchannel("A").point(lambda tone: round(tone * pose.opacity)) as mask:
                            current.paste(outgoing, (0, 0), mask)
                return np.array(current)
            if slot.transition == "dissolve" and offset < slot.transition_frames:
                previous_slot = timeline.slots[index - 1]
                hide_old_hook = bool(previous_slot.text_hook_vi.strip()) and (
                    previous_slot.text_hook_vi != slot.text_hook_vi
                )
                with zoom_frame(index - 1, slot.start_frame - 1, clean=hide_old_hook) as previous:
                    with Image.blend(previous, current, (offset + 1) / (slot.transition_frames + 1)) as mixed:
                        return np.array(mixed)
            if slot.transition == "flash" and offset < slot.transition_frames:
                if slot.motion == "beat_pump":
                    flash = 0.88 * max(0.0, 1.0 - offset / (fps * FLASH_SECONDS))
                else:
                    flash = 0.55 * (1.0 - offset / slot.transition_frames)
                lut = [round(tone * (1.0 - flash) + 255 * flash) for tone in range(256)]
                with current.point(lut * 3) as flashed:
                    return np.array(flashed)
            return np.array(current)

    def frame_at(timestamp: float) -> NDArray[np.uint8]:
        frame = round(timestamp * fps)
        pixels = edit_frame(frame)
        lyric_index = bisect_right(lyric_starts, frame) - 1
        if lyric_index >= 0 and frame < timeline.lyrics[lyric_index].end_frame:
            cue = timeline.lyrics[lyric_index]
            with Image.fromarray(pixels) as picture:
                overlay = lyric_overlay(cue.text, picture.width, picture.height)
                entry_frames = lyric_entry_frames(cue.end_frame - cue.start_frame)
                elapsed = frame - cue.start_frame
                settle = (1 - elapsed / entry_frames) ** 2 if elapsed < entry_frames else 0
                position = (round(picture.width * LYRIC_CENTER[0] - overlay.width / 2),
                            round(picture.height * (LYRIC_CENTER[1] + 0.005 * settle) - overlay.height / 2))
                if settle:
                    with overlay.getchannel("A").point(lambda alpha: round(alpha * (1 - 0.18 * settle))) as mask:
                        picture.paste(overlay, position, mask)
                else:
                    picture.paste(overlay, position, overlay)
                return np.array(picture)
        return pixels

    with AudioFileClip(str(asset_dir / timeline.audio)) as audio, VideoClip(frame_at, duration=video_duration) as video:
        video.audio = audio.with_duration(min(duration, audio.duration))
        video.write_videofile(
            str(path), fps=fps, codec="libx264", audio_codec="aac",
            preset="fast", threads=2, logger=None,
            temp_audiofile=str(path.with_suffix(".audio.m4a")),
            ffmpeg_params=[
                "-crf", "24", "-maxrate", "2200k", "-bufsize", "4400k",
                "-pix_fmt", "yuv420p", "-movflags", "+faststart",
            ],
        )
