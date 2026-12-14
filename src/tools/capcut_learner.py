"""Collect public CapCut template metadata without signing in or downloading media."""

import json
import logging
import re
from datetime import date, timedelta
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from filelock import FileLock
from playwright.sync_api import Error as PlaywrightError, Page, sync_playwright
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from src.tools.run_checkpoint import atomic_text

logger = logging.getLogger(__name__)
HOST = "https://www.capcut.com"
BENCHMARKS_PATH = Path(__file__).resolve().parents[2] / "data" / "capcut_benchmarks.json"
COLLECTIONS = {
    "giật giật": "/vi-vn/explore/giat-giat",
    "biến hình": "/vi-vn/explore/trend-bien-hinh",
    "photo dump": "/vi-vn/explore/photo-dump",
    "beat sync": "/explore/beat-sync-templates",
    "beat sync with photos": "/explore/beat-sync-with-photos",
    "lyric video": "/explore/free-lyric-video-template",
}
MAX_PER_COLLECTION = 8
MAX_BENCHMARKS = len(COLLECTIONS) * MAX_PER_COLLECTION
REFRESH_INTERVAL = timedelta(days=7)
TEMPLATE_PATH = re.compile(r"/+(?:vi-vn/)?template-detail/(?:[^/]+/)?([0-9]{12,24})/?$")


