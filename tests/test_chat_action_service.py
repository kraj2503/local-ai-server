from datetime import datetime
from zoneinfo import ZoneInfo

from app.services.chat_action_service import ChatActionService

TZ = ZoneInfo("Asia/Kolkata")


def test_relative_reminder_without_description_preserves_schedule():
    service = ChatActionService(session=None)
    reference = datetime(2026, 11, 23, 10, 0, tzinfo=TZ)

    action = service.parse("Remind me in one minute.", reference_time=reference)

    assert action is not None
    assert action.kind == "clarify"
    assert action.scheduled_at == datetime(2026, 11, 23, 10, 1, tzinfo=TZ)


def test_pending_reminder_uses_original_message_timestamp():
    service = ChatActionService(session=None)
    original_time = datetime(2026, 11, 23, 10, 0, tzinfo=TZ)
    pending_messages = [
        {
            "role": "user",
            "content": "Remind me in one minute.",
            "created_at": original_time.isoformat(),
        },
        {
            "role": "assistant",
            "content": (
                "What should I remind you about? "
                "I have the time as Monday, 23 November at 10:01 AM IST."
            ),
            "created_at": datetime(2026, 11, 23, 10, 0, 5, tzinfo=TZ).isoformat(),
        },
    ]

    action = service.pending_from_history(pending_messages)

    assert action is not None
    assert action.kind == "clarify"
    assert action.scheduled_at == datetime(2026, 11, 23, 10, 1, tzinfo=TZ)


def test_relative_reminder_with_description_extracts_body_and_schedule():
    service = ChatActionService(session=None)
    reference = datetime(2026, 11, 23, 10, 0, tzinfo=TZ)

    action = service.parse(
        "Remind me in 2 minutes to check Ollama.",
        reference_time=reference,
    )

    assert action is not None
    assert action.kind == "create"
    assert action.message == "check Ollama"
    assert action.scheduled_at == datetime(2026, 11, 23, 10, 2, tzinfo=TZ)


def test_recurring_reminder_without_description_preserves_cron():
    service = ChatActionService(session=None)
    action = service.parse("Remind me daily at 9am.")

    assert action is not None
    assert action.kind == "clarify"
    assert action.cron_expression == "0 9 * * *"
