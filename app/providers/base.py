from typing import Protocol


class LLMProvider(Protocol):

    async def generate(self, prompt: str, *, model: str, temperature: float) -> str: ...
