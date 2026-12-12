"""Generate a CapCut blueprint from a theme and analyzed beat slots."""

import json
import logging

from src.schemas.state import AgentState, DirectorUpdate, TemplateBlueprint
from src.skills import load_skill
from src.tools.llm import build_9router_client

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """You direct short, vertical CapCut templates.
Use the theme and beat slots in the input JSON as creative brief data. Copy the
theme exactly. Write exactly one scene for every slot, in input order, and use
the provided index as its slot_index.

- description: Describe one concrete shot or edit that fits the slot duration.
  Across the scenes, build from an opening hook to a clear payoff.
- text_hook_vi: Write a natural Vietnamese on-screen line with diacritics.
  Follow the retention skill and keep each overlay within its word limit.
- capcut_transition: Suggest a recognizable CapCut transition or a simple edit
  such as Hard Cut. Treat it as the transition into this scene and write None
  for the opening scene.
- capcut_effect: Suggest a simple CapCut effect that fits the available time,
  or write None when the shot works best cleanly.
- visual_prompt: Follow the analog photography skill and reserve quiet
  central-left space for the overlay. Keep a consistent look across scenes.
"""


def director_agent_node(state: AgentState) -> DirectorUpdate:
    """Return a validated blueprint whose scenes map to the input slots."""
    theme = state.get("theme", "").strip()
    if not theme:
        raise ValueError("Director requires a non-empty theme.")
    slots = state.get("slots")
    if not slots:
        raise ValueError("Director requires beat slots from the beat analyzer.")

    brief_data = {"theme": theme, "slots": [slot.model_dump() for slot in slots]}
    if visual_style := state.get("visual_style"):
        brief_data["visual_style"] = visual_style
    brief = json.dumps(brief_data, ensure_ascii=False)
    system_prompt = "\n\n".join((
        SYSTEM_PROMPT,
        load_skill("analog_film_photography.md"),
        load_skill("retention_copywriting.md"),
    ))
    logger.info("Requesting a blueprint for %d beat slots from 9router", len(slots))
    client = build_9router_client(timeout=180)
    try:
        director = client.with_structured_output(
            TemplateBlueprint, method="function_calling"
        )
        blueprint = director.invoke([("system", system_prompt), ("human", brief)])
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
