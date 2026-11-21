import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.memory.embeddings import EmbeddingService
from app.repositories.memory_repository import MemoryRepository
from app.repositories.conversation_repository import ConversationRepository

class MemoryService:
    def __init__(
        self,
        session: AsyncSession,
        settings: Settings,
    ):
        self.repository = MemoryRepository(session)
        self.embeddings = EmbeddingService(settings)
        self.session = session
        self.embeddings_settings = settings
        self.conversation_repository = ConversationRepository(session)
         
    async def save_memory(
        self,
        content: str,
        *,
        category: str = "general",
        importance: float = 0.5,
        source_conversation_id: uuid.UUID | None = None,
    ):
        content = content.strip()

        if not content:
            raise ValueError("Memory content cannot be empty.")

        if not 0 <= importance <= 1:
            raise ValueError("Importance must be between 0 and 1.")
       
        if source_conversation_id is not None:
            conversation = await self.conversation_repository.get_by_id(
                source_conversation_id
            )

            if conversation is None:
                raise ValueError("Source conversation does not exist.")
        
        vector = await self.embeddings.embed_text(content)

        try:
            memory = await self.repository.create(
                content=content,
                embedding=vector,
                category=category,
                importance=importance,
                source_conversation_id=source_conversation_id,
            )

            await self.session.commit()
            await self.session.refresh(memory)

            return memory

        except Exception:
            await self.session.rollback()
            raise

    async def search_memories(
        self,
        query: str,
        *,
        limit: int | None = None,
        min_similarity: float | None = None,
    ):
        query = query.strip()

        if not query:
            return []

        settings = self.embeddings_settings

        vector = await self.embeddings.embed_text(query)

        return await self.repository.search(
            vector,
            limit=limit or settings.memory_top_k,
            min_similarity=(
                min_similarity
                if min_similarity is not None
                else settings.memory_min_similarity
            ),
        )

    async def list_memories(self):
        return await self.repository.list_all()

    async def delete_memory(self, memory_id: uuid.UUID) -> bool:
        try:
            deleted = await self.repository.delete(memory_id)

            if deleted:
                await self.session.commit()

            return deleted

        except Exception:
            await self.session.rollback()
            raise
