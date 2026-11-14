from uuid import uuid4
from app.schemas.chat import ChatRequest, ChatResponse
from app.core.config import Settings
from app.providers.base import LLMProvider
from typing import AsyncIterator
from app.providers.exceptions import LLMProviderError


class ChatService:

    def __init__(self, provider: LLMProvider, settings: Settings):
        self.provider = provider
        self.settings = settings

    async def process_chat(self, request: ChatRequest) -> ChatResponse:

        conversation_id = request.conversation_id

        if conversation_id is None:
            conversation_id = uuid4()

        model = request.model or self.settings.default_model

        temperature = (
            request.temperature
            if request.temperature is not None
            else self.settings.default_temperature
        )

        generated_message = await self.provider.generate(
            request.message, model=model, temperature=temperature
        )

        return ChatResponse(
            conversation_id=conversation_id,
            message=generated_message,
            model=model,
            status="completed",
        )

    async def stream_chat(self, request: ChatRequest) -> AsyncIterator[dict]:

        conversation_id = request.conversation_id or uuid4()
        model = request.model or self.settings.default_model

        temperature = (
            request.temperature
            if request.temperature is not None
            else self.settings.default_temperature
        )

        yield {
            "event": "start",
            "conversation_id": str(conversation_id),
            "model": model,
        }

        try:
            async for chunk in self.provider.stream(
                    request.message,
                    model=model,
                    temperature=temperature,
                ):  
                yield {
                    "event": chunk["type"],
                    "content": chunk["content"],
                }
        except LLMProviderError:
            yield {
                "event": "error",
                "message": "AI generation failed. Please try again.",
            }
            return

        yield {"event": "done", "conversation_id": str(conversation_id)}
