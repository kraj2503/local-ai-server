from datetime import datetime
from hashlib import sha256
from zoneinfo import ZoneInfo

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from app.schemas.scheduled_job import ScheduledJobCreate


class CreateReminderInput(BaseModel):
    message: str = Field(
        description="The task or event to remind the user about.",
        min_length=1,
        max_length=500,
    )
    scheduled_at: str | None = Field(
        default=None,
        description="Timezone-aware ISO-8601 date/time.",
    )
    cron_expression: str | None = Field(
        default=None,
        description="Five-field cron expression for recurring reminders.",
    )
    timezone: str | None = Field(
        default=None,
        description="IANA timezone name.",
    )


class ListRemindersInput(BaseModel):
    pass


class CancelReminderInput(BaseModel):
    target: str | None = Field(
        default=None,
        description="Reminder ID or distinctive words from its description.",
    )


def build_reminder_tools(
    session,
    conversation_id,
    timezone: str = "Asia/Kolkata",
    forced_schedule=None,
):
    """Build session-bound reminder tools for the LLM agent."""

    # Lazy imports prevent circular imports during module initialization.
    from app.services.chat_action_service import ChatActionService
    from app.services.scheduler_service import SchedulerService

    scheduler = SchedulerService(session)
    configured_timezone = timezone

    async def create_reminder(
        message: str,
        scheduled_at: str | None = None,
        cron_expression: str | None = None,
        timezone: str | None = None,
    ) -> str:

        body = ChatActionService._clean_body(message)

        if not body:
            return "Reminder not created: description is empty."

        if forced_schedule is not None:
            effective_at = forced_schedule.scheduled_at
            effective_cron = forced_schedule.cron_expression
            effective_timezone = forced_schedule.timezone

        else:
            effective_cron = cron_expression
            effective_timezone = timezone or configured_timezone
            effective_at = None

            if scheduled_at:
                try:
                    effective_at = datetime.fromisoformat(
                        scheduled_at.replace("Z", "+00:00")
                    )
                except ValueError:
                    return (
                        "Reminder not created: " "scheduled_at must be valid ISO-8601."
                    )

                if effective_at.tzinfo is None:
                    return (
                        "Reminder not created: " "scheduled_at must include a timezone."
                    )

        if effective_at is None and not effective_cron:
            return "Reminder not created: " "a scheduled time is required."

        request_key = sha256(
            (
                f"{conversation_id}:{body.casefold()}:"
                f"{effective_at}:{effective_cron}"
            ).encode()
        ).hexdigest()

        existing = await scheduler.list_jobs(active_only=True)

        for job in existing:
            if (
                job.task_type == "send_notification"
                and job.payload.get("request_key") == request_key
            ):
                return (
                    "That reminder is already scheduled. "
                    f"Reminder ID: {str(job.id)[:8]}"
                )

        job_data = ScheduledJobCreate(
            name=f"Reminder: {body[:175]}",
            description=body,
            task_type="send_notification",
            payload={
                "title": "Reminder",
                "body": body,
                "category": "reminder",
                "priority": "normal",
                "conversation_id": str(conversation_id),
                "request_key": request_key,
            },
            schedule_type="cron" if effective_cron else "once",
            scheduled_at=effective_at,
            cron_expression=effective_cron,
            timezone=effective_timezone,
        )

        job = await scheduler.create_job(job_data)

        if effective_cron:
            return (
                f"Reminder scheduled successfully: {body}. "
                f"Repeats using {effective_cron} "
                f"({effective_timezone}). "
                f"Reminder ID: {str(job.id)[:8]}"
            )

        local_time = effective_at.astimezone(ZoneInfo(effective_timezone))

        return (
            f"Reminder scheduled successfully: {body}. "
            f"When: {local_time.strftime('%A, %d %B %Y at %I:%M %p %Z')}. "
            f"Reminder ID: {str(job.id)[:8]}"
        )

    async def list_reminders() -> str:

        jobs = await scheduler.list_jobs(active_only=True)

        reminders = [
            job
            for job in jobs
            if (
                job.task_type == "send_notification"
                and job.payload.get("category", "reminder") == "reminder"
            )
        ]

        if not reminders:
            return "There are no active reminders."

        lines = []

        for job in reminders:
            body = job.payload.get("body", job.name)

            if job.next_run_at:
                local_time = job.next_run_at.astimezone(ZoneInfo(job.timezone))
                when = local_time.strftime("%d %b %Y, %I:%M %p %Z")
            else:
                when = job.cron_expression or "Scheduled"

            lines.append(f"{body} — {when} (ID: {str(job.id)[:8]})")

        return "Active reminders:\n" + "\n".join(lines)

    async def cancel_reminder(
        target: str | None = None,
    ) -> str:

        jobs = await scheduler.list_jobs(active_only=True)

        reminders = [
            job
            for job in jobs
            if (
                job.task_type == "send_notification"
                and job.payload.get("category", "reminder") == "reminder"
            )
        ]

        needle = (target or "").casefold().strip()

        matches = [
            job
            for job in reminders
            if (
                not needle
                or needle in str(job.id).casefold()
                or needle in job.name.casefold()
                or needle in str(job.payload.get("body", "")).casefold()
            )
        ]

        if not matches:
            return "I couldn't find a matching active reminder."

        if len(matches) > 1:
            options = "\n".join(
                f"- {job.payload.get('body', job.name)} " f"(ID: {str(job.id)[:8]})"
                for job in matches
            )

            return (
                "I found multiple matching reminders. "
                "Ask the user which one to cancel:\n" + options
            )

        await scheduler.cancel_job(matches[0].id)

        return (
            "Cancelled reminder: " f"{matches[0].payload.get('body', matches[0].name)}"
        )

    return [
        StructuredTool.from_function(
            name="create_reminder",
            description=(
                "Create a real reminder using the persistent scheduler. "
                "Use the exact pending time supplied in agent context. "
                "Never claim success unless this tool succeeds."
            ),
            coroutine=create_reminder,
            args_schema=CreateReminderInput,
        ),
        StructuredTool.from_function(
            name="list_reminders",
            description="List active reminders and their scheduled times.",
            coroutine=list_reminders,
            args_schema=ListRemindersInput,
        ),
        StructuredTool.from_function(
            name="cancel_reminder",
            description="Cancel a reminder using its ID or description.",
            coroutine=cancel_reminder,
            args_schema=CancelReminderInput,
        ),
    ]
