import json
import logging

from fastapi import APIRouter, Depends, status
from fastapi.responses import StreamingResponse

from app.api.dependencies import get_chat_service
from app.core.config import get_settings
from app.schemas.chat import ChatRequest, ChatResponse
from app.services.chat_service import ChatService
from app.services.chat_action_service import ChatActionService

router = APIRouter()
logger = logging.getLogger(__name__)


async def handle_chat_action(
    request: ChatRequest,
    service: ChatService,
) -> ChatResponse | None:

    if not hasattr(service, "session"):
        return None

    settings = get_settings()

    action_service = ChatActionService(
        service.session,
        default_timezone=getattr(
            settings,
            "default_timezone",
            "Asia/Kolkata",
        ),
    )

    action = action_service.parse(request.message)

    # Incomplete reminder requests are clarified deterministically so the
    # parsed schedule is preserved. Complete actions go through the LLM agent.
    if action is None or action.kind != "clarify":
        return None

    conversation_id, _, generation_settings = await service._save_user_message(request)

    # Anchor relative scheduling to the persisted user-message timestamp so
    # the next turn can reconstruct precisely the same deadline.
    persisted_messages = await service.messages.list_by_conversation(
        conversation_id, limit=1
    )
    if persisted_messages:
        action = (
            action_service.parse(
                request.message,
                reference_time=persisted_messages[-1].created_at,
            )
            or action
        )

    try:
        response_text = await action_service.execute(
            action,
            conversation_id,
        )
    except Exception:
        logger.exception("Chat scheduling action failed.")
        response_text = (
            "I couldn't complete that scheduling action. " "Please try again."
        )

    await service._save_assistant_message(
        conversation_id,
        response_text,
    )

    return ChatResponse(
        conversation_id=conversation_id,
        message=response_text,
        model=generation_settings["model"],
        status="completed",
    )


@router.post(
    "/chat",
    status_code=status.HTTP_200_OK,
    response_model=ChatResponse,
)
async def chat(
    request: ChatRequest,
    service: ChatService = Depends(get_chat_service),
) -> ChatResponse:

    action_response = await handle_chat_action(request, service)

    if action_response is not None:
        return action_response

    return await service.process_chat(request)


@router.post(
    "/chat/stream",
    status_code=status.HTTP_200_OK,
)
async def stream_chat(
    request: ChatRequest,
    service: ChatService = Depends(get_chat_service),
):

    action_response = await handle_chat_action(request, service)

    if action_response is not None:

        async def action_event_generator():
            yield (
                "event: token\n"
                f"data: {json.dumps({'token': action_response.message, 'content': action_response.message})}\n\n"
            )

            yield (
                "event: done\n"
                f"data: {json.dumps(action_response.model_dump(mode='json'))}\n\n"
            )

        return StreamingResponse(
            action_event_generator(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
                "Connection": "keep-alive",
            },
        )

    async def event_generator():
        async for event in service.stream_chat(request):
            event_name = event["event"]
            payload = {key: value for key, value in event.items() if key != "event"}

            yield (f"event: {event_name}\n" f"data: {json.dumps(payload)}\n\n")

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )
