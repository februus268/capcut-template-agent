"""The production LangGraph workflow for CapCut template bundles."""

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from src.agents.director_agent import director_agent_node
from src.schemas.state import AgentState
from src.tools.asset_builder import asset_builder_node
from src.tools.beat_analyzer import beat_analyzer_node
from src.tools.packager import packager_delivery_node


def build_workflow() -> CompiledStateGraph:
    """Compile the four production nodes in pipeline order."""
    graph = StateGraph(AgentState)
    graph.add_node("beat_analyzer", beat_analyzer_node)
    graph.add_node("director", director_agent_node)
    graph.add_node("asset_builder", asset_builder_node)
    graph.add_node("packager_delivery", packager_delivery_node)
    graph.add_edge(START, "beat_analyzer")
    graph.add_edge("beat_analyzer", "director")
    graph.add_edge("director", "asset_builder")
    graph.add_edge("asset_builder", "packager_delivery")
    graph.add_edge("packager_delivery", END)
    return graph.compile()
