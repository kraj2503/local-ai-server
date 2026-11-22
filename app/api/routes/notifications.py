import secrets
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.session import get_db_session
from app.schemas.notification import (
    NotificationCreate,
    NotificationResponse,
)
from app.schemas.push_subscription import (
    PushSubscriptionCreate,
    PushSubscriptionResponse,
)
from app.services.notification_service import NotificationService

router = APIRouter(
    prefix="/notifications",
    tags=["Notifications"],
)


async def verify_notification_token(
    token: str | None = Header(
        default=None,
        alias="X-Notification-Token",
    ),
):
    settings = get_settings()

    if settings.notification_api_token is None:
        raise HTTPException(
            status_code=503,
            detail="Notification API authentication is not configured.",
        )

    expected = settings.notification_api_token.get_secret_value()

    if token is None or not secrets.compare_digest(token, expected):
        raise HTTPException(
            status_code=401,
            detail="Invalid notification API token.",
        )


@router.post(
    "/subscriptions",
    response_model=PushSubscriptionResponse,
    dependencies=[Depends(verify_notification_token)],
)
async def register_subscription(
    payload: PushSubscriptionCreate,
    session: AsyncSession = Depends(get_db_session),
):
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
    dependencies=[Depends(verify_notification_token)],
)
async def unregister_subscription(
    subscription_id: UUID,
    session: AsyncSession = Depends(get_db_session),
):
    service = NotificationService(session)

    success = await service.deactivate_subscription(subscription_id)

    if not success:
        raise HTTPException(status_code=404, detail="Subscription not found")

    return {"status": "deactivated"}


@router.post(
    "",
    response_model=NotificationResponse,
    dependencies=[Depends(verify_notification_token)],
)
async def create_notification(
    payload: NotificationCreate,
    session: AsyncSession = Depends(get_db_session),
):
    service = NotificationService(session)

    return await service.create_notification(
        title=payload.title,
        body=payload.body,
        category=payload.category,
        priority=payload.priority,
        data=payload.data,
    )


@router.get(
    "",
    response_model=list[NotificationResponse],
    dependencies=[Depends(verify_notification_token)],
)
async def list_notifications(
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_db_session),
):
    service = NotificationService(session)

    return await service.list_notifications(
        limit=limit,
        offset=offset,
    )


@router.patch(
    "/{notification_id}/read",
    response_model=NotificationResponse,
    dependencies=[Depends(verify_notification_token)],
)
async def mark_notification_read(
    notification_id: UUID,
    session: AsyncSession = Depends(get_db_session),
):
    service = NotificationService(session)

    notification = await service.mark_as_read(notification_id)

    if notification is None:
        raise HTTPException(status_code=404, detail="Notification not found")

    return notification
