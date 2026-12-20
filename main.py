"""Generate a CapCut template bundle from a trend, video link, or MP3."""

import argparse
import json
import logging
import os
import subprocess
import sys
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
RUNS_PATH = ROOT / "output" / ".runs"
DAILY_SKIP_MESSAGE = "Already generated today's CapCut template bundle. Skipping."


def _check_9router() -> bool:
    from src.tools.llm import cloudflare_chat_configured

    if cloudflare_chat_configured():
        logger.info("Cloudflare Workers AI text route is configured. Provider access will be checked on the first request.")
        return True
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
    except (OSError, RuntimeError, ValueError, Timeout) as exc:
        logger.error("%s", exc)
        return 1

    if archive_path := result.get("archive_path"):
        print(f"ZIP archive: {archive_path}")
    if draft_path := result.get("capcut_draft_path"):
        print(f"CapCut Desktop draft: {draft_path}")
    else:
        print(f"Telegram message ID: {result['telegram_message_id']}", flush=True)
        if state.get("open_capcut_after_delivery"):
            return _open_delivery_draft(result)
    return 0


def _open_delivery_draft(result: AgentState) -> int:
    from zipfile import BadZipFile

    from src.tools.capcut_draft import open_delivered_bundle

    bundle = result.get("capcut_import_zip")
    run_dir = result.get("run_dir")
    if bundle is None:
        logger.error(
            "The exact delivered ZIP is unavailable locally. "
            "Use scripts/windows/Import-CapCut-ZIP.cmd on the Telegram attachment."
        )
        return 1
    try:
        draft = open_delivered_bundle(bundle)
    except (OSError, RuntimeError, ValueError, KeyError, BadZipFile, Timeout, subprocess.SubprocessError) as exc:
        logger.error("Telegram delivery succeeded, but the CapCut editor could not be opened. %s", exc)
        if run_dir:
            logger.info('Retry the local import with python main.py --resume "%s" --open-capcut', run_dir)
        return 1
    print(f"CapCut draft opened: {draft}", flush=True)
    if bundle.parent == run_dir:
        try:
            bundle.unlink(missing_ok=True)
        except OSError:
            logger.warning("Could not remove the temporary CapCut import copy at %s.", bundle)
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


