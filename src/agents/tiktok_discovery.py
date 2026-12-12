"""Read the public Vietnam music chart in an anonymous Playwright session."""

import logging
from urllib.parse import urlsplit

from playwright.sync_api import Page, TimeoutError as PlaywrightTimeout

logger = logging.getLogger(__name__)
CREATIVE_CENTER = "TikTok Creative Center"
MUSIC_URL = (
    "https://ads.tiktok.com/business/creativecenter/inspiration/popular/music/pc/vi"
    "?countryCode=VN&region=VN&period=7"
)
SONG_TITLES = 'a[href*="/music/"], [class*="songName"], [class*="musicTitle"], [data-e2e="music-title"]'
MAX_TRENDING_SONGS = 3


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
