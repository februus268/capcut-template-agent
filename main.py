"""Generate a CapCut template bundle from a trend, video link, or MP3."""

import argparse
import json
import logging
import os
import time
from datetime import date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import requests
from dotenv import load_dotenv
from filelock import FileLock, Timeout

from src.schemas.state import TEMPLATE_ARCHETYPES, AgentState

logger = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parent
LAST_RUN_PATH = ROOT / "data" / "last_run.json"
DAILY_SKIP_MESSAGE = "Already generated today's CapCut template bundle. Skipping."


def _check_9router() -> bool:
    base_url = os.getenv("OPENAI_BASE_URL", "").strip().rstrip("/")
    if not base_url:
        logger.error("Set OPENAI_BASE_URL in .env and start 9router before running trend mode.")
        return False
    api_key = os.getenv("OPENAI_API_KEY", "").strip()
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    for attempt in range(4):
        try:
            with requests.get(
                f"{base_url}/models", headers=headers, timeout=(3, 5), allow_redirects=False
            ) as response:
                if 200 <= response.status_code < 300:
                    return True
                if response.status_code in (401, 403):
                    logger.error("9router rejected the health check. Verify OPENAI_API_KEY in .env.")
                    return False
                reason = f"HTTP {response.status_code}"
        except requests.RequestException as exc:
            reason = type(exc).__name__
        if attempt < 3:
            logger.warning("9router health check failed (%s). Retrying in 10 seconds.", reason)
            time.sleep(10)
    logger.error("9router is unreachable (%s). Start 9router and check OPENAI_BASE_URL in .env.", reason)
    return False


def _run_once(state: AgentState) -> int:
    from src.graph.workflow import run_workflow

    try:
        result = run_workflow(state)
    except (OSError, RuntimeError, ValueError) as exc:
        logger.error("%s", exc)
        return 1

    print(f"ZIP archive: {result['archive_path']}")
    print(f"Telegram message ID: {result['telegram_message_id']}")
    return 0


def _last_run_dates() -> tuple[date | None, date | None]:
    try:
        contents = LAST_RUN_PATH.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None, None
    try:
        record = json.loads(contents)
        success_value = record.get("last_success_date")
        attempt_value = record.get("last_attempt_date", success_value)
        last_attempt = date.fromisoformat(attempt_value) if attempt_value is not None else None
        last_success = date.fromisoformat(success_value) if success_value is not None else None
        return last_attempt, last_success
    except (ValueError, AttributeError, TypeError) as exc:
        raise ValueError(f"Invalid daily run dates in {LAST_RUN_PATH}.") from exc


def _save_run_dates(attempt: date, success: date | None) -> None:
    with TemporaryDirectory(dir=LAST_RUN_PATH.parent, prefix=".daily-") as temp:
        staged = Path(temp) / LAST_RUN_PATH.name
        value = {"last_attempt_date": attempt.isoformat()}
        if success is not None:
            value["last_success_date"] = success.isoformat()
        staged.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
        staged.replace(LAST_RUN_PATH)


def _run_auto(state: AgentState) -> int:
    return _run_once(state) if _check_9router() else 1


def _run_daily(state: AgentState | None = None) -> int:
    tz_name = os.getenv("CAPCUT_TIMEZONE", "Asia/Bangkok").strip() or "Asia/Bangkok"
    try:
        timezone = ZoneInfo(tz_name)
    except ZoneInfoNotFoundError:
        logger.error("Unknown CAPCUT_TIMEZONE %s", tz_name)
        return 1
    try:
        LAST_RUN_PATH.parent.mkdir(parents=True, exist_ok=True)
        with FileLock(LAST_RUN_PATH.with_suffix(".json.lock"), timeout=0):
            last_attempt, last_success = _last_run_dates()
            today = datetime.now(timezone).date()
            if today in (last_attempt, last_success):
                logger.info(DAILY_SKIP_MESSAGE if today == last_success else
                            "Already attempted today's CapCut daily run. Skipping.")
                return 0

            logger.info("Waiting 15 seconds for Wi-Fi and 9router to initialize.")
            time.sleep(15)
            if not _check_9router():
                return 1
            today = datetime.now(timezone).date()
            if today in (last_attempt, last_success):
                logger.info(DAILY_SKIP_MESSAGE if today == last_success else
                            "Already attempted today's CapCut daily run. Skipping.")
                return 0
            _save_run_dates(today, last_success)
            result = _run_once(state or {})
            if result == 0:
                _save_run_dates(today, datetime.now(timezone).date())
            return result
    except Timeout:
        logger.info("A daily startup run is already in progress. Skipping.")
        return 0
    except (OSError, ValueError) as exc:
        logger.error("%s", exc)
        return 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("audio_path", type=Path, nargs="?", help="Path to the input MP3")
    parser.add_argument("--audio", type=Path, help="Path to the input MP3 in manual mode")
    parser.add_argument("--theme", help="Trend theme or topic in manual mode")
    parser.add_argument("--url", help="YouTube or TikTok video link to use instead of searching")
    parser.add_argument("--idea", help="Concept or style to prioritize for a linked or discovered trend")
    parser.add_argument(
        "--archetype",
        choices=("", *TEMPLATE_ARCHETYPES),
        default="",
        metavar="STYLE",
        help=f"Template style ({', '.join(TEMPLATE_ARCHETYPES)}). Leave empty for automatic selection.",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--auto", action="store_true", help="Find a trend and run once immediately")
    mode.add_argument("--daily", action="store_true", help="Attempt the autonomous pipeline once per calendar day")
    args = parser.parse_args()

    if args.audio_path is not None and args.audio is not None:
        parser.error("Specify the MP3 either positionally or with --audio.")
    audio_path = args.audio or args.audio_path
    has_manual_args = audio_path is not None or args.theme is not None
    custom_url = (args.url or "").strip()
    custom_idea = (args.idea or "").strip()
    if (custom_url or custom_idea) and (has_manual_args or args.daily):
        parser.error("Use --url and --idea for on-demand trend runs only.")
    if has_manual_args and (args.auto or args.daily):
        parser.error("Use manual inputs, --auto, or --daily separately.")
    theme = (args.theme or "").strip()
    if has_manual_args and (audio_path is None or not theme):
        parser.error("Manual mode requires both an MP3 path and a non-empty --theme.")

    state: AgentState = {}
    if args.archetype:
        state["forced_archetype"] = args.archetype

    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    if audio_path is not None:
        state.update(audio_path=audio_path, theme=theme)
        return _run_once(state)
    load_dotenv(ROOT / ".env")
    if args.daily:
        return _run_daily(state)
    state.update(custom_url=custom_url, custom_idea=custom_idea)
    return _run_auto(state)


if __name__ == "__main__":
    raise SystemExit(main())
