"""Run beat analysis on an MP3 and print its proposed cut times."""

import argparse
import logging
from pathlib import Path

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
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

    try:
        result = beat_analyzer_node({"audio_path": args.audio_path})
    except (OSError, RuntimeError, ValueError) as exc:
        logger.error("%s", exc)
        return 1

    bpm = result["bpm"]
    print(f"BPM: {bpm:.2f}" if bpm is not None else "BPM: unavailable")
    print(f"Track duration: {result['audio_duration']:.6f} s")
    first, last = result["slots"][0], result["slots"][-1]
    print(f"Selected excerpt (s): {first.start_time:.6f}–{last.end_time:.6f}")
    cuts = ", ".join(f"{time:.6f}" for time in result["cut_timestamps"])
    print(f"Cut times (s): {cuts or 'none'}")
    if (drop := result["main_drop_timestamp"]) is not None:
        print(f"Main drop (s): {drop:.6f}")
    print("Slot       Start (s)      End (s)     Duration (s)")
    for slot in result["slots"]:
        print(
            f"{slot.index:>4}    {slot.start_time:>11.6f}  "
            f"{slot.end_time:>11.6f}  {slot.duration:>13.6f}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
