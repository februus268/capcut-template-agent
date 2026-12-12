"""The production LangGraph workflow for CapCut template bundles."""

from typing import Literal

from filelock import FileLock, Timeout
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from src.agents import trend_hunter
from src.agents.critic import critic_node
from src.agents.director_agent import director_agent_node
from src.schemas.state import AgentState, DeliveryUpdate
from src.tools.asset_builder import asset_builder_node
from src.tools.beat_analyzer import beat_analyzer_node
from src.tools.packager import packager_delivery_node


def _start_node(state: AgentState) -> Literal["trend_hunter", "beat_analyzer"]:
    audio = state.get("audio_path")
    theme = state.get("theme", "").strip()
    if bool(audio) != bool(theme):
        raise ValueError("Manual mode requires both an audio path and a theme.")
    return "beat_analyzer" if audio else "trend_hunter"


def _deliver(state: AgentState) -> DeliveryUpdate:
    delivery = packager_delivery_node(state)
    if track := state.get("trend_track"):
        try:
            trend_hunter.mark_trend_processed(track)
        except (ValueError, OSError) as exc:
            raise RuntimeError(
                f"Telegram delivered message {delivery['telegram_message_id']}, "
                f"but the trend history could not be updated: {exc}"
            ) from exc
    return delivery


def build_workflow() -> CompiledStateGraph:
    """Compile the manual and autonomous paths through the pipeline."""
    graph = StateGraph(AgentState)
    graph.add_node("trend_hunter", trend_hunter.trend_hunter_node)
    graph.add_node("beat_analyzer", beat_analyzer_node)
    graph.add_node("director", director_agent_node)
    graph.add_node("critic", critic_node)
    graph.add_node("asset_builder", asset_builder_node)
    graph.add_node("packager_delivery", _deliver)
    graph.add_conditional_edges(START, _start_node)
    graph.add_edge("trend_hunter", "beat_analyzer")
    graph.add_edge("beat_analyzer", "director")
    graph.add_edge("director", "critic")
    graph.add_edge("critic", "asset_builder")
    graph.add_edge("asset_builder", "packager_delivery")
    graph.add_edge("packager_delivery", END)
    return graph.compile()


def run_workflow(state: AgentState) -> AgentState:
    """Serialize automatic runs that share the MP3 and trend history."""
    start = _start_node(state)
    workflow = build_workflow()
    if start == "beat_analyzer":
        return workflow.invoke(state)

    history_dir = trend_hunter.PROCESSED_TRENDS_PATH.parent
    history_dir.mkdir(parents=True, exist_ok=True)
    try:
        with FileLock(history_dir / "trend_hunter.lock", timeout=0):
            return workflow.invoke(state)
    except Timeout as exc:
        raise RuntimeError("An autonomous run is already in progress.") from exc
