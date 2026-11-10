from app.providers.base import LLMProvider


class MockLLMProvider:

    async def generate(self, prompt: str, *, model: str, temperature: float) -> str:

        return f"Mock AI response to: {prompt}"
