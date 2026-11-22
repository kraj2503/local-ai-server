from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.notification import Notification
from app.db.models.notification_delivery import NotificationDelivery
from app.db.models.push_subscription import PushSubscription


class NotificationService:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def register_subscription(
        self,
        *,
        device_name: str,
        platform: str,
        endpoint: str,
        p256dh: str,
        auth: str,
        user_agent: str | None = None,
    ) -> PushSubscription:
        result = await self.session.execute(
            select(PushSubscription).where(PushSubscription.endpoint == endpoint)
        )
        subscription = result.scalar_one_or_none()

        if subscription:
            subscription.device_name = device_name
            subscription.platform = platform
            subscription.p256dh = p256dh
            subscription.auth = auth
            subscription.user_agent = user_agent
            subscription.is_active = True
            subscription.last_seen_at = datetime.now(UTC)
        else:
            subscription = PushSubscription(
                device_name=device_name,
                platform=platform,
                endpoint=endpoint,
                p256dh=p256dh,
                auth=auth,
                user_agent=user_agent,
                is_active=True,
                last_seen_at=datetime.now(UTC),
            )
            self.session.add(subscription)

        await self.session.commit()
        await self.session.refresh(subscription)

        return subscription

    async def deactivate_subscription(
        self,
        subscription_id: UUID,
    ) -> bool:
        result = await self.session.execute(
            select(PushSubscription).where(PushSubscription.id == subscription_id)
        )
        subscription = result.scalar_one_or_none()

        if subscription is None:
            return False

        subscription.is_active = False

        await self.session.commit()
        return True

    async def create_notification(
        self,
        *,
        title: str,
        body: str,
        category: str = "general",
        priority: str = "normal",
        data: dict | None = None,
    ) -> Notification:
        notification = Notification(
            title=title,
            body=body,
            category=category,
            priority=priority,
            data=data or {},
        )

        self.session.add(notification)

        # Insert the notification before creating its delivery records.
        await self.session.flush()

        result = await self.session.execute(
            select(PushSubscription).where(PushSubscription.is_active.is_(True))
        )
        subscriptions = result.scalars().all()

        now = datetime.now(UTC)

        for subscription in subscriptions:
            self.session.add(
                NotificationDelivery(
                    notification_id=notification.id,
                    subscription_id=subscription.id,
                    status="pending",
                    attempt_count=0,
                    next_attempt_at=now,
                )
            )

        # Notification and delivery records are committed atomically.
        await self.session.commit()
        await self.session.refresh(notification)

        return notification

    async def list_notifications(
        self,
        *,
        limit: int = 50,
        offset: int = 0,
    ) -> list[Notification]:
        result = await self.session.execute(
            select(Notification)
            .order_by(Notification.created_at.desc())
            .limit(limit)
            .offset(offset)
        )

        return list(result.scalars().all())

    async def mark_as_read(
        self,
        notification_id: UUID,
    ) -> Notification | None:
        result = await self.session.execute(
            select(Notification).where(Notification.id == notification_id)
        )

        notification = result.scalar_one_or_none()

        if notification is None:
            return None

        if notification.read_at is None:
            notification.read_at = datetime.now(UTC)
            await self.session.commit()
            await self.session.refresh(notification)

        return notification
