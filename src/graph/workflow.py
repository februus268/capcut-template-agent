"""The production LangGraph workflow for CapCut template bundles."""

import logging
from collections.abc import Callable
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

from filelock import FileLock, Timeout
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from src.agents import trend_hunter
from src.agents.critic import critic_node
from src.agents.director_agent import director_agent_node
from src.schemas.state import AgentState, BeatSlot, DeliveryUpdate
from src.tools.asset_builder import DEFAULT_OUTPUT_DIR, _prepare_audio, asset_builder_node, prepare_lyric_background
from src.tools.beat_analyzer import beat_analyzer_node, resize_image_slots
from src.tools.capcut_ai import choose_capcut_ai_media, single_photo_slots
from src.tools.capcut_draft import export_draft
from src.tools.edit_planner import select_edit
from src.tools.lyrics import align_lyrics
from src.tools.packager import packager_delivery_node, resume_delivery
from src.tools.run_checkpoint import load_render_checkpoint, new_run_directory, read_delivery, save_render_checkpoint
from src.tools.timeline import FPS, build_timeline

logger = logging.getLogger(__name__)
StageObserver = Callable[[str, Literal["running", "done", "failed"]], None]


def _render_node(state: AgentState) -> Literal["asset_builder", "capcut_draft"]:
    return "capcut_draft" if state.get("draft_root") else "asset_builder"


def _needs_image_review(state: AgentState) -> bool:
    return bool(state.get("review_image_count") and not state.get("approved_image_count")
                and not state.get("lyric_background_source")
                and state.get("template_kind") != "capcut_ai")


def _needs_music_review(state: AgentState) -> bool:
    return bool(state.get("review_music") and not state.get("approved_music"))


def _start_node(state: AgentState) -> Literal[
    "trend_hunter", "beat_analyzer", "asset_builder", "capcut_draft", "director", "input_review"
]:
    if state.get("run_dir") and state.get("slots") and _after_analysis(state) == "input_review":
        return "input_review"
    if state.get("asset_dir") and state.get("run_dir") and state.get("blueprint"):
        return _render_node(state)
    if state.get("run_dir") and state.get("slots") and (state.get("review_image_count") or state.get("review_music")):
        return "director"
    audio = state.get("audio_path")
    theme = state.get("theme", "").strip()
    if bool(audio) != bool(theme):
        raise ValueError("Manual mode requires both an audio path and a theme.")
    if audio and (state.get("custom_url", "").strip() or state.get("custom_idea", "").strip()):
        raise ValueError("Custom trend inputs require the trend hunter rather than a local MP3.")
    return "beat_analyzer" if audio else "trend_hunter"


def _deliver(state: AgentState) -> DeliveryUpdate:
    delivery = packager_delivery_node(state)
    _record_success(state, delivery)
    return delivery


def _record_success(state: AgentState, delivery: DeliveryUpdate) -> None:
    track = state.get("trend_track")
    if track and not state.get("custom_url", "").strip():
        try:
            trend_hunter.mark_trend_processed(track, state.get("audio_fingerprint"))
        except (ValueError, OSError) as exc:
            raise RuntimeError(
                f"Telegram delivered message {delivery['telegram_message_id']}, "
                f"but the trend history could not be updated: {exc}"
            ) from exc
    if directory := state.get("run_dir"):
        try:
            (directory / "source.mp3").unlink(missing_ok=True)
            if source := state.get("lyric_background_source"):
                if source.parent == directory and source.name in {"lyric-source.mp4", "lyric-source.mov"}:
                    source.unlink(missing_ok=True)
        except OSError as exc:
            logger.warning("Could not remove the delivered run's audio snapshot (%s).", type(exc).__name__)


def _checkpoint(state: AgentState) -> AgentState:
    update = save_render_checkpoint(state, DEFAULT_OUTPUT_DIR)
    logger.info("Saved render checkpoint. Resume with --resume \"%s\".", update["run_dir"])
    return update


def _review_blueprint(state: AgentState) -> AgentState:
    reviewed = critic_node(state)
    return {**reviewed, **select_edit({**state, **reviewed})}


def _after_analysis(state: AgentState) -> Literal["input_review", "director"]:
    return "input_review" if _needs_music_review(state) or _needs_image_review(state) else "director"


def _analyze_for_template(state: AgentState) -> AgentState:
    analysis: AgentState = {**beat_analyzer_node(state)}
    if state.get("lyric_background_source") and not state.get("lyric_cues"):
        raise ValueError("Mẫu lyric một clip cần lời bài hát có mốc thời gian (LRC hoặc SRT).")
    if cues := state.get("lyric_cues"):
        slots = analysis["slots"]
        start, end = slots[0].start_time, slots[-1].end_time
        if not align_lyrics(cues, start, end, FPS, round((end - start) * FPS)):
            raise ValueError("Đoạn nhạc được chọn không có câu hát nào trong tệp lời. Kiểm tra link và mốc thời gian.")
    if state.get("lyric_background_source"):
        if state.get("template_kind") == "capcut_ai":
            raise ValueError("Mẫu lyric một clip thuộc Mẫu thường.")
        start, end = analysis["slots"][0].start_time, analysis["slots"][-1].end_time
        analysis.update(slots=[BeatSlot(index=1, start_time=start, end_time=end, duration=end-start)],
                        cut_timestamps=[], forced_archetype="lyric_vibe")
    elif state.get("template_kind") == "capcut_ai":
        drop = analysis.get("main_drop_timestamp")
        media = choose_capcut_ai_media(state)
        slots = single_photo_slots(analysis["slots"], drop, beats=analysis.get("strong_beat_timestamps"), media_kind=media)
        analysis.update(slots=slots, cut_timestamps=[slots[1].start_time],
                        forced_archetype="ai_transformation", capcut_ai_media=media)
        if drop != slots[1].start_time:
            analysis["main_drop_timestamp"] = None
    return analysis


