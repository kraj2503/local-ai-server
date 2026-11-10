from functools import lru_cache

from app.core.config import get_settings
from app.providers.ollama import OllamaProvider
from app.services.chat_service import ChatService


@lru_cache
def get_chat_service() -> ChatService:

    settings = get_settings()
    provider = OllamaProvider(settings=settings)

    return ChatService(provider=provider, settings=settings)
