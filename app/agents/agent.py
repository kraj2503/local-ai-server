from typing import Annotated, TypedDict
from langchain_core.messages import (
    AIMessage,
    AIMessageChunk,
    AnyMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.messages.utils import message_chunk_to_message
from langgraph.config import get_stream_writer
from langgraph.graph import END, StateGraph
from langgraph.graph.message import add_messages
from langgraph.prebuilt import ToolNode
import logging

logger = logging.getLogger(__name__)

class AgentState(TypedDict):
    messages: Annotated[list[AnyMessage], add_messages]


class HomeAIAgent:
    """Bounded LangGraph tool-calling loop for the local assistant."""

    def __init__(
        self,
        model,
        tools,
        recursion_limit: int = 12,
        requires_tool: bool = False,
        recovery_model=None,
    ):
        self.tools = tools
        self.recursion_limit = recursion_limit
        self.requires_tool = requires_tool
        self.recovery_model = recovery_model
        self.tool_calls_executed = False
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
            logger.info(
                "LLM response details | tool_calls=%s | tool_names=%s | "
                "content_type=%s | content_chars=%s | usage=%s | metadata=%s",
                bool(getattr(response, "tool_calls", None)),
                [
                    call.get("name")
                    for call in (getattr(response, "tool_calls", None) or [])
                ],
                type(response.content).__name__,
                len(response.content) if isinstance(response.content, str) else -1,
                getattr(response, "usage_metadata", None),
                getattr(response, "response_metadata", None),
            )
            metadata = getattr(response, "response_metadata", {}) or {}

            logger.info(
                "LLM generation completed | model=%s | done_reason=%s | "
                "eval_count=%s | content_chars=%s",
                metadata.get("model"),
                metadata.get("done_reason"),
                metadata.get("eval_count"),
                len(response.content) if isinstance(response.content, str) else -1,
            )

            return {"messages": [response]}

        async def recover_answer(state: AgentState):
            writer = None

            try:
                writer = get_stream_writer()
            except Exception:
                pass

            recovery_prompt = SystemMessage(
                content=(
                    "Produce a complete user-facing answer using the conversation "
                    "and available tool results. Tool execution is disabled. "
                    "Do not request more tools. If evidence is insufficient, "
                    "explain what is known and what remains uncertain. "
                    "Never claim an action succeeded unless the tool results confirm it."
                )
            )

            recovery_messages = [recovery_prompt, *state["messages"]]
            accumulated = None

            async for chunk in self.recovery_model.astream(recovery_messages):
                reasoning = (
                    getattr(chunk, "additional_kwargs", None) or {}
                ).get("reasoning_content")

                if isinstance(reasoning, str) and reasoning and writer is not None:
                    writer({"event": "thinking", "content": reasoning})

                accumulated = chunk if accumulated is None else accumulated + chunk

            if accumulated is None:
                raise RuntimeError("Recovery model returned no response chunks.")

            response = (
                message_chunk_to_message(accumulated)
                if isinstance(accumulated, AIMessageChunk)
                else accumulated
            )

            return {"messages": [response]}

        def has_answer(message):
            content = getattr(message, "content", "")

            if isinstance(content, list):
                return any(
                    (
                        isinstance(block, str) and block.strip()
                    )
                    or (
                        isinstance(block, dict)
                        and isinstance(block.get("text"), str)
                        and block["text"].strip()
                    )
                    for block in content
                )
            if isinstance(content, str):
                return bool(content.strip())

            return bool(content)

        def route_after_model(state: AgentState):
            last = state["messages"][-1]

            if isinstance(last, AIMessage) and last.tool_calls:
                return "tools"

            if has_answer(last):
                return END

            if self.recovery_model is not None:
                return "recovery"

            return END

        workflow.add_node("agent", call_model)
        workflow.add_node("tools", ToolNode(self.tools, handle_tool_errors=True))

        if self.recovery_model is not None:
            workflow.add_node("recovery", recover_answer)

        workflow.set_entry_point("agent")

        routes = {"tools": "tools", END: END}

        if self.recovery_model is not None:
            routes["recovery"] = "recovery"

        workflow.add_conditional_edges(
            "agent",
            route_after_model,
            routes,
        )

        workflow.add_edge("tools", "agent")

        if self.recovery_model is not None:
            workflow.add_edge("recovery", END)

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

                if node_name in ("agent", "recovery"):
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
