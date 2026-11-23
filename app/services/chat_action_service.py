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
    TIME_PATTERN = re.compile(
        r"\bat\s+(?P<hour>\d{1,2})(?::(?P<minute>\d{2}))?"
        r"\s*(?P<ampm>am|pm)?\b"
        r"|\b(?P<hour2>\d{1,2})(?::(?P<minute2>\d{2}))?"
        r"\s*(?P<ampm2>am|pm)\b",
        re.IGNORECASE,
    )

    RELATIVE_PATTERN = re.compile(
        r"\bin\s+(?P<amount>\d+|a|an|one)\s+"
        r"(?P<unit>minutes?|mins?|hours?|hrs?|days?)\b",
        re.IGNORECASE,
    )

    def __init__(self, session, default_timezone="Asia/Kolkata"):
        self.session = session
        self.scheduler = SchedulerService(session)
        self.default_timezone = default_timezone

    def parse(self, message: str) -> ChatAction | None:
        text = re.sub(r"\s+", " ", message.strip())
        lowered = text.casefold()

        # List reminders.
        if re.search(
            r"\b(list|show|view|what|check)\b.*\breminders?\b" r"|\bmy reminders?\b",
            lowered,
        ):
            return ChatAction(kind="list")

        # Cancel reminders.
        cancel = re.search(
            r"\b(?:cancel|delete|remove|stop)\s+"
            r"(?:my\s+)?(?:the\s+)?reminder"
            r"(?:\s+(?:for|about|to)\s+(.+))?$",
            text,
            re.IGNORECASE,
        )

        if cancel:
            return ChatAction(
                kind="cancel",
                target=(cancel.group(1) or "").strip(),
            )

        # Only intercept explicit reminder/notification requests.
        if not re.search(
            r"\b(remind me|set (?:a )?reminder|notify me|alert me)\b",
            lowered,
        ):
            return None

        timezone = self.default_timezone
        tz = ZoneInfo(timezone)
        now = datetime.now(tz)

        source = re.sub(
            r"^(?:remind me|notify me|alert me|set (?:a )?reminder)" r"\s*(?:to\s+)?",
            "",
            text,
            flags=re.IGNORECASE,
        ).strip()

        # Recurring reminders.
        recurrence = re.search(
            r"\b(every day|daily|every weekday|weekdays)\b",
            source,
            re.IGNORECASE,
        )

        if recurrence:
            time_match = self.TIME_PATTERN.search(source)

            if not time_match:
                return ChatAction(kind="clarify")

            hour, minute = self._extract_time(time_match)

            if hour is None:
                return ChatAction(kind="clarify")

            body = source[: time_match.start()] + source[time_match.end() :]
            body = body[: recurrence.start()] + body[recurrence.end() :]
            body = self._clean_body(body)

            if not body:
                return ChatAction(kind="clarify")

            cron_day = (
                "1-5"
                if recurrence.group(1).casefold()
                in {
                    "every weekday",
                    "weekdays",
                }
                else "*"
            )

            return ChatAction(
                kind="create",
                message=body,
                cron_expression=f"{minute} {hour} * * {cron_day}",
                timezone=timezone,
            )

        # One-time reminders.
        relative = self.RELATIVE_PATTERN.search(source)
        time_match = self.TIME_PATTERN.search(source)

    

        if relative:
            amount_text = relative.group("amount").casefold()
            amount = 1 if amount_text in {"a", "an", "one"} else int(amount_text)
            unit = relative.group("unit").casefold()

            if unit.startswith(("minute", "min")):
                delta = timedelta(minutes=amount)
            elif unit.startswith(("hour", "hr")):
                delta = timedelta(hours=amount)
            else:
                delta = timedelta(days=amount)

            scheduled = now + delta

            # If a clock time is also supplied, apply it to the
            # resulting local calendar date.
            if time_match:
                hour, minute = self._extract_time(time_match)
                scheduled = scheduled.replace(
                    hour=hour,
                    minute=minute,
                    second=0,
                    microsecond=0,
                )

            source = source[: relative.start()] + source[relative.end() :]

        else:
            date_match = re.search(
                r"\b(tomorrow|today|on\s+\d{4}-\d{2}-\d{2})\b",
                source,
                re.IGNORECASE,
            )

            if not time_match:
                return ChatAction(kind="clarify")

            hour, minute = self._extract_time(time_match)

            if hour is None:
                return ChatAction(kind="clarify")

            if date_match:
                date_text = date_match.group(1).casefold()

                if date_text == "tomorrow":
                    target_date = (now + timedelta(days=1)).date()
                elif date_text == "today":
                    target_date = now.date()
                else:
                    target_date = datetime.strptime(
                        date_text[3:].strip(),
                        "%Y-%m-%d",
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
                    return ChatAction(kind="clarify")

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
            return ChatAction(kind="clarify")

        return ChatAction(
            kind="create",
            message=body,
            scheduled_at=scheduled,
            timezone=timezone,
        )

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
        text = re.sub(r"\bto\s+", "", text, count=1, flags=re.IGNORECASE)
        return re.sub(r"[\s,.;]+$", "", text).strip()

    async def execute(self, action: ChatAction, conversation_id) -> str:

        if action.kind == "clarify":
            return (
                "I can schedule that reminder. Please specify what I should "
                "remind you about and the date and time."
            )

        if action.kind == "list":
            jobs = await self.scheduler.list_jobs(active_only=True)

            reminders = [job for job in jobs if job.task_type == "send_notification"]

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

            reminders = [job for job in jobs if job.task_type == "send_notification"]

            target = action.target.casefold()

            matches = [
                job
                for job in reminders
                if not target
                or target in job.name.casefold()
                or target in str(job.payload.get("body", "")).casefold()
            ]

            if not matches:
                return "I couldn't find a matching active reminder."

            if len(matches) > 1:
                choices = "\n".join(
                    f"- {job.payload.get('body', job.name)} " f"(ID: {str(job.id)[:8]})"
                    for job in matches
                )
                return (
                    "I found multiple reminders. Which one should I cancel?\n" + choices
                )

            await self.scheduler.cancel_job(matches[0].id)

            return (
                f"Cancelled reminder: "
                f"{matches[0].payload.get('body', matches[0].name)}"
            )

        if action.kind == "create":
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
                    f"Repeats according to {action.cron_expression} "
                    f"({action.timezone}).\n"
                    f"Reminder ID: {str(job.id)[:8]}"
                )

            local_time = action.scheduled_at.strftime("%A, %d %B %Y at %I:%M %p %Z")

            return (
                f"Reminder scheduled successfully: {action.message}\n"
                f"When: {local_time}\n"
                f"Reminder ID: {str(job.id)[:8]}"
            )

        return "I couldn't process that request."
