import uuid

from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.memory import Memory


class MemoryRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def create(
        self,
        *,
        content: str,
        embedding: list[float],
        category: str = "general",
        importance: float = 0.5,
        source_conversation_id: uuid.UUID | None = None,
    ) -> Memory:
        memory = Memory(
            content=content,
            embedding=embedding,
            category=category,
            importance=importance,
            source_conversation_id=source_conversation_id,
        )

        self.session.add(memory)
        await self.session.flush()

        return memory

    async def search(
        self,
        embedding: list[float],
        *,
        limit: int = 5,
        min_similarity: float = 0.40,
    ) -> list[tuple[Memory, float]]:
        distance = Memory.embedding.cosine_distance(embedding)

        statement = (
            select(
                Memory,
                (1 - distance).label("similarity"),
            )
            .where(
                Memory.is_active.is_(True),
                distance <= 1 - min_similarity,
            )
            .order_by(distance)
            .limit(limit)
        )

        result = await self.session.execute(statement)

        return [(memory, float(similarity)) for memory, similarity in result.all()]

    async def list_all(self) -> list[Memory]:
        statement = select(Memory).order_by(Memory.created_at.desc())

        result = await self.session.execute(statement)

        return list(result.scalars().all())

    async def get_by_id(
        self,
        memory_id: uuid.UUID,
    ) -> Memory | None:
        statement = select(Memory).where(Memory.id == memory_id)

        result = await self.session.execute(statement)

        return result.scalar_one_or_none()

    async def delete(
        self,
        memory_id: uuid.UUID,
    ) -> bool:
        memory = await self.get_by_id(memory_id)

        if memory is None:
            return False

        await self.session.delete(memory)
        await self.session.flush()

        return True


    async def find_similar_active(
        self,
        embedding: list[float],
        *,
        limit: int = 5,
        min_similarity: float = 0.65,
    ) -> list[tuple[Memory, float]]:

        distance = Memory.embedding.cosine_distance(embedding)

        statement = (
            select(
                Memory,
                (1 - distance).label("similarity"),
            )
            .where(
                Memory.is_active.is_(True),
                distance <= 1 - min_similarity,
            )
            .order_by(distance)
            .limit(limit)
        )

        result = await self.session.execute(statement)

        return [(memory, float(similarity)) for memory, similarity in result.all()]


    async def supersede(
        self,
        old_memory_id: uuid.UUID,
        replacement_id: uuid.UUID,
    ) -> bool:

        statement = select(Memory).where(
            Memory.id == old_memory_id,
            Memory.is_active.is_(True),
        )

        result = await self.session.execute(statement)
        memory = result.scalar_one_or_none()

        if memory is None:
            return False

        memory.is_active = False
        memory.superseded_by_id = replacement_id
        memory.superseded_at = func.now()

        await self.session.flush()

        return True


    async def deactivate(
        self,
        memory_id: uuid.UUID,
    ) -> bool:

        memory = await self.get_by_id(memory_id)

        if memory is None or not memory.is_active:
            return False

        memory.is_active = False

        await self.session.flush()

        return True
    