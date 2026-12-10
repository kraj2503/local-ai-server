from typing import AsyncIterator

from langchain_core.messages import BaseMessage
from langchain_ollama import ChatOllama

from app.core.config import Settings
from app.providers.exceptions import LLMGenerationError


class OllamaProvider:
    def __init__(self, settings: Settings):
        self.base_url = settings.ollama_base_url
        self.settings = settings

    def _get_model(
        self,
        model: str,
        temperature: float,
        reasoning: bool | str,
        num_predict: int | None = None,
        num_ctx: int | None = None,
    ) -> ChatOllama:
        return ChatOllama(
            base_url=self.base_url,
            model=model,
            temperature=temperature,
            reasoning=reasoning,
            num_ctx=num_ctx if num_ctx is not None else self._get_context_length(model),
            num_predict=(
                num_predict if num_predict is not None else self.settings.num_predict
            ),
        )

    def _get_reasoning(self, model: str) -> bool | str:
        return self.settings.model_reasoning.get(model, False)

    def get_model(
        self,
        model: str,
        temperature: float,
        reasoning: bool | str | None = None,
        num_predict: int | None = None,
    ) -> ChatOllama:
        """Return an unbound Ollama model for direct generation."""
        selected_reasoning = (
            reasoning if reasoning is not None else self._get_reasoning(model)
        )
        return self._get_model(
            model,
            temperature,
            selected_reasoning,
            num_predict,
        )

    def _get_context_length(self, model: str) -> int:
        context_lengths = {
            "qwen3.5:4b": 100_000,
            "qwen3:8b": 40_960,
        }
        return context_lengths.get(model, 8192)
    def bind_tools(
        self,
        tools,
        *,
        model: str,
        temperature: float,
        reasoning: bool | str | None = None,
        num_predict: int | None = None,
    ):
        """Return an Ollama chat model with native structured tool calling enabled."""
        selected_reasoning = (
            reasoning if reasoning is not None else self._get_reasoning(model)
        )
        llm = self._get_model(model, temperature, selected_reasoning, num_predict)
        return llm.bind_tools(tools)

    async def generate(
        self,
        messages: list[BaseMessage],
        *,
        model: str,
        temperature: float,
        reasoning: bool | str | None = None,
        num_predict: int | None = None,
        num_ctx: int | None = None,
    ) -> str:
        selected_reasoning = (
            reasoning if reasoning is not None else self._get_reasoning(model)
        )
        llm = self._get_model(model, temperature, selected_reasoning, num_predict, num_ctx)

        try:
            response = await llm.ainvoke(messages)

            if not isinstance(response.content, str):
                raise LLMGenerationError("Ollama returned a non-text response")

            answer = response.content.strip()

            if not answer:
                metadata = response.response_metadata or {}
                reason = metadata.get("done_reason", "unknown")

                raise LLMGenerationError(
                    f"Ollama returned an empty answer. " f"Completion reason: {reason}"
                )

            return response.content

        except LLMGenerationError:
            raise
        except Exception as exc:
            raise LLMGenerationError("Ollama generation failed") from exc

    async def stream(
        self,
        messages: list[BaseMessage],
        *,
        model: str,
        temperature: float,
        reasoning: bool | str | None = None,
        num_predict: int | None = None,
    ) -> AsyncIterator[dict[str, str]]:
        selected_reasoning = (
            reasoning if reasoning is not None else self._get_reasoning(model)
        )
        llm = self._get_model(model, temperature, selected_reasoning, num_predict)

        answer_parts: list[str] = []

        try:
            async for chunk in llm.astream(messages):
                additional_kwargs = chunk.additional_kwargs or {}

                reasoning_content = additional_kwargs.get("reasoning_content")

                if isinstance(reasoning_content, str) and reasoning_content:
                    yield {
                        "type": "thinking",
                        "content": reasoning_content,
                    }

                if isinstance(chunk.content, str) and chunk.content:
                    answer_parts.append(chunk.content)

                    yield {
                        "type": "token",
                        "content": chunk.content,
                    }

            if not "".join(answer_parts).strip():
                raise LLMGenerationError(
                    "Ollama completed without generating a final answer"
                )

        except LLMGenerationError:
            raise
        except Exception as exc:
            raise LLMGenerationError("Ollama streaming failed") from exc
