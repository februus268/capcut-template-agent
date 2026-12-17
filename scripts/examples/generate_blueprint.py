"""Analyze an MP3 and print the CapCut blueprint returned by 9router."""

import argparse
import logging
from pathlib import Path

from src.agents.critic import critic_node
from src.agents.director_agent import director_agent_node
from src.schemas.state import AgentState
from src.tools.beat_analyzer import beat_analyzer_node

logger = logging.getLogger(__name__)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "audio_path",
        type=Path,
        nargs="?",
        default=Path(__file__).resolve().parents[2] / "input" / "sample.mp3",
        help="MP3 to analyze (default: input/sample.mp3)",
    )
    parser.add_argument("--theme", required=True, help="Trend theme for the blueprint")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

    state: AgentState = {"audio_path": args.audio_path, "theme": args.theme}
    try:
        state.update(beat_analyzer_node(state))
        state.update(director_agent_node(state))
        result = critic_node(state)
    except (OSError, RuntimeError, ValueError) as exc:
        logger.error("%s", exc)
        return 1

    print(result["blueprint"].model_dump_json(indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
