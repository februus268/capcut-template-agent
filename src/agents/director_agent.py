"""Generate a CapCut blueprint from a theme and analyzed beat slots."""

import json
import logging
import os
from pathlib import Path

from dotenv import load_dotenv
from langchain_openai import ChatOpenAI

from src.schemas.state import AgentState, DirectorUpdate, TemplateBlueprint

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """You direct short, vertical CapCut templates.
Use the theme and beat slots in the input JSON as creative brief data. Copy the
theme exactly. Write exactly one scene for every slot, in input order, and use
the provided index as its slot_index.

- description: Describe one concrete shot or edit that fits the slot duration.
  Across the scenes, build from an opening hook to a clear payoff.
- text_hook_vi: Write a short, natural Vietnamese on-screen line with diacritics.
  Aim for 2–7 words. Make the opening line especially attention-grabbing and
  keep hooks readable during brief slots.
- capcut_transition: Suggest a recognizable CapCut transition or a simple edit
  such as Hard Cut. Treat it as the transition into this scene and write None
  for the opening scene.
- capcut_effect: Suggest a simple CapCut effect that fits the available time,
  or write None when the shot works best cleanly.
- visual_prompt: Describe a 9:16 image with its subject, framing, lighting, and
  empty space for the text overlay. Keep the look consistent across scenes and
  leave all lettering out of the image.
"""


def director_agent_node(state: AgentState) -> DirectorUpdate:
    """Return a validated blueprint whose scenes map to the input slots."""
    theme = state.get("theme", "").strip()
    if not theme:
        raise ValueError("Director requires a non-empty theme.")
    slots = state.get("slots")
    if not slots:
        raise ValueError("Director requires beat slots from the beat analyzer.")

    load_dotenv(Path(__file__).resolve().parents[2] / ".env")
    api_key = os.getenv("OPENAI_API_KEY")
    base_url = os.getenv("OPENAI_BASE_URL")
    if not (api_key and api_key.strip()) or not (base_url and base_url.strip()):
        raise ValueError("Set OPENAI_API_KEY and OPENAI_BASE_URL for 9router in .env.")
    model = os.getenv("OPENAI_MODEL_NAME", "gpt-4o-mini")

    brief = json.dumps(
        {"theme": theme, "slots": [slot.model_dump() for slot in slots]},
        ensure_ascii=False,
    )
    logger.info("Requesting a blueprint for %d beat slots from 9router", len(slots))
    try:
        client = ChatOpenAI(
            api_key=api_key,
            base_url=base_url,
            model=model,
            use_responses_api=False,
            timeout=60,
            max_retries=1,
        )
        director = client.with_structured_output(
            TemplateBlueprint, method="function_calling"
        )
        blueprint = director.invoke([("system", SYSTEM_PROMPT), ("human", brief)])
    except Exception as exc:
        raise RuntimeError(
            f"9router blueprint request failed ({type(exc).__name__}). "
            "Check the .env settings and the routed model's tool-calling support."
        ) from None

    if not isinstance(blueprint, TemplateBlueprint):
        raise ValueError("9router did not return a structured TemplateBlueprint.")
    if blueprint.theme != theme:
        raise ValueError("9router returned a blueprint for a different theme.")
    if [scene.slot_index for scene in blueprint.scenes] != [slot.index for slot in slots]:
        raise ValueError("9router must return one scene per beat slot in input order.")

    logger.info("Validated %d scenes", len(blueprint.scenes))
    return {"blueprint": blueprint}
