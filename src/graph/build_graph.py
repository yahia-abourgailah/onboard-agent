"""Assembly and invocation of the agent graph.

Both entry points are async: the graph's work is almost entirely waiting on
the model and on Postgres, so async keeps a slow completion from occupying a
worker thread for its whole duration.
"""

from collections.abc import AsyncIterator
from functools import lru_cache
from typing import Any

from langchain_core.messages import ToolMessage
from langchain_core.runnables import Runnable, RunnableConfig
from langgraph.graph import END, START, StateGraph
from langgraph.prebuilt import ToolNode, tools_condition

from graph.nodes import call_llm, input_guard
from graph.state import AgentState
from memory.checkpointer import get_checkpointer
from tools import tools
from tools.navigation_tool import NAVIGATION_TOOL_NAME, parse_floor_map


def _route_after_guard(state: AgentState) -> str:
    return END if state.get("injection_flagged") else "llm"


# Typed as the Runnable interface the compiled graph exposes (invoke/stream).
# This stays stable across langgraph versions, unlike CompiledStateGraph's
# generic arity.
@lru_cache(maxsize=1)
def get_graph() -> Runnable[Any, Any]:
    graph_builder = StateGraph(AgentState)

    graph_builder.add_node("input_guard", input_guard)
    graph_builder.add_node("llm", call_llm)
    graph_builder.add_node("tools", ToolNode(tools))

    graph_builder.add_edge(START, "input_guard")
    graph_builder.add_conditional_edges("input_guard", _route_after_guard, {"llm": "llm", END: END})
    graph_builder.add_conditional_edges("llm", tools_condition)
    graph_builder.add_edge("tools", "llm")

    return graph_builder.compile(checkpointer=get_checkpointer())


async def invoke_graph(question: str, thread_id: str) -> dict[str, Any]:
    config = RunnableConfig(configurable={"thread_id": thread_id})
    # Only pass the NEW message — the checkpointer restores everything before it.
    result: dict[str, Any] = await get_graph().ainvoke(
        {"messages": [{"role": "user", "content": question}]},
        config=config,
    )
    return result


async def stream_graph_events(question: str, thread_id: str) -> AsyncIterator[dict[str, object]]:
    """Yield streamable events from the agent graph.

    Three kinds come out:
      {"type": "token", "content": ...}  incremental text of the reply
      {"type": "floor_map", ...}         the navigation tool's map payload,
                                         identical to /chat's `floor_map`
      {"type": "usage", ...}             token counts for the finished turn

    The tool result is emitted as soon as the tool runs, which is *before* the
    model has finished describing the route — so a client can render the map
    while the surrounding text is still arriving.
    """
    config = RunnableConfig(configurable={"thread_id": thread_id})
    usage: dict[str, Any] | None = None

    async for chunk, metadata in get_graph().astream(
        {"messages": [{"role": "user", "content": question}]},
        config=config,
        stream_mode="messages",
    ):
        node = metadata.get("langgraph_node")

        if node == "tools":
            if (
                isinstance(chunk, ToolMessage)
                and chunk.name == NAVIGATION_TOOL_NAME
                and isinstance(chunk.content, str)
            ):
                payload = parse_floor_map(chunk.content)
                if payload is not None:
                    yield payload
            continue

        if node != "llm":
            continue

        # Usage arrives on the final chunk of a completion. Captured here and
        # emitted at the end so the streaming path reports cost like /chat
        # does — previously it reported nothing at all.
        chunk_usage = getattr(chunk, "usage_metadata", None)
        if chunk_usage:
            usage = dict(chunk_usage)

        content = chunk.content
        if isinstance(content, str) and content:
            yield {"type": "token", "content": content}

    if usage is not None:
        yield {"type": "usage", **usage}
