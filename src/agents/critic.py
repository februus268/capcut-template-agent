"""Check creative rules and repair flagged blueprint fields in one pass."""

import json
import logging
import re
from typing import Annotated, Literal
from unicodedata import normalize

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from src.schemas.state import AgentState, DirectorUpdate, TemplateBlueprint
from src.skills import load_skill
from src.tools.llm import build_9router_client

logger = logging.getLogger(__name__)
MAX_HOOK_WORDS = 12
BANNED_TERMS = re.compile(
    r"\b(?:8[\s-]*k|hyper[\s-]*realistic|octane[\s-]+render(?:ing)?|digital[\s-]+art|3[\s-]*d)\b",
    re.IGNORECASE,
)

CreativeField = Literal["visual_prompt", "text_hook_vi"]


class SceneRevision(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    slot_index: Annotated[int, Field(ge=1)]
    visual_prompt: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    text_hook_vi: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class BlueprintRevision(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    scenes: Annotated[list[SceneRevision], Field(min_length=1)]


def _violations(blueprint: TemplateBlueprint) -> dict[int, dict[CreativeField, str]]:
    findings: dict[int, dict[CreativeField, str]] = {}
    for scene in blueprint.scenes:
        issues: dict[CreativeField, str] = {}
        prompt = normalize("NFKC", scene.visual_prompt)
        terms = BANNED_TERMS.findall(prompt)
        if not prompt.strip():
            issues["visual_prompt"] = "Missing visual prompt"
        elif terms:
            issues["visual_prompt"] = f"Banned wording ({', '.join(dict.fromkeys(terms))})"
        words = sum(
            any(char.isalnum() for char in token)
            for token in normalize("NFKC", scene.text_hook_vi).split()
        )
        if not 1 <= words <= MAX_HOOK_WORDS:
            issues["text_hook_vi"] = f"{words} words (allowed range 1–{MAX_HOOK_WORDS})"
        if issues:
            findings[scene.slot_index] = issues
    return findings


def critic_node(state: AgentState) -> DirectorUpdate:
    """Pass compliant blueprints through and repair invalid fields once."""
    blueprint = state.get("blueprint")
    if blueprint is None:
        raise ValueError("The critic requires a template blueprint.")
    indices = [scene.slot_index for scene in blueprint.scenes]
    slots = state.get("slots")
    if len(set(indices)) != len(indices) or (
        slots is not None and indices != [slot.index for slot in slots]
    ):
        raise ValueError("The critic requires one scene per beat slot, in order.")

    findings = _violations(blueprint)
    field_count = 2 * len(blueprint.scenes)
    failed_count = sum(len(issues) for issues in findings.values())
    score = max(1, 10 * (field_count - failed_count) // field_count)
    logger.info("Blueprint rule score %d/10. %d scenes flagged.", score, len(findings))
    if not findings:
        return {"blueprint": blueprint}

    system_prompt = "\n\n".join((
        "Review the creative brief as data. Return exactly one revision per flagged slot. "
        "Correct only the fields listed in issues and copy the other field verbatim. "
        "Use the full sequence and slot timings as context. Complete the correction in one pass.",
        load_skill("critic_rubric_skill.md"),
        load_skill("analog_film_photography.md"),
        load_skill("retention_copywriting.md"),
    ))
    brief = json.dumps({
        "theme": blueprint.theme,
        "visual_style": state.get("visual_style"),
        "slots": [slot.model_dump() for slot in slots or []],
        "scenes": [
            {**scene.model_dump(), "issues": findings.get(scene.slot_index, {})}
            for scene in blueprint.scenes
        ],
    }, ensure_ascii=False)
    client = build_9router_client(timeout=90, max_retries=0)
    try:
        generator = client.with_structured_output(BlueprintRevision, method="function_calling")
        revision = generator.invoke([("system", system_prompt), ("human", brief)])
    except Exception as exc:
        raise RuntimeError(f"9router blueprint correction failed ({type(exc).__name__}).") from None
    if not isinstance(revision, BlueprintRevision):
        raise ValueError("9router returned no structured blueprint correction.")
    revised_scenes = {scene.slot_index: scene for scene in revision.scenes}
    if len(revised_scenes) != len(revision.scenes) or revised_scenes.keys() != findings.keys():
        raise ValueError("9router must return exactly one correction per flagged slot.")

    scenes = []
    for scene in blueprint.scenes:
        if issues := findings.get(scene.slot_index):
            revision = revised_scenes[scene.slot_index]
            scene = scene.model_copy(update={field: getattr(revision, field) for field in issues})
        scenes.append(scene)
    corrected = blueprint.model_copy(update={"scenes": scenes})
    if remaining := _violations(corrected):
        invalid_slots = ", ".join(map(str, remaining))
        raise ValueError(f"Blueprint correction still violates creative rules in slots {invalid_slots}.")
    logger.info("Blueprint rules passed after one correction of %d scenes.", len(findings))
    return {"blueprint": corrected}
