from typing import Annotated, TypedDict
from langchain_core.messages import AIMessage, AIMessageChunk, AnyMessage, ToolMessage
from langchain_core.messages.utils import message_chunk_to_message
from langgraph.config import get_stream_writer
from langgraph.graph import END, StateGraph
from langgraph.graph.message import add_messages
from langgraph.prebuilt import ToolNode


class AgentState(TypedDict):
    messages: Annotated[list[AnyMessage], add_messages]


class HomeAIAgent:
    """Bounded LangGraph tool-calling loop for the local assistant."""

    def __init__(
        self, model, tools, recursion_limit: int = 12, requires_tool: bool = False
    ):
        self.tools = tools
        self.recursion_limit = recursion_limit
        self.requires_tool = requires_tool
        self.tool_calls_executed = False
        # The provider binds the tools so model-specific options stay centralized.
        self.model = model
        self.graph = self._build_graph()

    def _build_graph(self):
        workflow = StateGraph(AgentState)

        async def call_model(state: AgentState):
            try:
                writer = get_stream_writer()
            except Exception:
                writer = None
            accumulated = None
            async for chunk in self.model.astream(state["messages"]):
                reasoning = (getattr(chunk, "additional_kwargs", None) or {}).get(
                    "reasoning_content"
                )
                if isinstance(reasoning, str) and reasoning:
                    if writer is not None:
                        try:
                            writer({"event": "thinking", "content": reasoning})
                        except Exception:
                            # Non-streaming ainvoke may not have a custom stream writer.
                            pass
                accumulated = chunk if accumulated is None else accumulated + chunk

            if accumulated is None:
                raise RuntimeError("The model returned no response chunks.")
            response = (
                message_chunk_to_message(accumulated)
                if isinstance(accumulated, AIMessageChunk)
                else accumulated
            )
            return {"messages": [response]}

        def route_after_model(state: AgentState):
            last = state["messages"][-1]
            if isinstance(last, AIMessage) and last.tool_calls:
                return "tools"
            return END

        workflow.add_node("agent", call_model)
        workflow.add_node("tools", ToolNode(self.tools, handle_tool_errors=True))
        workflow.set_entry_point("agent")
        workflow.add_conditional_edges(
            "agent",
            route_after_model,
            {"tools": "tools", END: END},
        )
        workflow.add_edge("tools", "agent")
        return workflow.compile()

    async def ainvoke(self, messages):
        result = await self.graph.ainvoke(
            {"messages": messages},
            config={"recursion_limit": self.recursion_limit},
        )
        self.tool_calls_executed = any(
            isinstance(message, ToolMessage) for message in result["messages"]
        )
        return result["messages"][-1]

    async def astream_events(self, messages):
        """Yield live provider reasoning, tool activity, and the final answer."""
        self.tool_calls_executed = False
        async for mode, chunk in self.graph.astream(
            {"messages": messages},
            config={"recursion_limit": self.recursion_limit},
            stream_mode=["updates", "custom"],
        ):
            if mode == "custom":
                if isinstance(chunk, dict) and chunk.get("event") == "thinking":
                    yield chunk
                continue

            if mode != "updates":
                continue

            for node_name, node_update in chunk.items():
                node_messages = node_update.get("messages", [])
                if not node_messages:
                    continue
                last = node_messages[-1]

                if node_name == "agent":
                    if isinstance(last, AIMessage) and last.tool_calls:
                        for call in last.tool_calls:
                            yield {
                                "event": "tool_start",
                                "name": call.get("name", "tool"),
                            }
                    else:
                        content = last.content
                        if isinstance(content, str) and content:
                            yield {"event": "token", "content": content}
                        elif content:
                            yield {"event": "token", "content": str(content)}

                elif node_name == "tools":
                    for tool_message in node_messages:
                        self.tool_calls_executed = True
                        yield {
                            "event": "tool_result",
                            "name": getattr(tool_message, "name", None) or "tool",
                            "message": str(tool_message.content),
                        }
