from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.conversation_repository import ConversationRepository
from app.repositories.message_repository import MessageRepository
from app.services.exceptions import ConversationNotFoundError


class ConversationService:
    def __init__(self, session: AsyncSession):
        self.session = session
        self.conversations = ConversationRepository(session)
        self.messages = MessageRepository(session)
    
    async def list_conversations(self, offset: int = 0, limit: int = 50):
        conversations = await self.conversations.list_all(
            offset=offset,
            limit=limit,
        )

        total = await self.conversations.count_all()

        return {
            "conversations": conversations,
            "total": total,
        }

    async def get_conversation(self, conversation_id: UUID):
        conversation = await self.conversations.get_by_id(conversation_id)

        if conversation is None:
            raise ConversationNotFoundError("Conversation does not exist")

        messages = await self.messages.list_by_conversation(conversation_id)

        return {
            "conversation": conversation,
            "messages": messages,
        }

    async def delete_conversation(self, conversation_id: UUID):
        conversation = await self.conversations.get_by_id(conversation_id)

        if conversation is None:
            raise ConversationNotFoundError("Conversation does not exist")

        await self.conversations.delete(conversation)

        await self.session.commit()
