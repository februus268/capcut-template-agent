"""Generate a CapCut template bundle from an MP3 and send it via Telegram."""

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

from src.schemas.state import AgentState

logger = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parent
LAST_RUN_PATH = ROOT / "data" / "last_run.json"
DAILY_SKIP_MESSAGE = "Already generated today's CapCut template bundle. Skipping."


def _check_9router() -> bool:
    base_url = os.getenv("OPENAI_BASE_URL", "").strip().rstrip("/")
    if not base_url:
        logger.error("Set OPENAI_BASE_URL in .env and start 9router before running auto mode.")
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


def _last_success_date() -> date | None:
    try:
        contents = LAST_RUN_PATH.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    try:
        return date.fromisoformat(json.loads(contents)["last_success_date"])
    except (ValueError, KeyError, TypeError) as exc:
        raise ValueError(f"Invalid last_success_date in {LAST_RUN_PATH}.") from exc


def _save_success_date(day: date) -> None:
    with TemporaryDirectory(dir=LAST_RUN_PATH.parent, prefix=".daily-") as temp:
        staged = Path(temp) / LAST_RUN_PATH.name
        value = {"last_success_date": day.isoformat()}
        staged.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
        staged.replace(LAST_RUN_PATH)


def _run_auto() -> int:
    return _run_once({}) if _check_9router() else 1


def _run_daily() -> int:
    tz_name = os.getenv("CAPCUT_TIMEZONE", "Asia/Bangkok").strip() or "Asia/Bangkok"
    try:
        timezone = ZoneInfo(tz_name)
    except ZoneInfoNotFoundError:
        logger.error("Unknown CAPCUT_TIMEZONE %s", tz_name)
        return 1
    try:
        LAST_RUN_PATH.parent.mkdir(parents=True, exist_ok=True)
        with FileLock(LAST_RUN_PATH.with_suffix(".json.lock"), timeout=0):
            last_success = _last_success_date()
            if last_success == datetime.now(timezone).date():
                logger.info(DAILY_SKIP_MESSAGE)
                return 0

            logger.info("Waiting 15 seconds for Wi-Fi and 9router to initialize.")
            time.sleep(15)
            if not _check_9router():
                return 1
            if last_success == datetime.now(timezone).date():
                logger.info(DAILY_SKIP_MESSAGE)
                return 0
            result = _run_once({})
            if result == 0:
                _save_success_date(datetime.now(timezone).date())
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
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--auto", action="store_true", help="Find a trend and run once immediately")
    mode.add_argument("--daily", action="store_true", help="Run once if today's bundle has not been delivered")
    args = parser.parse_args()

    if args.audio_path is not None and args.audio is not None:
        parser.error("Specify the MP3 either positionally or with --audio.")
    audio_path = args.audio or args.audio_path
    has_manual_args = audio_path is not None or args.theme is not None
    if has_manual_args and (args.auto or args.daily):
        parser.error("Use manual inputs, --auto, or --daily separately.")
    theme = (args.theme or "").strip()
    if has_manual_args and (audio_path is None or not theme):
        parser.error("Manual mode requires both an MP3 path and a non-empty --theme.")

    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    if audio_path is not None:
        return _run_once({"audio_path": audio_path, "theme": theme})
    load_dotenv(ROOT / ".env")
    return _run_daily() if args.daily else _run_auto()


if __name__ == "__main__":
    raise SystemExit(main())
