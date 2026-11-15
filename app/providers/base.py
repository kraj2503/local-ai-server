from typing import AsyncIterator, Protocol

from langchain_core.messages import BaseMessage


class LLMProvider(Protocol):

    async def generate(
        self,
        messages: list[BaseMessage],
        *,
        model: str,
        temperature: float,
    ) -> str: ...

    def stream(
        self,
        messages: list[BaseMessage],
        *,
        model: str,
        temperature: float,
    ) -> AsyncIterator[dict[str, str]]: ...