def _build_draft(state: AgentState) -> AgentState:
    slots = state["slots"]
    run_directory = state["run_dir"]
    target_root = state["draft_root"]
    name = f"CapCut-{run_directory.name}"
    existing = target_root / name
    # A resumed run can reuse its own completed draft after the atomic directory move.
    if all((existing / filename).is_file() for filename in ("draft_content.json", "draft_meta_info.json", "timeline.json")):
        return {"capcut_draft_path": existing}
    with TemporaryDirectory(dir=run_directory, prefix=".draft-audio-") as temp:
        audio = _prepare_audio(Path(state["audio_path"]), Path(temp), slots[0].start_time, slots[-1].end_time)
        timeline = build_timeline(slots, state["blueprint"], audio.name, state)
        source = state.get("lyric_background_source")
        video = prepare_lyric_background(source, Path(temp), timeline.slots[-1].end_frame) if source else None
        draft = export_draft(timeline, target_root, name, audio, background_video=video)
    return {"capcut_draft_path": draft}


def build_workflow(on_stage: StageObserver | None = None) -> CompiledStateGraph:
    """Compile the manual and trend-hunter paths through the pipeline."""
    graph = StateGraph(AgentState)
    def add(name: str, node: Callable[[AgentState], object]) -> None:
        if on_stage is None:
            graph.add_node(name, node)
            return

        def tracked(state: AgentState):
            on_stage(name, "running")
            try:
                update = node(state)
            except Exception:
                on_stage(name, "failed")
                raise
            on_stage(name, "done")
            return update

        graph.add_node(name, tracked)

    add("trend_hunter", trend_hunter.trend_hunter_node)
    add("beat_analyzer", _analyze_for_template)
    graph.add_node("input_review", _checkpoint)
    add("director", director_agent_node)
    add("critic", _review_blueprint)
    add("checkpoint", _checkpoint)
    add("asset_builder", asset_builder_node)
    add("capcut_draft", _build_draft)
    add("packager_delivery", _deliver)
    graph.add_conditional_edges(START, _start_node)
    graph.add_edge("trend_hunter", "beat_analyzer")
    graph.add_conditional_edges("beat_analyzer", _after_analysis)
    graph.add_edge("input_review", END)
    graph.add_edge("director", "critic")
    graph.add_edge("critic", "checkpoint")
    graph.add_conditional_edges("checkpoint", _render_node)
    graph.add_edge("asset_builder", "packager_delivery")
    graph.add_edge("capcut_draft", END)
    graph.add_edge("packager_delivery", END)
    return graph.compile()


def run_workflow(
    state: AgentState, *, on_stage: StageObserver | None = None, approve_image_count: int | None = None,
    approve_music: bool = False,
) -> AgentState:
    """Serialize trend-hunter runs that share the working MP3 and history."""
    workflow = build_workflow(on_stage)

    def invoke(current: AgentState) -> AgentState:
        directory = current.get("run_dir")
        if approve_music or approve_image_count is not None:
            if directory is None:
                raise ValueError("Không tìm thấy lượt chờ duyệt.")
            # Read under the run lock so an approval cannot overwrite a completed review.
            reviewed = load_render_checkpoint(directory)
            if reviewed.get("blueprint"):
                raise ValueError("Lượt này đã qua bước duyệt.")
            if approve_music:
                if not _needs_music_review(reviewed) or not reviewed.get("slots"):
                    raise ValueError("Lượt này không chờ duyệt nhạc.")
                reviewed["approved_music"] = True
            if approve_image_count is not None:
                if not _needs_image_review(reviewed):
                    raise ValueError("Lượt này không chờ duyệt số ảnh.")
                reviewed.update(resize_image_slots(reviewed, approve_image_count), approved_image_count=approve_image_count)
            current = {**reviewed, "open_capcut_after_delivery": current.get("open_capcut_after_delivery", False)}
            current.update(save_render_checkpoint(current, DEFAULT_OUTPUT_DIR))
        if directory and (record := read_delivery(directory)) is not None:
            if on_stage:
                on_stage("packager_delivery", "running")
            try:
                delivery = resume_delivery(current, record)
                _record_success(current, delivery)
            except Exception:
                if on_stage:
                    on_stage("packager_delivery", "failed")
                raise
            if on_stage:
                on_stage("packager_delivery", "done")
            return {**current, **delivery}
        return workflow.invoke(current)

    directory = state.get("run_dir")
    if directory and (directory / "state.json").is_file():
        open_capcut = state.get("open_capcut_after_delivery", False)
        state = load_render_checkpoint(directory)
        if open_capcut:
            state["open_capcut_after_delivery"] = True
    if (_start_node(state) != "trend_hunter") and not state.get("trend_track"):
        if directory is None:
            directory = new_run_directory(Path(state.get("output_dir", DEFAULT_OUTPUT_DIR)).resolve())
            state = {**state, "run_dir": directory}
        with FileLock(directory / ".run.lock", timeout=0):
            return invoke(state)

    history_dir = trend_hunter.PROCESSED_TRENDS_PATH.parent
    history_dir.mkdir(parents=True, exist_ok=True)
    try:
        with FileLock(history_dir / "trend_hunter.lock", timeout=0):
            return invoke(state)
    except Timeout as exc:
        raise RuntimeError("A trend-hunter run is already in progress.") from exc
