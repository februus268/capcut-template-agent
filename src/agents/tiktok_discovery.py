"""Read the public Vietnam music chart in an anonymous Playwright session."""

import logging
import re
from urllib.parse import urlencode, urljoin, urlsplit

from playwright.sync_api import Page, TimeoutError as PlaywrightTimeout

logger = logging.getLogger(__name__)
CREATIVE_CENTER = "TikTok Creative Center"
MUSIC_URL = (
    "https://ads.tiktok.com/business/creativecenter/inspiration/popular/music/pc/vi"
    "?countryCode=VN&region=VN&period=7"
)
SONG_TITLES = 'a[href*="/music/"], [class*="songName"], [class*="musicTitle"], [data-e2e="music-title"]'
MAX_TRENDING_SONGS = 3
VIDEO_PATH = re.compile(r"/@[\w.-]+/video/(?P<id>[0-9]{12,30})/?")
VIDEO_LINKS = 'a[href*="/video/"]'
MAX_VIDEO_CANDIDATES = 12


def read_creative_center_songs(page: Page) -> list[str]:
    """Read ranked song titles when the Vietnam chart is publicly available."""
    response = page.goto(MUSIC_URL, wait_until="domcontentloaded", timeout=8500)
    if response is not None and response.status >= 400:
        logger.info("%s music chart returned HTTP %d.", CREATIVE_CENTER, response.status)
        return []
    if "/music" not in urlsplit(page.url).path:
        logger.info("%s redirected away from the music chart.", CREATIVE_CENTER)
        return []

    titles = page.locator(SONG_TITLES)
    try:
        titles.first.wait_for(state="visible", timeout=3500)
    except PlaywrightTimeout:
        logger.info("%s did not expose a public song ranking.", CREATIVE_CENTER)
        return []
    songs = [" ".join(title.split()) for title in titles.all_inner_texts()]
    return list(dict.fromkeys(song for song in songs if 2 <= len(song) <= 100))[:MAX_TRENDING_SONGS]


def read_public_tiktok_videos(page: Page, tags: tuple[str, ...], *, query: str = "") -> list[str]:
    """Collect individual video links exposed by public search and hashtag pages."""
    candidates: dict[str, str] = {}
    pages = [f"https://www.tiktok.com/tag/{tag}" for tag in tags]
    if query:
        pages.insert(0, f"https://www.tiktok.com/search?{urlencode({'q': query})}")
    for url in pages:
        section = urlsplit(url).path
        try:
            response = page.goto(url, wait_until="domcontentloaded", timeout=8500)
            if response is not None and response.status >= 400:
                logger.info("TikTok %s returned HTTP %d.", section, response.status)
                continue
            links = page.locator(VIDEO_LINKS)
            links.first.wait_for(state="attached", timeout=3500)
        except PlaywrightTimeout:
            logger.info("TikTok %s did not expose public videos.", section)
            continue
        for href in links.evaluate_all("(links) => links.map((link) => link.href)"):
            parsed = urlsplit(urljoin(page.url, href))
            match = VIDEO_PATH.fullmatch(parsed.path)
            if parsed.netloc in ("www.tiktok.com", "tiktok.com") and match:
                candidates.setdefault(match["id"], f"https://www.tiktok.com{parsed.path.rstrip('/')}")
                if len(candidates) >= MAX_VIDEO_CANDIDATES:
                    return list(candidates.values())
    return list(candidates.values())
