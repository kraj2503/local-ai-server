from app.scheduler.registry import task_registry
from app.db.session import get_session_factory
from app.services.notification_service import NotificationService


@task_registry.register("log_message")
async def log_message(payload: dict):
    message = payload.get("message", "")
    return f"Scheduled log message: {message}"


@task_registry.register("send_notification")
async def send_notification(payload: dict):
    session_factory = get_session_factory()

    async with session_factory() as session:
        service = NotificationService(session)

        notification = await service.create_notification(
            title=payload.get("title", "Reminder"),
            body=payload.get("body", ""),
            category=payload.get("category", "reminder"),
            priority=payload.get("priority", "normal"),
            data={
                "type": "scheduled_reminder",
                "conversation_id": payload.get("conversation_id"),
            },
        )

        return f"Notification created: {notification.id}"
