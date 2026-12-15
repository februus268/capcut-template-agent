"""Parse supplied timed lyrics and align them to the rendered excerpt."""

import json
import logging
import re
from html import unescape
from pathlib import Path
from urllib.parse import urlsplit

import requests
from PIL import Image, ImageDraw, ImageFont
from pydantic import BaseModel

from src.schemas.state import LyricCue

LYRICS_NAME = "lyrics.srt"
MAX_LYRIC_BYTES = 256 * 1024
LYRIC_CENTER = (510 / 1080, 1350 / 1920)
LYRIC_COLOR = "#F0F4FF"
LYRIC_FONT = Path(__file__).resolve().parents[2] / "assets" / "fonts" / "Lora-Italic[wght].ttf"
logger = logging.getLogger(__name__)
LRC_TAG = re.compile(r"\[(\d{1,3}):([0-5]\d)(?:[.:](\d{1,3}))?\]")
SRT_TIME = r"(\d{2,}):([0-5]\d):([0-5]\d)[,.](\d{3})"
SRT_RANGE = re.compile(SRT_TIME + r"\s*-->\s*" + SRT_TIME)
CAPTION_MARKUP = re.compile(r"</?(?:b|i|u|s|font|v|c|ruby|rt)\b[^>]*>", re.I)
SOUND_LABELS = re.compile(
    r"[\[(]\s*(?:âm nhạc|nhạc(?: nền| dạo| phát)?|tiếng nhạc|vỗ tay|tiếng vỗ tay|tiếng cười"
    r"|music(?: playing)?|background music|instrumental(?: music)?|applause|laughter)\s*[\])]",
    re.I,
)


def clean_lyric_text(text: str) -> str:
    """Remove subtitle notation and sound labels while preserving sung words."""
    text = CAPTION_MARKUP.sub("", unescape(text))
    text = SOUND_LABELS.sub(" ", text)
    text = re.sub(r">{2,}|^[ \t]*[»›]+", " ", text, flags=re.M).replace("♪", "").replace("♫", "")
    return " ".join(text.split()) if any(char.isalpha() for char in text) else ""


