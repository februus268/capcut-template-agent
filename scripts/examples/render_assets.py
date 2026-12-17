"""Build and check CapCut assets using sample hooks or a saved blueprint."""

import argparse
import logging
from pathlib import Path

from PIL import Image

from src.schemas.state import AgentState, BeatSlot, SceneBlueprint, TemplateBlueprint
from src.tools.asset_builder import SLOT_SIZE, asset_builder_node
from src.tools.beat_analyzer import beat_analyzer_node

logger = logging.getLogger(__name__)
SAMPLE_HOOKS = ("Thành phố lên đèn", "Chạm nhịp phố đêm", "Đêm nay thật khác")


def _sample_blueprint(slots: list[BeatSlot]) -> TemplateBlueprint:
    return TemplateBlueprint(
        theme="Phố đêm",
        scenes=[
            SceneBlueprint(
                slot_index=slot.index,
                description="Frame the lights of a city street at night.",
                text_hook_vi=SAMPLE_HOOKS[position % len(SAMPLE_HOOKS)],
                capcut_transition="None" if position == 0 else "Hard Cut",
                capcut_effect="None",
                visual_prompt="Vertical night street with neon reflections and room for a hook.",
            )
            for position, slot in enumerate(slots)
        ],
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "audio_path",
        type=Path,
        nargs="?",
        default=Path(__file__).resolve().parents[2] / "input" / "sample.mp3",
        help="MP3 to analyze (default: input/sample.mp3)",
    )
    parser.add_argument("--blueprint", type=Path, help="Optional JSON saved from scripts.examples.generate_blueprint")
    parser.add_argument("--output-dir", type=Path, help="Directory for the build (default: output/)")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

    state: AgentState = {"audio_path": args.audio_path}
    if args.output_dir is not None:
        state["output_dir"] = args.output_dir

    try:
        beats = beat_analyzer_node(state)
        state.update(beats)
        if args.blueprint is None:
            state["blueprint"] = _sample_blueprint(beats["slots"])
        else:
            blueprint_json = args.blueprint.read_text(encoding="utf-8-sig")
            state["blueprint"] = TemplateBlueprint.model_validate_json(blueprint_json)
        build = asset_builder_node(state)

        images = build["slot_image_paths"]
        if len(images) != len(beats["slots"]):
            raise RuntimeError("The number of images differs from the number of beat slots.")
        for path in images:
            with Image.open(path) as image:
                if image.size != SLOT_SIZE or image.format != "PNG":
                    raise RuntimeError(f"Expected a 1080x1920 PNG at {path}.")
                image.verify()
        if not build["rendered_audio_path"].stat().st_size:
            raise RuntimeError("The exported audio file is empty.")
        build["timeline_guide_path"].read_text(encoding="utf-8")
    except (OSError, RuntimeError, ValueError) as exc:
        logger.error("%s", exc)
        return 1

    print(f"Assets: {build['asset_dir']}")
    print(f"Verified {len(images)} PNG files at 1080x1920")
    print(f"Audio: {build['rendered_audio_path'].name}")
    print(f"Timeline: {build['timeline_guide_path'].name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
