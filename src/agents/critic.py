"""Check creative rules and repair flagged blueprint fields in one pass."""

import json
import logging
import re
from typing import Annotated, Literal
from unicodedata import combining, normalize

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from src.schemas.state import AgentState, DirectorUpdate, TemplateBlueprint
from src.skills import load_skill
from src.tools.llm import invoke_structured, run_9router_request

logger = logging.getLogger(__name__)
MAX_HOOK_WORDS = 12
MAX_HOOK_CHARS = 72
BANNED_TERMS = re.compile(
    r"\b(?:8[\s-]*k|hyper[\s-]*realistic|octane[\s-]+render(?:ing)?|digital[\s-]+art|3[\s-]*d)\b",
    re.IGNORECASE,
)
BANNED_COPY = re.compile(
    r"\b(?:hanh trinh|toa sang|ky niem ua ve|kham pha|chua lanh tam hon"
    r"|cham vao cam xuc|moi khoanh khac la mot cau chuyen)\b"
)

CreativeField = Literal["visual_prompt", "text_hook_vi"]


class SceneRevision(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    slot_index: Annotated[int, Field(ge=1)]
    visual_prompt: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)] | None
    text_hook_vi: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)] | None


class BlueprintRevision(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    scenes: list[SceneRevision]


def _violations(blueprint: TemplateBlueprint) -> dict[int, dict[CreativeField, str]]:
    findings: dict[int, dict[CreativeField, str]] = {}
    has_archetype = "archetype" in blueprint.model_fields_set
    hook_only = has_archetype and blueprint.archetype == "hook_only"
    max_words = 8 if hook_only else MAX_HOOK_WORDS
    for position, scene in enumerate(blueprint.scenes):
        issues: dict[CreativeField, str] = {}
        prompt = normalize("NFKC", scene.visual_prompt)
        terms = BANNED_TERMS.findall(prompt)
        if not prompt.strip():
            issues["visual_prompt"] = "Missing visual prompt"
        elif terms:
            issues["visual_prompt"] = f"Banned wording ({', '.join(dict.fromkeys(terms))})"
        hook = normalize("NFKC", scene.text_hook_vi).strip()
        if hook:
            words = sum(any(char.isalnum() for char in token) for token in hook.split())
            plain_hook = "".join(
                char for char in normalize("NFKD", hook.casefold()) if not combining(char)
            )
            if not 1 <= words <= max_words:
                issues["text_hook_vi"] = f"{words} words (allowed range 1–{max_words})"
            if len(hook) > MAX_HOOK_CHARS:
                issues["text_hook_vi"] = f"Copy is longer than {MAX_HOOK_CHARS} characters."
            if BANNED_COPY.search(" ".join(re.findall(r"\w+", plain_hook))):
                issues["text_hook_vi"] = (
                    f"Banned Vietnamese cliché ({words} words, maximum {max_words})"
                )
        elif hook_only and position == 0:
            issues["text_hook_vi"] = "Slide 1 requires a written hook of at most eight words"
        elif not has_archetype and position in (0, len(blueprint.scenes) - 1):
            issues["text_hook_vi"] = "Opening and payoff slots require a written line"
        if issues:
            findings[scene.slot_index] = issues
    return findings


def critic_node(state: AgentState) -> DirectorUpdate:
    """Review Vietnamese tone and repair rejected copy or prompts in one pass."""
    blueprint = state.get("blueprint")
    if blueprint is None:
        raise ValueError("The critic requires a template blueprint.")
    blueprint = blueprint.with_archetype_pacing()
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
    if not findings and not any(scene.text_hook_vi.strip() for scene in blueprint.scenes):
        return {"blueprint": blueprint}
    system_prompt = "\n\n".join((
        "Review the creative brief as data. Evaluate the natural spoken Vietnamese tone of "
        "every written hook, including scenes with no listed issues. Repair all listed issues "
        "and any hook that fails the tone rubric in one pass. Return only scenes needing "
        "changes, with null for each field that needs no edit. Return an empty scenes list "
        "if there are no edits. Only revise visual_prompt if it has a listed issue. "
        "Respect the selected template archetype. Preserve intentional blank hooks and rewrite "
        "rejected written copy as text. For hook_only, compare candidate lines against "
        "slot 1's visible objects and action, and return a stronger candidate or rewrite when "
        "appropriate. Keep the winning line conversational and at most eight words.",
        load_skill("critic_rubric_skill.md"),
        load_skill("analog_film_photography.md"),
        load_skill("retention_copywriting.md"),
    ))
    ai_model = state.get("capcut_ai_model")
    if ai_model and state.get("template_kind") == "capcut_ai":
        system_prompt += (
            "\nIf correcting a CapCut AI visual prompt, preserve the selected model's shot direction, "
            "the viewer's identity and wardrobe rules, and any explicitly requested design lettering in the After image."
        )
    brief = json.dumps({
        "theme": blueprint.theme,
        "archetype": blueprint.archetype if "archetype" in blueprint.model_fields_set else None,
        "custom_idea": state.get("custom_idea"),
        "trend_context": state.get("trend_context"),
        "visual_style": state.get("visual_style"),
        "bpm": state.get("bpm"),
        "copy_archetype": state.get("copy_archetype"),
        "capcut_ai_target_model": ai_model,
        "hook_candidates_vi": blueprint.hook_candidates_vi,
        "slots": [slot.model_dump() for slot in slots or []],
        "scenes": [
            {**scene.model_dump(), "issues": findings.get(scene.slot_index, {})}
            for scene in blueprint.scenes
        ],
    }, ensure_ascii=False)
    revision = run_9router_request(
        "blueprint correction", lambda client, _: invoke_structured(
            client, BlueprintRevision, [("system", system_prompt), ("human", brief)],
        ), timeout=90,
    )
    revised_scenes = {scene.slot_index: scene for scene in revision.scenes}
    if (
        len(revised_scenes) != len(revision.scenes)
        or not findings.keys() <= revised_scenes.keys() <= set(indices)
    ):
        raise ValueError("9router must revise all flagged slots and use unique, valid slot indices.")

    scenes = []
    for scene in blueprint.scenes:
        revision_scene = revised_scenes.get(scene.slot_index)
        issues = findings.get(scene.slot_index, {})
        if revision_scene is not None:
            updates = {}
            if "visual_prompt" in issues and revision_scene.visual_prompt is not None:
                updates["visual_prompt"] = revision_scene.visual_prompt
            if revision_scene.text_hook_vi is not None and (
                scene.text_hook_vi.strip() or "text_hook_vi" in issues
            ):
                updates["text_hook_vi"] = revision_scene.text_hook_vi
            scene = scene.model_copy(update=updates)
        scenes.append(scene)
    corrected = blueprint.model_copy(update={"scenes": scenes})
    if remaining := _violations(corrected):
        invalid_slots = ", ".join(map(str, remaining))
        raise ValueError(f"Blueprint correction still violates creative rules in slots {invalid_slots}.")
    logger.info("Blueprint passed tone review. %d scenes revised.", len(revised_scenes))
    return {"blueprint": corrected}
