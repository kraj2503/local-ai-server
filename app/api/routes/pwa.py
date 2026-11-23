import secrets
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.pwa_auth import (
    COOKIE_NAME,
    create_session_token,
    require_pwa_session,
    verify_same_origin,
)
from app.db.session import get_db_session
from app.schemas.notification import NotificationResponse
from app.schemas.push_subscription import (
    PushSubscriptionCreate,
    PushSubscriptionResponse,
)
from app.services.notification_service import NotificationService
import json
from app.api.routes.chat import handle_chat_action
from fastapi import Query, status
from fastapi.responses import StreamingResponse

from app.api.dependencies import (
    get_chat_service,
    get_conversation_service,
)
from app.schemas.chat import ChatRequest, ChatResponse
from app.schemas.conversation import ConversationListResponse
from app.services.chat_service import ChatService
from app.services.conversation_service import ConversationService
from app.schemas.model import ModelListResponse
from app.services.model_service import (
    ModelDiscoveryError,
    ModelService,
)

router = APIRouter(prefix="/pwa", tags=["PWA"])


class PairRequest(BaseModel):
    pairing_code: str = Field(min_length=16, max_length=256)


@router.post("/auth/pair")
async def pair_device(
    payload: PairRequest,
    request: Request,
    response: Response,
):
    verify_same_origin(request)

    settings = get_settings()

    if settings.pwa_pairing_token is None:
        raise HTTPException(
            status_code=503,
            detail="PWA pairing is not configured.",
        )

    expected = settings.pwa_pairing_token.get_secret_value()

    if not secrets.compare_digest(payload.pairing_code, expected):
        raise HTTPException(
            status_code=401,
            detail="Invalid pairing code.",
        )

    token, max_age = create_session_token()

    response.set_cookie(
        key=COOKIE_NAME,
        value=token,
        max_age=max_age,
        httponly=True,
        secure=True,
        samesite="strict",
        path="/pwa",
    )

    return {
        "status": "paired",
        "expires_in": max_age,
    }


@router.post("/auth/logout")
async def logout(
    request: Request,
    response: Response,
    _: None = Depends(require_pwa_session),
):
    verify_same_origin(request)

    response.delete_cookie(
        key=COOKIE_NAME,
        path="/pwa",
        secure=True,
        httponly=True,
        samesite="strict",
    )

    return {"status": "logged_out"}


@router.get("/config", dependencies=[Depends(require_pwa_session)])
async def pwa_config():
    settings = get_settings()

    if not settings.web_push_enabled or not settings.vapid_public_key:
        raise HTTPException(
            status_code=503,
            detail="Web Push is not configured.",
        )

    return {
        "vapid_public_key": settings.vapid_public_key,
    }


@router.get(
    "/notifications",
    response_model=list[NotificationResponse],
    dependencies=[Depends(require_pwa_session)],
)
async def list_notifications(
    limit: int = 50,
    offset: int = 0,
    session: AsyncSession = Depends(get_db_session),
):
    if not 1 <= limit <= 100 or offset < 0:
        raise HTTPException(status_code=422, detail="Invalid pagination.")

    service = NotificationService(session)

    return await service.list_notifications(
        limit=limit,
        offset=offset,
    )


@router.patch(
    "/notifications/{notification_id}/read",
    response_model=NotificationResponse,
    dependencies=[Depends(require_pwa_session)],
)
async def mark_notification_read(
    notification_id: UUID,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
):
    verify_same_origin(request)

    service = NotificationService(session)
    notification = await service.mark_as_read(notification_id)

    if notification is None:
        raise HTTPException(status_code=404, detail="Notification not found.")

    return notification


@router.post(
    "/subscriptions",
    response_model=PushSubscriptionResponse,
    dependencies=[Depends(require_pwa_session)],
)
async def register_subscription(
    payload: PushSubscriptionCreate,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
):
    verify_same_origin(request)

    service = NotificationService(session)

    return await service.register_subscription(
        device_name=payload.device_name,
        platform=payload.platform,
        endpoint=str(payload.endpoint),
        p256dh=payload.keys.p256dh,
        auth=payload.keys.auth,
        user_agent=payload.user_agent,
    )


@router.delete(
    "/subscriptions/{subscription_id}",
    dependencies=[Depends(require_pwa_session)],
)
async def unregister_subscription(
    subscription_id: UUID,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
):
    verify_same_origin(request)

    service = NotificationService(session)
    success = await service.deactivate_subscription(subscription_id)

    if not success:
        raise HTTPException(status_code=404, detail="Subscription not found.")

    return {"status": "deactivated"}


# ---------------------------------------------------------------------------
# Authenticated chat API
# ---------------------------------------------------------------------------


@router.post(
    "/chat",
    response_model=ChatResponse,
    dependencies=[Depends(require_pwa_session)],
)


@router.post(
    "/chat",
    response_model=ChatResponse,
    dependencies=[Depends(require_pwa_session)],
)
async def pwa_chat(
    payload: ChatRequest,
    request: Request,
    service: ChatService = Depends(get_chat_service),
):
    verify_same_origin(request)

    action_response = await handle_chat_action(payload, service)

    if action_response is not None:
        return action_response

    return await service.process_chat(payload)


@router.post(
    "/chat/stream",
    dependencies=[Depends(require_pwa_session)],
)
@router.post(
    "/chat/stream",
    dependencies=[Depends(require_pwa_session)],
)
async def pwa_stream_chat(
    payload: ChatRequest,
    request: Request,
    service: ChatService = Depends(get_chat_service),
):
    verify_same_origin(request)

    action_response = await handle_chat_action(payload, service)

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
        async for event in service.stream_chat(payload):
            event_name = event["event"]
            event_payload = {
                key: value for key, value in event.items() if key != "event"
            }

            yield (f"event: {event_name}\n" f"data: {json.dumps(event_payload)}\n\n")

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


@router.get(
    "/models",
    response_model=ModelListResponse,
    dependencies=[Depends(require_pwa_session)],
    )
async def pwa_list_models():
        settings = get_settings()
        service = ModelService(settings)

        try:
            return await service.list_models()

        except ModelDiscoveryError as exc:
            raise HTTPException(
                status_code=502,
                detail=str(exc),
            ) from exc


# ---------------------------------------------------------------------------
# Authenticated conversation API
# ---------------------------------------------------------------------------


@router.get(
    "/conversations",
    response_model=ConversationListResponse,
    dependencies=[Depends(require_pwa_session)],
)
async def pwa_list_conversations(
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=20, ge=1, le=100),
    service: ConversationService = Depends(get_conversation_service),
):
    return await service.list_conversations(
        offset=offset,
        limit=limit,
    )


@router.get(
    "/conversations/{conversation_id}",
    dependencies=[Depends(require_pwa_session)],
)
async def pwa_get_conversation(
    conversation_id: UUID,
    service: ConversationService = Depends(get_conversation_service),
):
    return await service.get_conversation(conversation_id)


@router.delete(
    "/conversations/{conversation_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_pwa_session)],
)
async def pwa_delete_conversation(
    conversation_id: UUID,
    request: Request,
    service: ConversationService = Depends(get_conversation_service),
):
    verify_same_origin(request)
    await service.delete_conversation(conversation_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
