from typing import AsyncIterator

from langchain_ollama import ChatOllama

from app.core.config import Settings
from app.providers.exceptions import LLMGenerationError


class OllamaProvider:

    def __init__(self, settings: Settings):
        self.base_url = settings.ollama_base_url

    def _get_model(self, model: str, temperature: float) -> ChatOllama:
        return ChatOllama(
            base_url=self.base_url,
            model=model,
            temperature=temperature,
            reasoning=True,
        )

    async def generate(
        self,
        prompt: str,
        *,
        model: str,
        temperature: float,
    ) -> str:

        llm = self._get_model(model, temperature)

        try:
            response = await llm.ainvoke(prompt)
            if not isinstance(response.content, str):
                raise LLMGenerationError("Expected a text response")

            return response.content

        except LLMGenerationError:
            raise

        except Exception as exc:
            raise LLMGenerationError("Ollama generation failed") from exc

    async def stream(
        self,
        prompt: str,
        *,
        model: str,
        temperature: float,
    ) -> AsyncIterator[dict[str, str]]:

        llm = self._get_model(model, temperature)

        try:
            async for chunk in llm.astream(prompt):

                reasoning = (
                    chunk.additional_kwargs.get("reasoning_content")
                    if chunk.additional_kwargs
                    else None
                )

                if isinstance(reasoning, str) and reasoning:
                    yield {
                        "type": "thinking",
                        "content": reasoning,
                    }

                if isinstance(chunk.content, str) and chunk.content:
                    yield {
                        "type": "token",
                        "content": chunk.content,
                    }

        except Exception as exc:
            raise LLMGenerationError("Ollama streaming failed") from exc
