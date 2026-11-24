import asyncio
import base64
import json
import logging
from datetime import UTC, datetime, timedelta
from uuid import UUID

from pywebpush import WebPushException, webpush
from py_vapid import Vapid
from sqlalchemy import and_, or_, select

from app.core.config import get_settings
from app.db.models.notification import Notification
from app.db.models.notification_delivery import NotificationDelivery
from app.db.models.push_subscription import PushSubscription

logger = logging.getLogger(__name__)


class NotificationDispatcher:

    def __init__(self, session_factory):
        self.session_factory = session_factory
        self.settings = get_settings()

    async def dispatch_batch(self, batch_size: int = 20):
        if not self.settings.web_push_enabled:
            return

        if not self.settings.vapid_private_key or not self.settings.vapid_public_key:
            logger.error("Web Push is enabled but VAPID keys are missing.")
            return

        deliveries = await self._claim_deliveries(batch_size)

        for delivery in deliveries:
            try:
                await self._send(delivery)
            except Exception:
                logger.exception(
                    "Unexpected notification delivery error: %s",
                    delivery["id"],
                )

    async def _claim_deliveries(self, batch_size: int) -> list[dict]:
        now = datetime.now(UTC)
        claimed = []

        async with self.session_factory() as session:
            statement = (
                select(
                    NotificationDelivery,
                    Notification,
                    PushSubscription,
                )
                .join(
                    Notification,
                    Notification.id == NotificationDelivery.notification_id,
                )
                .join(
                    PushSubscription,
                    PushSubscription.id == NotificationDelivery.subscription_id,
                )
                .where(
                    PushSubscription.is_active.is_(True),
                    NotificationDelivery.status.in_(["pending", "sending"]),
                    or_(
                        NotificationDelivery.next_attempt_at.is_(None),
                        NotificationDelivery.next_attempt_at <= now,
                    ),
                    or_(
                        NotificationDelivery.locked_until.is_(None),
                        NotificationDelivery.locked_until <= now,
                    ),
                )
                .order_by(NotificationDelivery.created_at)
                .limit(batch_size)
                .with_for_update(
                    skip_locked=True,
                    of=NotificationDelivery,
                )
            )

            result = await session.execute(statement)

            for delivery, notification, subscription in result.all():
                import uuid

                token = uuid.uuid4()

                delivery.status = "sending"
                delivery.attempt_count += 1
                delivery.lease_token = token
                delivery.locked_until = now + timedelta(minutes=2)

                claimed.append(
                    {
                        "id": delivery.id,
                        "lease_token": token,
                        "attempt_count": delivery.attempt_count,
                        "notification_id": notification.id,
                        "subscription_id": subscription.id,
                        "endpoint": subscription.endpoint,
                        "p256dh": subscription.p256dh,
                        "auth": subscription.auth,
                        "title": notification.title,
                        "body": notification.body,
                        "data": notification.data,
                    }
                )

            await session.commit()

        return claimed

    async def _send(self, delivery: dict):
        private_key_pem = base64.b64decode(
            self.settings.vapid_private_key.get_secret_value()
        )
        private_key = Vapid.from_pem(private_key_pem)

        subscription_info = {
            "endpoint": delivery["endpoint"],
            "keys": {
                "p256dh": delivery["p256dh"],
                "auth": delivery["auth"],
            },
        }

        payload = {
            "title": delivery["title"],
            "body": delivery["body"],
            "data": delivery["data"],
            "notification_id": str(delivery["notification_id"]),
        }

        try:
            await asyncio.to_thread(
                webpush,
                subscription_info=subscription_info,
                data=json.dumps(payload),
                vapid_private_key=private_key,
                vapid_claims={
                    "sub": self.settings.vapid_subject,
                },
                ttl=86400,
            )

            await self._finish_success(delivery)

        except WebPushException as exc:
            status_code = exc.response.status_code if exc.response is not None else None

            error = f"Web Push HTTP {status_code}: {str(exc)[:500]}"

            if status_code in (404, 410):
                await self._deactivate_subscription(delivery)
                await self._finish_failure(delivery, error, retry=False)
            else:
                await self._finish_failure(delivery, error, retry=True)

        except Exception as exc:
            await self._finish_failure(
                delivery,
                str(exc)[:500],
                retry=True,
            )

    async def _finish_success(self, delivery: dict):
        async with self.session_factory() as session:
            result = await session.execute(
                select(NotificationDelivery)
                .where(NotificationDelivery.id == delivery["id"])
                .with_for_update()
            )

            row = result.scalar_one_or_none()

            if row is None or row.lease_token != delivery["lease_token"]:
                return

            row.status = "sent"
            row.sent_at = datetime.now(UTC)
            row.last_error = None
            row.locked_until = None
            row.lease_token = None
            row.next_attempt_at = None

            await session.commit()

        logger.info("Notification delivered: %s", delivery["id"])

    async def _deactivate_subscription(self, delivery: dict):
        async with self.session_factory() as session:
            result = await session.execute(
                select(PushSubscription).where(
                    PushSubscription.id == delivery["subscription_id"]
                )
            )

            subscription = result.scalar_one_or_none()

            if subscription:
                subscription.is_active = False

            await session.commit()

    async def _finish_failure(
        self,
        delivery: dict,
        error: str,
        *,
        retry: bool,
    ):
        async with self.session_factory() as session:
            result = await session.execute(
                select(NotificationDelivery)
                .where(NotificationDelivery.id == delivery["id"])
                .with_for_update()
            )

            row = result.scalar_one_or_none()

            if row is None or row.lease_token != delivery["lease_token"]:
                return

            max_retries = self.settings.notification_max_retries

            if retry and row.attempt_count < max_retries:
                delay = min(
                    30 * (2 ** (row.attempt_count - 1)),
                    3600,
                )

                row.status = "pending"
                row.next_attempt_at = datetime.now(UTC) + timedelta(seconds=delay)
            else:
                row.status = "failed"
                row.next_attempt_at = None

            row.last_error = error
            row.locked_until = None
            row.lease_token = None

            await session.commit()

        logger.warning(
            "Notification delivery failed: %s; retry=%s",
            delivery["id"],
            retry,
        )
