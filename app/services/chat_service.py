from uuid import UUID
from typing import AsyncIterator

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.providers.base import LLMProvider
from app.providers.exceptions import LLMProviderError
from app.repositories.conversation_repository import ConversationRepository
from app.repositories.message_repository import MessageRepository
from app.schemas.chat import ChatRequest, ChatResponse
from app.services.exceptions import ConversationNotFoundError

SYSTEM_PROMPT = """
You are a helpful, accurate, privacy-conscious personal AI assistant.
Use the conversation history to maintain context.
Be clear and concise.
If you do not know something, say so.
"""


class ChatService:
    def __init__(
        self,
        provider: LLMProvider,
        settings: Settings,
        session: AsyncSession,
    ):
        self.provider = provider
        self.settings = settings
        self.session = session

        self.conversations = ConversationRepository(session)
        self.messages = MessageRepository(session)

    async def _save_user_message(
        self,
        request: ChatRequest,
    ) -> tuple[UUID, list[dict[str, str]]]:

        async with self.session.begin():
            history = []

            if request.conversation_id is None:
                conversation = await self.conversations.create(
                    title=request.message[:80]
                )

            else:
                conversation = await self.conversations.get_by_id(
                    request.conversation_id
                )

                if conversation is None:
                    raise ConversationNotFoundError("Conversation does not exist")

                previous_messages = await self.messages.list_by_conversation(
                    conversation.id
                )

                history = [
                    {
                        "role": message.role,
                        "content": message.content,
                    }
                    for message in previous_messages
                ]

            await self.messages.create(
                conversation_id=conversation.id,
                role="user",
                content=request.message,
            )

            await self.conversations.touch(conversation.id)

            conversation_id = conversation.id

        return conversation_id, history

    async def _save_assistant_message(
        self,
        conversation_id: UUID,
        content: str,
    ) -> None:

        async with self.session.begin():
            await self.messages.create(
                conversation_id=conversation_id,
                role="assistant",
                content=content,
            )

            await self.conversations.touch(conversation_id)

    def _build_messages(
        self,
        history: list[dict[str, str]],
        current_message: str,
    ):
        messages = [SystemMessage(content=SYSTEM_PROMPT)]

        for message in history:
            if message["role"] == "user":
                messages.append(HumanMessage(content=message["content"]))

            elif message["role"] == "assistant":
                messages.append(AIMessage(content=message["content"]))

        messages.append(HumanMessage(content=current_message))

        return messages

    async def process_chat(
        self,
        request: ChatRequest,
    ) -> ChatResponse:

        conversation_id, history = await self._save_user_message(request)

        model = request.model or self.settings.default_model

        temperature = (
            request.temperature
            if request.temperature is not None
            else self.settings.default_temperature
        )

        messages = self._build_messages(history, request.message)

        generated_message = await self.provider.generate(
            messages,
            model=model,
            temperature=temperature,
        )

        await self._save_assistant_message(
            conversation_id,
            generated_message,
        )

        return ChatResponse(
            conversation_id=conversation_id,
            message=generated_message,
            model=model,
            status="completed",
        )

    async def stream_chat(
        self,
        request: ChatRequest,
    ) -> AsyncIterator[dict]:

        conversation_id, history = await self._save_user_message(request)

        model = request.model or self.settings.default_model

        temperature = (
            request.temperature
            if request.temperature is not None
            else self.settings.default_temperature
        )

        messages = self._build_messages(history, request.message)

        yield {
            "event": "start",
            "conversation_id": str(conversation_id),
            "model": model,
        }

        answer_parts: list[str] = []
        thinking_parts: list[str] = []
        # thinking_notified = False

        try:
            async for chunk in self.provider.stream(
                messages,
                model=model,
                temperature=temperature,
            ):
                chunk_type = chunk["type"]
                content = chunk["content"]

                # Never send raw internal reasoning to the UI.
                # Show a useful status instead.
                if chunk_type == "thinking":
                    thinking_parts.append(content)
                    
                    yield {
                        "event": "thinking",
                        "content": content,
                    }

                # if not thinking_notified:
                #     yield {
                #         "event": "activity",
                #         "status": "in_progress",
                #         "message": "Model is working through the problem.",
                #     }
                #     thinking_notified = True

                # continue

                if chunk_type == "token":
                    answer_parts.append(content)

                    yield {
                        "event": "token",
                        "content": content,
                    }

        except LLMProviderError:
            yield {
                "event": "error",
                "message": "AI generation failed. Please try again.",
            }
            return

        generated_message = "".join(answer_parts)

        if generated_message:
            await self._save_assistant_message(
                conversation_id,
                generated_message,
            )

        yield {
            "event": "done",
            "conversation_id": str(conversation_id),
        }
