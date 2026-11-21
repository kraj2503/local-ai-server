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
        reasoning: bool,
    ) -> ChatOllama:
        return ChatOllama(
            base_url=self.base_url,
            model=model,
            temperature=temperature,
            reasoning=reasoning,
        )

    def _get_reasoning(self, model: str) -> bool:
        return self.settings.model_reasoning.get(model, False)

    async def generate(
        self,
        messages: list[BaseMessage],
        *,
        model: str,
        temperature: float,
    ) -> str:
        reasoning = self._get_reasoning(model)
        llm = self._get_model(model, temperature, reasoning)

        try:
            response = await llm.ainvoke(messages)

            if not isinstance(response.content, str):
                raise LLMGenerationError("Expected a text response")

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
    ) -> AsyncIterator[dict[str, str]]:
        reasoning = self._get_reasoning(model)
        llm = self._get_model(model, temperature, reasoning)

        try:
            async for chunk in llm.astream(messages):

                reasoning_content = (
                    chunk.additional_kwargs.get("reasoning_content")
                    if chunk.additional_kwargs
                    else None
                )

                if isinstance(reasoning_content, str) and reasoning_content:
                    yield {
                        "type": "thinking",
                        "content": reasoning_content,
                    }

                if isinstance(chunk.content, str) and chunk.content:
                    yield {
                        "type": "token",
                        "content": chunk.content,
                    }

        except Exception as exc:
            raise LLMGenerationError("Ollama streaming failed") from exc
