"""Generate a CapCut template bundle from an MP3 and send it via Telegram."""

import argparse
import logging
from pathlib import Path

from src.graph.workflow import build_workflow
from src.schemas.state import AgentState

logger = logging.getLogger(__name__)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("audio_path", type=Path, help="Path to the input MP3")
    parser.add_argument("--theme", required=True, help="Trend theme or topic for the template")
    args = parser.parse_args()
    if not (theme := args.theme.strip()):
        parser.error("--theme must contain a theme or topic.")

    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    state: AgentState = {"audio_path": args.audio_path, "theme": theme}
    try:
        result = build_workflow().invoke(state)
    except (OSError, RuntimeError, ValueError) as exc:
        logger.error("%s", exc)
        return 1

    print(f"ZIP archive: {result['archive_path']}")
    print(f"Telegram message ID: {result['telegram_message_id']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
