import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Message


class MessageRepository:

    def __init__(self, session: AsyncSession):
        self.session = session

    async def create(
        self,
        conversation_id: uuid.UUID,
        role: str,
        content: str,
    ) -> Message:
        message = Message(
            conversation_id=conversation_id,
            role=role,
            content=content,
        )

        self.session.add(message)
        await self.session.flush()

        return message

    async def list_by_conversation(
        self,
        conversation_id: uuid.UUID,
        offset: int = 0,
        limit: int = 100,
    ) -> list[Message]:
        result = await self.session.execute(
            select(Message)
            .where(Message.conversation_id == conversation_id)
            .order_by(
                Message.created_at.desc(),
                Message.id.desc(),
            )
            .offset(offset)
            .limit(limit)
        )

        # Fetch the latest messages, then restore chronological order.
        messages = list(result.scalars().all())
        messages.reverse()

        return messages
