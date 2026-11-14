from typing import Protocol, AsyncIterator

class LLMProvider(Protocol):

    async def generate(self, prompt: str, *, model: str, temperature: float) -> str: ...

    def stream(
        self, prompt: str, *, model: str, temperature: float
    ) -> AsyncIterator[str]: ...
