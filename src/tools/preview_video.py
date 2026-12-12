"""Render a vertical preview with the same slot boundaries as the timeline."""

from bisect import bisect_right
from functools import lru_cache
from math import ceil, inf, nextafter
from pathlib import Path

import numpy as np
from moviepy import AudioFileClip, VideoClip
from numpy.typing import NDArray
from PIL import Image

from src.schemas.state import MOTION_ARCHETYPES, BeatSlot, TemplateArchetype

PREVIEW_FPS = 30


def render_preview(
    path: Path, image_paths: list[Path], slots: list[BeatSlot], audio_path: Path,
    *, archetype: TemplateArchetype = "hook_only",
) -> None:
    origin = slots[0].start_time
    starts = [slot.start_time - origin for slot in slots]
    duration = slots[-1].end_time - origin
    # Cover the last partial video frame without stretching the audio or the slots.
    frame_count = max(1, ceil(duration * PREVIEW_FPS - 1e-9))
    video_duration = nextafter(frame_count / PREVIEW_FPS, inf)

    @lru_cache(maxsize=1)
    def load_image(index: int) -> Image.Image:
        with Image.open(image_paths[index]) as source:
            return source.convert("RGB")

    def frame_at(timestamp: float) -> NDArray[np.uint8]:
        index = bisect_right(starts, timestamp) - 1
        image = load_image(index)
        offset = timestamp - starts[index]
        progress = min(1.0, offset / slots[index].duration)
        zoom = 1.0 + 0.05 * progress**2 * (3.0 - 2.0 * progress)
        flash = 0.0
        if (
            index > 0 and archetype in MOTION_ARCHETYPES
            and (archetype == "ai_video_motion" or index % 2 == 1)
        ):
            zoom += 0.09 * max(0.0, 1.0 - offset / 0.20)**2
            flash = 0.55 * max(0.0, 1.0 - offset * PREVIEW_FPS / 2.0)
        left = image.width * (1.0 - 1.0 / zoom) / 2.0
        top = image.height * (1.0 - 1.0 / zoom) / 2.0
        box = (left, top, image.width - left, image.height - top)
        with image.transform(image.size, Image.Transform.EXTENT, box, Image.Resampling.BICUBIC) as frame:
            if flash:
                lut = [round(tone * (1.0 - flash) + 255 * flash) for tone in range(256)]
                with frame.point(lut * 3) as flashed:
                    return np.array(flashed)
            return np.array(frame)

    with AudioFileClip(str(audio_path)) as audio, VideoClip(frame_at, duration=video_duration) as video:
        video.audio = audio.with_duration(min(duration, audio.duration))
        video.write_videofile(
            str(path), fps=PREVIEW_FPS, codec="libx264", audio_codec="aac",
            preset="fast", threads=2, logger=None,
            temp_audiofile=str(path.with_suffix(".audio.m4a")),
            ffmpeg_params=[
                "-crf", "24", "-maxrate", "2200k", "-bufsize", "4400k",
                "-pix_fmt", "yuv420p", "-movflags", "+faststart",
            ],
        )