def lyric_entry_frames(duration: int) -> int:
    return min(4, max(1, duration // 3)) if duration > 1 else 0


def lyric_layout(text: str, width: int, height: int) -> tuple[str, ImageFont.FreeTypeFont, float]:
    """Measure complete words for both preview and editable draft captions."""
    size = max(9, round(width * 0.052))
    limit = round(width * 0.65)

    def load_font(px: int) -> ImageFont.FreeTypeFont:
        if LYRIC_FONT.is_file():
            font = ImageFont.truetype(LYRIC_FONT, px)
            font.set_variation_by_axes([700])
            return font
        return ImageFont.load_default(size=px)

    font = load_font(size)
    lines: list[str] = []
    line = ""
    for word in text.split():
        candidate = f"{line} {word}" if line else word
        if line and font.getlength(candidate) > limit:
            lines.append(line)
            line = word
        else:
            line = candidate
    wrapped = "\n".join([*lines, line])
    with Image.new("L", (1, 1)) as probe:
        left, top, right, bottom = ImageDraw.Draw(probe).multiline_textbbox(
            (0, 0), wrapped, font=font, align="center",
        )
    line_width = max(right - left, *(font.getlength(row) for row in wrapped.split("\n")))
    fit = min(1.0, limit / max(1, line_width), height * 0.11 / max(1, bottom - top))
    if fit < 1:
        font = load_font(max(1, int(size * fit)))
    return wrapped, font, font.size / size


class LyricFrameCue(BaseModel):
    start_frame: int
    end_frame: int
    text: str


def _clock(groups: tuple[str, ...]) -> int:
    hours, minutes, seconds, milliseconds = map(int, groups)
    return ((hours * 60 + minutes) * 60 + seconds) * 1000 + milliseconds


def _srt_cues(content: str) -> list[LyricCue]:
    cues = []
    for block in re.split(r"\n[ \t]*\n", content.strip()):
        lines = block.splitlines()
        if lines and lines[0].strip().isdigit():
            lines.pop(0)
        match = SRT_RANGE.match(lines[0].strip()) if lines else None
        if not match:
            raise ValueError("Mốc thời gian trong tệp SRT không hợp lệ.")
        text = clean_lyric_text("\n".join(lines[1:]))
        if text:
            cues.append(LyricCue(start_ms=_clock(match.groups()[:4]), end_ms=_clock(match.groups()[4:]), text=text))
    return cues


def _lrc_cues(content: str) -> list[LyricCue]:
    offset_match = re.search(r"\[offset:\s*([+-]?\d+)\s*\]", content, flags=re.I)
    offset = int(offset_match[1]) if offset_match else 0
    lines: dict[int, str] = {}
    for line in content.splitlines():
        tags = list(LRC_TAG.finditer(line))
        if tags:
            text = clean_lyric_text(re.sub(r"<\d{1,3}:\d{2}(?:[.:]\d{1,3})?>", "", line[tags[-1].end():]))
            for tag in tags:
                time = (int(tag[1]) * 60 + int(tag[2])) * 1000 + int((tag[3] or "").ljust(3, "0")) - offset
                lines[time] = text
    points = sorted(lines)
    ends = [*points[1:], points[-1] + 4000] if points else []
    return [
        LyricCue(start_ms=max(0, start), end_ms=end, text=lines[start])
        for start, end in zip(points, ends, strict=True) if lines[start] and end > 0
    ]


def parse_lyrics(name: str, data: bytes) -> list[LyricCue]:
    """Read UTF-8 LRC or SRT without generating or guessing any lyrics."""
    if not data or len(data) > MAX_LYRIC_BYTES:
        raise ValueError("Tệp lời phải có nội dung và nhỏ hơn 256 KB.")
    try:
        content = data.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    except UnicodeDecodeError as exc:
        raise ValueError("Hãy lưu tệp lời dưới dạng UTF-8.") from exc
    suffix = Path(name).suffix.casefold()
    if suffix == ".srt":
        cues = _srt_cues(content)
    elif suffix == ".lrc":
        cues = _lrc_cues(content)
    else:
        raise ValueError("Chọn tệp lời .lrc hoặc .srt.")
    if not cues or len(cues) > 2000:
        raise ValueError("Tệp lời cần có từ 1 đến 2.000 câu có mốc thời gian.")
    return sorted(cues, key=lambda cue: cue.start_ms)


def _youtube_cues(data: bytes) -> list[LyricCue]:
    payload = json.loads(data)
    if not isinstance(payload, dict) or not isinstance(payload.get("events"), list):
        raise ValueError("Unexpected YouTube captions.")
    cues = []
    for event in payload["events"]:
        if not isinstance(event, dict) or not isinstance(event.get("segs"), list):
            continue
        start, duration = event.get("tStartMs"), event.get("dDurationMs")
        if type(start) is not int or type(duration) is not int or start < 0 or duration <= 0:
            continue
        parts = (part.get("utf8") for part in event["segs"] if isinstance(part, dict))
        text = clean_lyric_text("".join(part for part in parts if isinstance(part, str)))
        if not text or len(text) > 300 or re.fullmatch(r"\[[^\]]*\]", text):
            continue
        cues.append(LyricCue(start_ms=start, end_ms=start + duration, text=text))
    return sorted(cues, key=lambda cue: cue.start_ms)


def youtube_lyric_cues(info: dict) -> list[LyricCue]:
    """Use the selected video's Vietnamese captions, keeping its own time origin."""
    manual = info.get("subtitles") or {}
    automatic = info.get("automatic_captions") or {}
    tracks = [(manual, ("vi", "vi-VN")), (automatic, ("vi-orig", "vi-VN-orig"))]
    for group, languages in tracks:
        for language in languages:
            for entry in group.get(language, ()):
                if not isinstance(entry, dict) or entry.get("ext") not in ("json3", "srt"):
                    continue
                url = entry.get("url")
                if not isinstance(url, str):
                    continue
                address = urlsplit(url)
                host = address.hostname or ""
                if (address.scheme != "https" or (host != "youtube.com" and not host.endswith(".youtube.com"))
                        or address.path != "/api/timedtext"):
                    continue
                try:
                    with requests.get(url, timeout=(4, 10), stream=True, allow_redirects=False) as response:
                        if response.status_code != 200:
                            continue
                        data = bytearray()
                        for chunk in response.iter_content(chunk_size=8192):
                            data.extend(chunk)
                            if len(data) > MAX_LYRIC_BYTES:
                                raise ValueError("Caption track is too large.")
                    cues = (_youtube_cues(bytes(data)) if entry["ext"] == "json3"
                            else parse_lyrics("captions.srt", bytes(data)))
                    if cues:
                        return cues
                except (requests.RequestException, ValueError):
                    logger.debug("Could not read a Vietnamese caption track.")
    return []


def align_lyrics(
    cues: list[LyricCue], start: float, end: float, fps: int, last_frame: int,
) -> list[LyricFrameCue]:
    """Rebase lyrics to the excerpt and keep one editable, non-overlapping layer."""
    aligned = []
    for index, cue in enumerate(cues):
        text = clean_lyric_text(cue.text)
        if not text:
            continue
        next_start = cues[index + 1].start_ms if index + 1 < len(cues) else cue.end_ms
        left = max(0, round((cue.start_ms / 1000 - start) * fps))
        right = min(last_frame, round((min(cue.end_ms, next_start, end * 1000) / 1000 - start) * fps))
        if left < right:
            aligned.append(LyricFrameCue(start_frame=left, end_frame=right, text=text))
    return aligned


def write_lyrics_srt(path: Path, cues: list[LyricFrameCue], fps: int) -> None:
    def timecode(frame: int) -> str:
        seconds, ms = divmod(round(frame * 1000 / fps), 1000)
        minutes, second = divmod(seconds, 60)
        hours, minute = divmod(minutes, 60)
        return f"{hours:02d}:{minute:02d}:{second:02d},{ms:03d}"

    path.write_text("\n\n".join(
        f"{index}\n{timecode(cue.start_frame)} --> {timecode(cue.end_frame)}\n{cue.text}"
        for index, cue in enumerate(cues, 1)
    ) + "\n", encoding="utf-8")
