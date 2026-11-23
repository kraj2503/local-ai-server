import hashlib
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from app.schemas.scheduled_job import ScheduledJobCreate
from app.services.scheduler_service import SchedulerService


@dataclass
class ChatAction:
    kind: str
    message: str = ""
    target: str = ""
    scheduled_at: datetime | None = None
    cron_expression: str | None = None
    timezone: str = "Asia/Kolkata"


class ChatActionService:
    """Deterministic date/time parsing and scheduler operations for agent tools."""

    TIME_PATTERN = re.compile(
        r"\bat\s+(?P<hour>\d{1,2})(?::(?P<minute>\d{2}))?"
        r"\s*(?P<ampm>am|pm)?\b"
        r"|\b(?P<hour2>\d{1,2})(?::(?P<minute2>\d{2}))?"
        r"\s*(?P<ampm2>am|pm)\b",
        re.IGNORECASE,
    )
    RELATIVE_PATTERN = re.compile(
        r"\bin\s+(?P<amount>\d+|a|an|one)\s+"
        r"(?P<unit>seconds?|secs?|minutes?|mins?|hours?|hrs?|days?)\b",
        re.IGNORECASE,
    )
    CLARIFICATION_PREFIX = "What should I remind you about? I have the time as "

    def __init__(self, session, default_timezone="Asia/Kolkata"):
        self.session = session
        self.scheduler = SchedulerService(session)
        self.default_timezone = default_timezone

    def parse(
        self,
        message: str,
        reference_time: datetime | None = None,
    ) -> ChatAction | None:
        text = re.sub(r"\s+", " ", message.strip())
        lowered = text.casefold()

        # These are used for clarification state and schedule normalization.
        # Actual reminder/list/cancel operations are executed by LLM-selected tools.
        if not re.search(
            r"\b(remind me|set (?:a )?reminder|notify me|alert me)\b",
            lowered,
        ):
            return None

        timezone = self.default_timezone
        tz = ZoneInfo(timezone)
        now = reference_time or datetime.now(tz)
        if now.tzinfo is None:
            now = now.replace(tzinfo=tz)
        else:
            now = now.astimezone(tz)

        source = re.sub(
            r"^(?:remind me|notify me|alert me|set (?:a )?reminder)\s*(?:to\s+)?",
            "",
            text,
            flags=re.IGNORECASE,
        ).strip()

        recurrence = re.search(
            r"\b(every day|daily|every weekday|weekdays)\b",
            source,
            re.IGNORECASE,
        )
        if recurrence:
            time_match = self.TIME_PATTERN.search(source)
            if not time_match:
                return ChatAction(kind="clarify", timezone=timezone)

            hour, minute = self._extract_time(time_match)
            if hour is None:
                return ChatAction(kind="clarify", timezone=timezone)

            body = source[: time_match.start()] + source[time_match.end() :]
            body = body[: recurrence.start()] + body[recurrence.end() :]
            body = self._clean_body(body)
            cron_day = (
                "1-5"
                if recurrence.group(1).casefold() in {"every weekday", "weekdays"}
                else "*"
            )
            cron_expression = f"{minute} {hour} * * {cron_day}"

            if not body:
                return ChatAction(
                    kind="clarify",
                    cron_expression=cron_expression,
                    timezone=timezone,
                )

            return ChatAction(
                kind="create",
                message=body,
                cron_expression=cron_expression,
                timezone=timezone,
            )

        relative = self.RELATIVE_PATTERN.search(source)
        time_match = self.TIME_PATTERN.search(source)

        if relative:
            amount_text = relative.group("amount").casefold()
            amount = 1 if amount_text in {"a", "an", "one"} else int(amount_text)
            unit = relative.group("unit").casefold()
            if unit.startswith(("second", "sec")):
                delta = timedelta(seconds=amount)
            elif unit.startswith(("minute", "min")):
                delta = timedelta(minutes=amount)
            elif unit.startswith(("hour", "hr")):
                delta = timedelta(hours=amount)
            else:
                delta = timedelta(days=amount)

            scheduled = now + delta
            if time_match:
                hour, minute = self._extract_time(time_match)
                if hour is None:
                    return ChatAction(kind="clarify", timezone=timezone)
                scheduled = scheduled.replace(
                    hour=hour, minute=minute, second=0, microsecond=0
                )
            source = source[: relative.start()] + source[relative.end() :]
        else:
            date_match = re.search(
                r"\b(tomorrow|today|on\s+\d{4}-\d{2}-\d{2})\b",
                source,
                re.IGNORECASE,
            )
            if not time_match:
                return ChatAction(kind="clarify", timezone=timezone)

            hour, minute = self._extract_time(time_match)
            if hour is None:
                return ChatAction(kind="clarify", timezone=timezone)

            if date_match:
                date_text = date_match.group(1).casefold()
                if date_text == "tomorrow":
                    target_date = (now + timedelta(days=1)).date()
                elif date_text == "today":
                    target_date = now.date()
                else:
                    target_date = datetime.strptime(
                        date_text[3:].strip(), "%Y-%m-%d"
                    ).date()
            else:
                target_date = now.date()

            scheduled = datetime(
                target_date.year,
                target_date.month,
                target_date.day,
                hour,
                minute,
                tzinfo=tz,
            )
            if scheduled <= now:
                if date_match and date_match.group(1).casefold() == "today":
                    return ChatAction(kind="clarify", timezone=timezone)
                if not date_match:
                    scheduled += timedelta(days=1)

            source = source[: time_match.start()] + source[time_match.end() :]
            if date_match:
                source = re.sub(
                    r"\b(tomorrow|today|on\s+\d{4}-\d{2}-\d{2})\b",
                    "",
                    source,
                    count=1,
                    flags=re.IGNORECASE,
                )

        body = self._clean_body(source)
        if not body:
            # Preserve the calculated time; the next user turn supplies the body.
            return ChatAction(
                kind="clarify",
                scheduled_at=scheduled,
                timezone=timezone,
            )

        return ChatAction(
            kind="create",
            message=body,
            scheduled_at=scheduled,
            timezone=timezone,
        )

    def pending_from_history(self, previous_messages) -> ChatAction | None:
        """Reconstruct a pending schedule from the previous user/assistant pair."""
        if len(previous_messages) < 2:
            return None

        last_message = previous_messages[-1]
        previous_user = previous_messages[-2]
        if (
            last_message.get("role") != "assistant"
            or not str(last_message.get("content", "")).startswith(
                "What should I remind you about?"
            )
            or previous_user.get("role") != "user"
        ):
            return None

        created_at = previous_user.get("created_at")
        if isinstance(created_at, str):
            created_at = datetime.fromisoformat(created_at)

        original = self.parse(
            previous_user.get("content", ""),
            reference_time=created_at,
        )
        if original is None or original.kind != "clarify":
            return None
        if original.scheduled_at is None and original.cron_expression is None:
            return None
        return original

    @staticmethod
    def _extract_time(match):
        hour = int(match.group("hour") or match.group("hour2"))
        minute = int(match.group("minute") or match.group("minute2") or 0)
        ampm = match.group("ampm") or match.group("ampm2")
        if minute > 59:
            return None, None
        if ampm:
            ampm = ampm.casefold()
            if hour < 1 or hour > 12:
                return None, None
            if ampm == "pm" and hour != 12:
                hour += 12
            elif ampm == "am" and hour == 12:
                hour = 0
        elif hour > 23:
            return None, None
        return hour, minute

    @staticmethod
    def _clean_body(text):
        text = re.sub(r"^to\s+", "", text.strip(), count=1, flags=re.IGNORECASE)
        return re.sub(r"[\s,.;]+$", "", text).strip()

    async def execute(self, action: ChatAction, conversation_id) -> str:
        if action.kind == "clarify":
            if action.scheduled_at:
                when = action.scheduled_at.strftime("%A, %d %B at %I:%M %p %Z")
                return f"{self.CLARIFICATION_PREFIX}{when}."
            if action.cron_expression:
                return (
                    "What should I remind you about? I have the recurring time "
                    f"as {action.cron_expression} ({action.timezone})."
                )
            return (
                "I can schedule that reminder. Please specify what I should "
                "remind you about and when."
            )

        if action.kind == "list":
            jobs = await self.scheduler.list_jobs(active_only=True)
            reminders = [
                job
                for job in jobs
                if job.task_type == "send_notification"
                and job.payload.get("category", "reminder") == "reminder"
            ]
            if not reminders:
                return "You don't have any active reminders."
            lines = ["Your active reminders:"]
            for job in reminders:
                body = job.payload.get("body", job.name)
                local_time = job.next_run_at
                if local_time:
                    local_time = local_time.astimezone(ZoneInfo(job.timezone))
                    when = local_time.strftime("%d %b %Y, %I:%M %p %Z")
                else:
                    when = job.cron_expression or "Scheduled"
                lines.append(f"- {body} — {when} (ID: {str(job.id)[:8]})")
            return "\n".join(lines)

        if action.kind == "cancel":
            jobs = await self.scheduler.list_jobs(active_only=True)
            reminders = [
                job
                for job in jobs
                if job.task_type == "send_notification"
                and job.payload.get("category", "reminder") == "reminder"
            ]
            target = action.target.casefold()
            matches = [
                job
                for job in reminders
                if not target
                or target in str(job.id).casefold()
                or target in job.name.casefold()
                or target in str(job.payload.get("body", "")).casefold()
            ]
            if not matches:
                return "I couldn't find a matching active reminder."
            if len(matches) > 1:
                choices = "\n".join(
                    f"- {job.payload.get('body', job.name)} (ID: {str(job.id)[:8]})"
                    for job in matches
                )
                return (
                    "I found multiple reminders. Which one should I cancel?\n" + choices
                )
            await self.scheduler.cancel_job(matches[0].id)
            return (
                f"Cancelled reminder: {matches[0].payload.get('body', matches[0].name)}"
            )

        if action.kind == "create":
            if not action.message:
                return "I need a reminder description before I can schedule it."
            if not action.scheduled_at and not action.cron_expression:
                return "I need a valid reminder time before I can schedule it."

            request_key = hashlib.sha256(
                f"{conversation_id}:{action.message.casefold()}:"
                f"{action.scheduled_at}:{action.cron_expression}".encode()
            ).hexdigest()
            existing = await self.scheduler.list_jobs(active_only=True)
            for job in existing:
                if (
                    job.task_type == "send_notification"
                    and job.payload.get("request_key") == request_key
                ):
                    return f"That reminder is already scheduled. Reminder ID: {str(job.id)[:8]}"

            data = ScheduledJobCreate(
                name=f"Reminder: {action.message[:175]}",
                description=action.message,
                task_type="send_notification",
                payload={
                    "title": "Reminder",
                    "body": action.message,
                    "category": "reminder",
                    "priority": "normal",
                    "conversation_id": str(conversation_id),
                    "request_key": request_key,
                },
                schedule_type="cron" if action.cron_expression else "once",
                scheduled_at=action.scheduled_at,
                cron_expression=action.cron_expression,
                timezone=action.timezone,
            )
            job = await self.scheduler.create_job(data)
            if action.cron_expression:
                return (
                    f"Reminder scheduled successfully: {action.message}\n"
                    f"Repeats according to {action.cron_expression} ({action.timezone}).\n"
                    f"Reminder ID: {str(job.id)[:8]}"
                )
            local_time = action.scheduled_at.astimezone(ZoneInfo(action.timezone))
            when = local_time.strftime("%A, %d %B %Y at %I:%M %p %Z")
            return (
                f"Reminder scheduled successfully: {action.message}\n"
                f"When: {when}\nReminder ID: {str(job.id)[:8]}"
            )

        return "I couldn't process that request."
