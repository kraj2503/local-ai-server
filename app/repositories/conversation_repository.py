import uuid

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Conversation
from sqlalchemy import func, select

class ConversationRepository:

    def __init__(self, session: AsyncSession):
        self.session = session

    async def create(
        self,
        title: str | None = None,
        *,
        model: str | None = None,
        temperature: float | None = None,
        reasoning: bool | str | None = None,
        num_predict: int | None = None,
    ) -> Conversation:
        conversation = Conversation(
            title=title,
            model=model,
            temperature=temperature,
            reasoning=reasoning,
            num_predict=num_predict,
        )

        self.session.add(conversation)
        await self.session.flush()

        return conversation

    async def get_by_id(
        self,
        conversation_id: uuid.UUID,
    ) -> Conversation | None:
        result = await self.session.execute(
            select(Conversation).where(Conversation.id == conversation_id)
        )

        return result.scalar_one_or_none()

    async def count_all(self) -> int:
        result = await self.session.execute(
            select(func.count()).select_from(Conversation)
        )
        return result.scalar_one()
    async def list_all(
        self,
        offset: int = 0,
        limit: int = 50,
    ) -> list[Conversation]:
        result = await self.session.execute(
            select(Conversation)
            .order_by(Conversation.updated_at.desc())
            .offset(offset)
            .limit(limit)
        )

        return list(result.scalars().all())

    async def touch(
        self,
        conversation_id: uuid.UUID,
    ) -> None:
        await self.session.execute(
            update(Conversation)
            .where(Conversation.id == conversation_id)
            .values(updated_at=func.now())
        )

    async def delete(
        self,
        conversation: Conversation,
    ) -> None:
        await self.session.delete(conversation)
        await self.session.flush()
