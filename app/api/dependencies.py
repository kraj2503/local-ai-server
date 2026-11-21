from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.session import get_db_session
from app.memory.extractor import MemoryExtractor
from app.memory.policy import MemoryPolicy
from app.providers.ollama import OllamaProvider
from app.services.chat_service import ChatService
from app.services.conversation_service import ConversationService
from app.services.memory_service import MemoryService


def get_chat_service(
    session: AsyncSession = Depends(get_db_session),
) -> ChatService:
    settings = get_settings()

    provider = OllamaProvider(settings=settings)

    memory_extractor = (
        MemoryExtractor(settings) if settings.memory_extraction_enabled else None
    )

    memory_policy = MemoryPolicy()

    memory_service = MemoryService(
        session=session,
        settings=settings,
    )

    return ChatService(
        provider=provider,
        settings=settings,
        session=session,
        memory_extractor=memory_extractor,
        memory_policy=memory_policy,
        memory_service=memory_service,
    )


def get_conversation_service(
    session: AsyncSession = Depends(get_db_session),
) -> ConversationService:
    return ConversationService(session=session)


def get_memory_service(
    session: AsyncSession = Depends(get_db_session),
) -> MemoryService:
    settings = get_settings()

    return MemoryService(
        session=session,
        settings=settings,
    )