def _refresh_benchmarks(today: date, *, force: bool = False) -> int:
    from src.tools.capcut_learner import refresh_capcut_benchmarks

    try:
        count = refresh_capcut_benchmarks(today, force=force)
    except (OSError, ValueError, Timeout) as exc:
        logger.warning("Could not refresh CapCut benchmarks (%s).", type(exc).__name__)
        return 1
    if count:
        logger.info("Updated CapCut benchmarks with %d public templates.", count)
    return int(count == 0)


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
            _, last_success = _last_run_dates()
            today = datetime.now(timezone).date()
            if today == last_success:
                logger.info(DAILY_SKIP_MESSAGE)
                return 0

            directory = RUNS_PATH / f"daily-{today.isoformat()}"
            fresh_run = not (directory / "state.json").is_file()
            if fresh_run:
                logger.info("Waiting 15 seconds for Wi-Fi and 9router to initialize.")
                time.sleep(15)
            _refresh_benchmarks(datetime.now(timezone).date())
            if fresh_run and not _check_9router():
                return 1
            today = datetime.now(timezone).date()
            if today == last_success:
                logger.info(DAILY_SKIP_MESSAGE)
                return 0
            directory = RUNS_PATH / f"daily-{today.isoformat()}"
            _save_run_dates(today, last_success)
            result = _run_once({**(state or {}), "run_dir": directory})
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
    mode.add_argument("--daily", action="store_true", help="Complete or resume one bundle per calendar day")
    mode.add_argument("--learn", action="store_true", help="Refresh public CapCut template benchmarks")
    mode.add_argument("--resume", type=Path, metavar="RUN_DIR", help="Resume a saved render or pending upload")
    mode.add_argument("--resend-zip", type=Path, metavar="ZIP", help="Send an existing ZIP without rendering")
    mode.add_argument("--draft-from-zip", type=Path, metavar="ZIP", help="Convert an existing bundle into an editable draft")
    mode.add_argument("--import-capcut", nargs="?", const=True, type=Path, metavar="ZIP",
                      help="Select or import a Telegram ZIP into CapCut Desktop")
    mode.add_argument("--register-draft", type=Path, metavar="DIR", help="Add a generated draft to CapCut's project list")
    mode.add_argument("--prepare-capcut-local", type=Path, metavar="PORTRAIT",
                      help="Prepare media and a beat-synced plan for a zero-credit Desktop reveal")
    mode.add_argument("--auto-capcut-local", action="store_true",
                      help="Find a trend and prepare a zero-credit reveal with an unused library portrait")
    mode.add_argument("--run-capcut-desktop", type=Path, metavar="RUN_DIR",
                      help="Apply free Desktop effects to a prepared reveal and sync to CapCut Space")
    parser.add_argument("--space", help="Exact CapCut Space name for the Desktop runner")
    parser.add_argument("--portrait-library", type=Path, help="Portrait directory for --auto-capcut-local")
    parser.add_argument("--hashtag", action="append", default=[], help="Exact reveal hashtag (repeat per tag)")
    parser.add_argument("--background", type=Path, help="Optional background for --prepare-capcut-local")
    parser.add_argument("--source-drop", type=float, metavar="SECONDS",
                        help="Override the detected drop in the original MP3 for --prepare-capcut-local")
    mode.add_argument("--confirm-capcut-playback", type=Path, metavar="DIR",
                      help="Record a completed CapCut replacement and playback check (including Free export for Standard)")
    parser.add_argument("--second-photo", type=Path, help="Second photo used to verify native CapCut AI regeneration")
    parser.add_argument("--draft-root", type=Path, metavar="DIR", help="Write a CapCut Desktop draft into this folder")
    parser.add_argument("--open-capcut", action="store_true", help="Import and open the delivered ZIP in CapCut on Windows")
    args = parser.parse_args()

    if args.audio_path is not None and args.audio is not None:
        parser.error("Specify the MP3 either positionally or with --audio.")
    audio_path = args.audio or args.audio_path
    if args.run_capcut_desktop:
        if (audio_path or args.theme or args.url or args.idea or args.archetype or args.background
                or args.source_drop is not None or args.hashtag or args.portrait_library or args.draft_root
                or args.open_capcut or args.second_photo):
            parser.error("--run-capcut-desktop uses the saved plan and --space.")
        from src.tools.capcut_reveal_runner import run_desktop_reveal

        load_dotenv(ROOT / ".env")
        try:
            receipt = run_desktop_reveal(args.run_capcut_desktop, args.space or os.getenv("CAPCUT_SPACE_NAME", ""),
                                         stage=print)
        except (OSError, RuntimeError, ValueError, ImportError, KeyError, subprocess.SubprocessError) as exc:
            print(f"CapCut Desktop stopped: {exc}", file=sys.stderr)
            return 1
        print(f"{receipt['status']} · {receipt['project']} · {receipt['space']}")
        return 0
    if args.space and not args.auto_capcut_local:
        parser.error("--space requires --auto-capcut-local or --run-capcut-desktop.")
    if args.auto_capcut_local:
        if not (args.theme or "").strip():
            parser.error("--auto-capcut-local requires --theme.")
        if audio_path or args.background or args.source_drop is not None or args.idea or args.archetype or (
            args.draft_root or args.open_capcut or args.second_photo
        ):
            parser.error("--auto-capcut-local uses trend audio, a portrait library and its own edit plan.")
        from src.tools.capcut_local import PORTRAIT_LIBRARY, auto_local_reveal

        logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
        try:
            directory = auto_local_reveal(
                args.theme, ROOT / "output", portrait_library=args.portrait_library or PORTRAIT_LIBRARY,
                url=args.url or "", hashtags=tuple(args.hashtag),
            )
            if args.space:
                from src.tools.capcut_reveal_runner import run_desktop_reveal

                print(f"Desktop import media and edit plan: {directory}")
                receipt = run_desktop_reveal(directory, args.space, stage=print)
                print(f"{receipt['status']} · {receipt['project']} · {receipt['space']}")
                return 0
        except (OSError, RuntimeError, ValueError, ImportError, KeyError, subprocess.SubprocessError) as exc:
            logger.error("Could not prepare Desktop reveal: %s", exc)
            return 1
        print(f"Desktop import media and edit plan: {directory}")
        return 0
    if args.portrait_library:
        parser.error("--portrait-library requires --auto-capcut-local.")
    if args.prepare_capcut_local:
        if not audio_path or not (args.theme or "").strip():
            parser.error("--prepare-capcut-local requires --audio and --theme.")
        if args.url or args.idea or args.archetype or args.draft_root or args.open_capcut or args.second_photo:
            parser.error("--prepare-capcut-local uses local import media and its own edit plan.")
        from src.tools.capcut_local import prepare_local_reveal

        logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
        try:
            directory = prepare_local_reveal(
                args.prepare_capcut_local, audio_path, args.theme, ROOT / "output",
                background=args.background, source_drop=args.source_drop, hashtags=tuple(args.hashtag),
            )
        except (OSError, RuntimeError, ValueError) as exc:
            logger.error("Could not prepare Desktop import media: %s", exc)
            return 1
        print(f"Desktop import media and edit plan: {directory}")
        return 0
    if args.background or args.source_drop is not None or args.hashtag:
        parser.error("--background, --source-drop and --hashtag require --prepare-capcut-local.")
    has_manual_args = audio_path is not None or args.theme is not None
    custom_url = (args.url or "").strip()
    custom_idea = (args.idea or "").strip()
    if args.learn and (has_manual_args or custom_url or custom_idea or args.archetype or args.draft_root):
        parser.error("--learn refreshes the CapCut benchmark cache without running a template job.")
    if args.draft_from_zip and not args.draft_root:
        parser.error("--draft-from-zip requires --draft-root.")
    if args.draft_root and (args.resume or args.resend_zip or args.daily or args.register_draft):
        parser.error("Choose --draft-root for a fresh on-demand run or use --draft-from-zip.")
    if args.open_capcut and (not (args.auto or args.resume) or args.draft_root):
        parser.error("Use --open-capcut with --auto or --resume, without --draft-root.")
    if (args.draft_from_zip or args.register_draft or args.import_capcut) and (
        has_manual_args or custom_url or custom_idea or args.archetype
    ):
        parser.error("Draft conversion and registration use the existing timeline without creative inputs.")
    if args.draft_root or args.open_capcut:
        from importlib.util import find_spec

        if args.open_capcut and sys.platform != "win32":
            parser.error("--open-capcut requires CapCut Desktop on Windows.")
        if find_spec("pycapcut") is None or (args.open_capcut and find_spec("cv2") is None):
            parser.error("Install the CapCut Desktop dependencies with pip install -r requirements-capcut.txt.")
        if args.open_capcut:
            from src.tools.capcut_draft import default_draft_root

            if not (default_draft_root() / "root_meta_info.json").is_file():
                parser.error("Open CapCut Desktop once so it initializes its default project library.")
    if (args.resume or args.resend_zip) and (has_manual_args or custom_url or custom_idea or args.archetype):
        parser.error("Use --resume or --resend-zip without creative inputs.")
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
    if args.draft_root:
        state["draft_root"] = args.draft_root.resolve()
    if args.open_capcut:
        state["open_capcut_after_delivery"] = True

    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    if args.second_photo and not args.confirm_capcut_playback:
        parser.error("--second-photo requires --confirm-capcut-playback.")
    if args.confirm_capcut_playback:
        if has_manual_args or custom_url or custom_idea or args.archetype or args.draft_root:
            parser.error("--confirm-capcut-playback records a check for an existing draft.")
        from src.tools.draft_quality import record_playback

        try:
            receipt = record_playback(args.confirm_capcut_playback, second_photo=args.second_photo)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            logger.error("Could not record CapCut playback check: %s", exc)
            return 1
        logger.info("Saved the creator's CapCut playback confirmation to %s.", receipt)
        return 0
    if args.learn:
        load_dotenv(ROOT / ".env")
        tz_name = os.getenv("CAPCUT_TIMEZONE", "Asia/Bangkok").strip() or "Asia/Bangkok"
        try:
            return _refresh_benchmarks(datetime.now(ZoneInfo(tz_name)).date(), force=True)
        except ZoneInfoNotFoundError:
            logger.error("Unknown CAPCUT_TIMEZONE %s", tz_name)
            return 1
    if args.import_capcut:
        from zipfile import BadZipFile

        from src.tools.capcut_draft import default_draft_root, import_capcut_bundle

        bundle = args.import_capcut
        if bundle is True:
            try:
                from tkinter import Tk, TclError, filedialog
            except ImportError:
                parser.error("Pass a ZIP path because the file picker is unavailable.")
            try:
                picker = Tk()
                picker.withdraw()
                try:
                    selected = filedialog.askopenfilename(
                        parent=picker, title="Chọn gói CapCut nhận từ Telegram",
                        filetypes=[("CapCut ZIP", "*.zip")],
                    )
                finally:
                    picker.destroy()
            except TclError:
                parser.error("Pass a ZIP path because the file picker is unavailable.")
            if not selected:
                return 0
            bundle = Path(selected)
        try:
            draft_root = args.draft_root or default_draft_root()
            draft, registered = import_capcut_bundle(bundle, draft_root)
        except (OSError, RuntimeError, ValueError, KeyError, BadZipFile, subprocess.SubprocessError) as exc:
            logger.error("Could not import CapCut bundle (%s).", exc)
            return 1
        print(f"CapCut Desktop draft: {draft}")
        if registered:
            print("Draft ready under CapCut Desktop > Projects.")
        else:
            print("Close CapCut and select the same ZIP again to finish registration.")
        return 0 if registered else 1
    if args.register_draft:
        from src.tools.capcut_draft import register_draft

        try:
            added = register_draft(args.register_draft)
        except (OSError, RuntimeError, ValueError, KeyError, subprocess.SubprocessError) as exc:
            logger.error("Could not register CapCut draft (%s).", exc)
            return 1
        print("Draft added to CapCut." if added else "Draft already registered in CapCut.")
        return 0
    if args.draft_from_zip:
        from zipfile import BadZipFile

        from src.tools.capcut_draft import draft_from_bundle

        try:
            draft = draft_from_bundle(args.draft_from_zip, state["draft_root"])
        except (OSError, RuntimeError, ValueError, KeyError, BadZipFile) as exc:
            logger.error("Could not build CapCut draft (%s).", exc)
            return 1
        print(f"CapCut Desktop draft: {draft}")
        return 0
    if args.resume:
        load_dotenv(ROOT / ".env")
        directory = args.resume.resolve()
        if not (directory / "state.json").is_file():
            parser.error(f"No saved CapCut checkpoint in {directory}.")
        return _run_once({**state, "run_dir": directory})
    if args.resend_zip:
        from zipfile import BadZipFile

        from src.tools.packager import resend_zip
        from src.tools.run_checkpoint import read_delivery

        try:
            archive = args.resend_zip.resolve(strict=True)
            for directory in (archive.parent / ".runs").glob("*/"):
                record = read_delivery(directory)
                if record and archive.name in (record["archive"], record["upload"]):
                    load_dotenv(ROOT / ".env")
                    return _run_once({"run_dir": directory})
            message_id = resend_zip(archive)
        except (OSError, RuntimeError, ValueError, BadZipFile) as exc:
            logger.error("%s", exc)
            return 1
        print(f"Telegram message ID: {message_id}")
        return 0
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
