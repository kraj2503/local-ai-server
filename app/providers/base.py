from typing import AsyncIterator, Protocol

from langchain_core.messages import BaseMessage


class LLMProvider(Protocol):
    async def generate(
        self,
        messages: list[BaseMessage],
        *,
        model: str,
        temperature: float,
        reasoning: bool | str | None = None,
        num_predict: int | None = None,
    ) -> str: ...

    def stream(
        self,
        messages: list[BaseMessage],
        *,
        model: str,
        temperature: float,
        reasoning: bool | str | None = None,
        num_predict: int | None = None,
    ) -> AsyncIterator[dict[str, str]]: ...
