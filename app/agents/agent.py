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
        recursion_limit: int = 20,
        max_tool_calls: int = 6,
        requires_tool: bool = False,
        recovery_model=None,
    ):
        self.tools = tools
        self.recursion_limit = recursion_limit
        self.max_tool_calls = max_tool_calls
        self.requires_tool = requires_tool
        self.recovery_model = recovery_model
        self.tool_calls_executed = False
        self.model = model
        self.graph = self._build_graph()

    def _build_graph(self):
        workflow = StateGraph(AgentState)

        async def call_model(state: AgentState):
            message_chars = []

            for index, message in enumerate(state["messages"]):
                content = getattr(message, "content", "")

                if isinstance(content, str):
                    content_length = len(content)
                else:
                    content_length = len(str(content))

                message_info = {
                    "index": index,
                    "type": type(message).__name__,
                    "name": getattr(message, "name", None),
                    "chars": content_length,
                }

                message_chars.append(message_info)

            logger.info(
                "Agent context breakdown | messages=%d | total_chars=%d | details=%s",
                len(message_chars),
                sum(item["chars"] for item in message_chars),
                message_chars,
            )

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
                    "and successfully returned tool results. Tool execution is "
                    "disabled. Do not request more tools. If evidence is "
                    "insufficient, explain what is known and what remains "
                    "uncertain. Never claim an action succeeded unless the "
                    "tool results confirm it. Answer the user's original question."
                )
            )

            # Copy the conversation so we don't modify the graph state.
            conversation_messages = list(state["messages"])

            # Remove an assistant tool-call message if its tools were never run.
            if (
                conversation_messages
                and isinstance(conversation_messages[-1], AIMessage)
                and conversation_messages[-1].tool_calls
            ):
                unfinished = conversation_messages.pop()

                logger.warning(
                    "Recovery removed unfinished tool call | tool_names=%s",
                    [call.get("name") for call in unfinished.tool_calls],
                )

            recovery_messages = [
                recovery_prompt,
                *conversation_messages,
            ]

            total_chars = sum(
                (
                    len(message.content)
                    if isinstance(message.content, str)
                    else len(str(message.content))
                )
                for message in recovery_messages
            )

            logger.info(
                "Recovery started | messages=%d | chars=%d | model=%s",
                len(recovery_messages),
                total_chars,
                getattr(self.recovery_model, "model", "unknown"),
            )

            accumulated = None

            async for chunk in self.recovery_model.astream(recovery_messages):
                reasoning = (getattr(chunk, "additional_kwargs", None) or {}).get(
                    "reasoning_content"
                )

                if isinstance(reasoning, str) and reasoning and writer is not None:
                    try:
                        writer(
                            {
                                "event": "thinking",
                                "content": reasoning,
                            }
                        )
                    except Exception:
                        logger.exception("Could not stream recovery reasoning.")

                accumulated = chunk if accumulated is None else accumulated + chunk

            if accumulated is None:
                raise RuntimeError("Recovery model returned no response chunks.")

            response = (
                message_chunk_to_message(accumulated)
                if isinstance(accumulated, AIMessageChunk)
                else accumulated
            )

            metadata = getattr(response, "response_metadata", {}) or {}

            content = response.content
            content_chars = (
                len(content) if isinstance(content, str) else len(str(content))
            )

            logger.info(
                "Recovery completed | model=%s | done_reason=%s | "
                "eval_count=%s | content_chars=%d | usage=%s",
                metadata.get("model"),
                metadata.get("done_reason"),
                metadata.get("eval_count"),
                content_chars,
                getattr(response, "usage_metadata", None),
            )

            if not has_answer(response):
                raise RuntimeError(
                    "Recovery model completed without producing an answer."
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
                tool_call_count = sum(
                    len(message.tool_calls)
                    for message in state["messages"]
                    if isinstance(message, AIMessage)
                )

                logger.info(
                    "Agent tool budget | used=%d | maximum=%d",
                    tool_call_count,
                    self.max_tool_calls,
                )

                if tool_call_count > self.max_tool_calls:
                    logger.warning(
                        "Tool-call budget exceeded. Routing to recovery."
                    )

                    if self.recovery_model is not None:
                        return "recovery"

                    return END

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
            isinstance(message, ToolMessage)
            and getattr(message, "name", None)
            in {
                "create_reminder",
                "list_reminders",
                "cancel_reminder",
                "list_smart_home_devices",
                "get_smart_home_status",
                "control_smart_home_device",
            }
            for message in result["messages"]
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
                    logger.info(
                        "Agent stream update | node=%s | message_type=%s | "
                        "content_type=%s | content_chars=%d | tool_calls=%d",
                        node_name,
                        type(last).__name__,
                        type(last.content).__name__,
                        (
                            len(last.content)
                            if isinstance(last.content, str)
                            else len(str(last.content))
                        ),
                        len(getattr(last, "tool_calls", None) or []),
                        )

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
                        if getattr(tool_message, "name", None) in {
                            "create_reminder",
                            "list_reminders",
                            "cancel_reminder",
                            "list_smart_home_devices",
                            "get_smart_home_status",
                            "control_smart_home_device",
                        }:
                            self.tool_calls_executed = True

                        yield {
                            "event": "tool_result",
                            "name": getattr(tool_message, "name", None) or "tool",
                            "message": str(tool_message.content),
                        }
