from typing import AsyncIterator

from langchain_core.messages import BaseMessage

from app.providers.base import LLMProvider


class MockLLMProvider:
    async def generate(
        self,
        messages: list[BaseMessage],
        *,
        model: str,
        temperature: float,
    ) -> str:
        user_message = self._get_latest_user_message(messages)
        return f"Mock AI response to: {user_message}"

    async def stream(
        self,
        messages: list[BaseMessage],
        *,
        model: str,
        temperature: float,
    ) -> AsyncIterator[dict[str, str]]:
        response = await self.generate(
            messages,
            model=model,
            temperature=temperature,
        )

        for word in response.split(" "):
            yield {
                "type": "token",
                "content": word + " ",
            }

    @staticmethod
    def _get_latest_user_message(messages: list[BaseMessage]) -> str:
        for message in reversed(messages):
            if message.type == "human":
                content = message.content
                return content if isinstance(content, str) else str(content)

        return ""