class TemplateBenchmark(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    template_id: str = Field(pattern=r"^[0-9]{12,24}$")
    title: str | None = Field(default=None, min_length=1, max_length=160)
    url: str
    query: str
    usage_count: int | None = Field(default=None, ge=0)
    export_count: int | None = Field(default=None, ge=0)
    duration_seconds: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    slot_count: int | None = Field(default=None, ge=1)
    audio_track_name: str | None = Field(default=None, max_length=160)
    keywords: list[str] = Field(default_factory=list, max_length=6)
    aspect_ratio: str | None = Field(default=None, max_length=16)
    ai_capabilities: list[str] = Field(default_factory=list, max_length=8)
    native_ai_evidence: Literal["public_capability", "creator_observation"] | None = None

    def edit_cues(self) -> list[str]:
        """Infer stylistic hints from public labels for the Director brief."""
        labels = " ".join((self.title or "", self.query, *self.keywords)).casefold()
        cues = {
            "zoom_match": r"\b(?:zoom|giật zoom)\b",
            "beat_pump": r"\b(?:velocity|beat sync|giật giật|giat giat)\b",
            "snap_pan": r"\b(?:shake|lắc máy|whip)\b",
            "flash": r"\b(?:flash|nháy sáng)\b",
            "roll_reveal": r"\b(?:biến hình|bien hinh|transformation|cosplay|spin)\b",
            "dissolve": r"\b(?:dissolve|crossfade|lyric|lyrics|ballad|chill)\b",
            "lift": r"\b(?:photo dump|vlog|diary|cinematic)\b",
        }
        return [code for code, pattern in cues.items() if re.search(pattern, labels)]

    @field_validator("url")
    @classmethod
    def validate_public_url(cls, url: str) -> str:
        parts = urlsplit(url)
        if parts.scheme != "https" or parts.netloc != "www.capcut.com" or not TEMPLATE_PATH.fullmatch(parts.path):
            raise ValueError("Expected a public CapCut template URL")
        return url


class BenchmarkLibrary(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    refreshed_on: date | None = None
    last_attempt_on: date | None = None
    templates: list[TemplateBenchmark] = Field(default_factory=list, max_length=MAX_BENCHMARKS)


def load_benchmark_library(path: Path | None = None) -> BenchmarkLibrary:
    path = path or BENCHMARKS_PATH
    try:
        return BenchmarkLibrary.model_validate_json(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return BenchmarkLibrary()


def _text(value: object, maximum: int = 160) -> str | None:
    if isinstance(value, str):
        return " ".join(value.split())[:maximum] or None
    return None


def _number(value: object) -> int | None:
    if type(value) is int and value >= 0:
        return value
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,15}", value):
        return int(value)
    return None


def _count(record: dict, *keys: str) -> int | None:
    return next((count for key in keys if (count := _number(record.get(key))) is not None), None)


def _audio_name(record: dict) -> str | None:
    for key in ("musicName", "audioName", "songName", "trackName", "musicTitle", "audioTrackName"):
        if name := _text(record.get(key)):
            return name
    for key in ("music", "audio", "audioTrack", "musicInfo"):
        if isinstance(track := record.get(key), dict):
            if name := _text(track.get("title")) or _text(track.get("name")):
                return name
    return None


def _public_route(page: Page, url: str) -> dict:
    try:
        response = page.goto(url, wait_until="domcontentloaded", timeout=8000)
        if response is None or response.status >= 400 or urlsplit(page.url).netloc != "www.capcut.com":
            return {}
        script = page.locator("script#__MODERN_ROUTER_DATA__")
        data = json.loads(script.text_content(timeout=2000) or "{}")
        route = data.get("loaderData", {}).get("$", {})
        return route if isinstance(route, dict) else {}
    except (PlaywrightError, ValueError, AttributeError):
        logger.info("Could not read public CapCut metadata at %s.", url)
        return {}


def _rank(record: dict) -> int:
    return _count(record, "usageAmount", "useCount", "exportCount") or 0


def _video_cards(route: dict) -> list[dict]:
    collection = route.get("templateData")
    cards = collection.get("videoTemplates", []) if isinstance(collection, dict) else []
    return sorted((card for card in cards if isinstance(card, dict)), key=_rank, reverse=True) if isinstance(cards, list) else []


def _benchmark(card: dict, detail: dict, template_id: str, url: str, query: str) -> TemplateBenchmark | None:
    if str(detail.get("templateId")) != template_id:
        return None
    combined = {**card, **detail}
    title = _text(combined.get("title"))
    capabilities = detail.get("capabilityName")
    ai_capabilities = list(dict.fromkeys(
        code for code in capabilities if isinstance(code, str) and re.fullmatch(r"ai_[a-z0-9_]{1,48}", code)
    ))[:8] if isinstance(capabilities, list) else []
    has_ai_painting = "ai_painting_v2" in ai_capabilities
    duration_ms = _count(combined, "templateDuration")
    slot_count = _count(combined, "segmentAmount", "slotCount")
    if not title and not has_ai_painting:
        return None
    tags = combined.get("kepInfos")
    keywords = list(dict.fromkeys(
        keyword for tag in tags if isinstance(tag, dict) and (keyword := _text(tag.get("keyword"), 64))
    ))[:6] if isinstance(tags, list) else []
    return TemplateBenchmark(
        template_id=template_id, title=title, url=url, query=query,
        usage_count=_count(combined, "usageAmount", "useCount"), export_count=_count(combined, "exportCount", "exportAmount"),
        duration_seconds=duration_ms / 1000 if duration_ms else None, slot_count=slot_count or None,
        audio_track_name=_audio_name(detail) or _audio_name(card), keywords=keywords,
        aspect_ratio=_text(combined.get("videoRatio"), 16), ai_capabilities=ai_capabilities,
        native_ai_evidence="public_capability" if has_ai_painting else None,
    )


def collect_capcut_benchmarks() -> list[TemplateBenchmark]:
    """Sample each public collection so a single style cannot dominate discovery."""
    entries: dict[str, TemplateBenchmark] = {}
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        try:
            context = browser.new_context(locale="vi-VN", timezone_id="Asia/Ho_Chi_Minh")
            # Embedded public metadata is in the HTML. Media files are unnecessary.
            context.route("**/*", lambda route: route.continue_() if route.request.resource_type == "document"
                          else route.abort())
            page = context.new_page()
            _public_route(page, f"{HOST}/templates")
            for query, path in COLLECTIONS.items():
                cards = _video_cards(_public_route(page, HOST + path))
                accepted = 0
                for card in cards[:12]:
                    template_id = card.get("templateId")
                    if not isinstance(template_id, str) or not re.fullmatch(r"[0-9]{12,24}", template_id):
                        continue
                    if template_id in entries:
                        continue
                    detail = _public_route(page, f"{HOST}/vi-vn/template-detail/{template_id}").get("templateDetail")
                    page_path = urlsplit(page.url).path
                    match = TEMPLATE_PATH.fullmatch(page_path)
                    if isinstance(detail, dict) and match and match[1] == template_id:
                        entry = _benchmark(card, detail, template_id, HOST + page_path, query)
                        if entry is not None:
                            entries[template_id] = entry
                            accepted += 1
                    if accepted == MAX_PER_COLLECTION:
                        break
                logger.info("CapCut '%s': verified %d public templates.", query, accepted)
        finally:
            browser.close()
    return sorted(entries.values(), key=lambda entry: entry.usage_count or entry.export_count or 0, reverse=True)


def refresh_capcut_benchmarks(today: date, *, force: bool = False) -> int | None:
    """Refresh once per seven days for startup, or on demand. Return None when skipped."""
    path = BENCHMARKS_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(path.with_suffix(".json.lock"), timeout=0):
        library = load_benchmark_library(path)
        if not force and library.last_attempt_on and today < library.last_attempt_on + REFRESH_INTERVAL:
            return None
        try:
            entries = collect_capcut_benchmarks()
        except PlaywrightError as exc:
            entries = []
            logger.warning("CapCut benchmark browser unavailable (%s). Check playwright install chromium.", type(exc).__name__)
        library.last_attempt_on = today
        if entries:
            # Keep creator-reviewed observations when a refresh exposes fewer public fields.
            reviewed = [entry for entry in library.templates if entry.native_ai_evidence == "creator_observation"]
            merged = {entry.template_id: entry for entry in reviewed}
            for entry in entries:
                merged.setdefault(entry.template_id, entry)
            for entry in library.templates:
                merged.setdefault(entry.template_id, entry)
            library.templates = list(merged.values())[:MAX_BENCHMARKS]
            library.refreshed_on = today
        else:
            logger.warning("No public CapCut benchmarks collected. Keeping the previous entries.")
        atomic_text(path, library.model_dump_json(indent=2) + "\n")
        return len(entries)
