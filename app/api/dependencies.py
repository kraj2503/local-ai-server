from functools import lru_cache
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.config import get_settings
from app.providers.ollama import OllamaProvider
from app.services.chat_service import ChatService
from fastapi import Depends
from app.db.session import get_db_session
from app.services.conversation_service import ConversationService

@lru_cache
def get_chat_service(session: AsyncSession = Depends(get_db_session)) -> ChatService:

    settings = get_settings()
    provider = OllamaProvider(settings=settings)

    return ChatService(provider=provider, settings=settings, session=session)


def get_conversation_service(
    session: AsyncSession = Depends(get_db_session),
) -> ConversationService:
    return ConversationService(session=session)
