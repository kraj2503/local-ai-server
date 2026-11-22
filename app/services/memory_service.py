import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.memory.embeddings import EmbeddingService
from app.memory.reconciler import MemoryReconciler
from app.repositories.memory_repository import MemoryRepository
from app.repositories.conversation_repository import ConversationRepository
from app.schemas.memory_reconciliation import ReconciliationAction


class MemoryService:
    def __init__(
        self,
        session: AsyncSession,
        settings: Settings,
    ):
        self.repository = MemoryRepository(session)
        self.embeddings = EmbeddingService(settings)
        self.reconciler = MemoryReconciler(settings)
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
        commit: bool = True,
    ):
        content = content.strip()

        if not content:
            raise ValueError("Memory content cannot be empty.")

        if not 0 <= importance <= 1:
            raise ValueError("Importance must be between 0 and 1.")

        try:
            if source_conversation_id is not None:
                conversation = await self.conversation_repository.get_by_id(
                    source_conversation_id
                )

                if conversation is None:
                    raise ValueError("Source conversation does not exist.")

            vector = await self.embeddings.embed_text(content)

            candidates = await self.repository.find_similar_active(
                vector,
                limit=5,
                min_similarity=0.65,
            )

            existing_memories = [
                {
                    "id": str(memory.id),
                    "content": memory.content,
                    "category": memory.category,
                    "similarity": round(float(similarity), 3),
                }
                for memory, similarity in candidates
            ]

            decision = await self.reconciler.compare(
                content,
                existing_memories,
            )

            target = next(
                (
                    memory
                    for memory, _ in candidates
                    if str(memory.id) == str(decision.target_memory_id)
                ),
                None,
            )

            # Existing memory already contains the same information.
            if decision.action == ReconciliationAction.DUPLICATE:
                if target is None:
                    raise ValueError("Reconciler selected an invalid duplicate target.")

                if commit:
                    await self.session.commit()

                return target

            # An update must reference a valid existing memory.
            if decision.action == ReconciliationAction.UPDATE:
                if target is None:
                    raise ValueError("Reconciler selected an invalid update target.")

            elif decision.action != ReconciliationAction.INDEPENDENT:
                raise ValueError("Invalid memory reconciliation action.")

            # Create the new memory.
            new_memory = await self.repository.create(
                content=content,
                embedding=vector,
                category=category,
                importance=importance,
                source_conversation_id=source_conversation_id,
            )

            # Retire the old memory when replacing outdated information.
            if decision.action == ReconciliationAction.UPDATE:
                superseded = await self.repository.supersede(
                    target.id,
                    new_memory.id,
                )

                if not superseded:
                    raise RuntimeError("Could not supersede the existing memory.")

            # Transaction ownership:
            # - commit=True: MemoryService commits normally.
            # - commit=False: Caller controls the transaction.
            if commit:
                await self.session.commit()
                await self.session.refresh(new_memory)
            else:
                await self.session.flush()

            return new_memory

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
