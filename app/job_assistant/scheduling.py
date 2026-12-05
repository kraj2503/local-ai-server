from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from apscheduler.triggers.cron import CronTrigger
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.db.models.scheduled_job import ScheduledJob

DEFAULT_TASK_TYPE = "job_discovery"
DEFAULT_JOB_NAME = "Home AI job discovery"


def _next_run(cron_expression: str, timezone_name: str):
    try:
        timezone_info = ZoneInfo(timezone_name)
    except Exception as exc:
        raise ValueError("Invalid job discovery timezone setting.") from exc
    trigger = CronTrigger.from_crontab(cron_expression, timezone=timezone_info)
    next_run = trigger.get_next_fire_time(None, datetime.now(timezone.utc))
    if next_run is None:
        raise ValueError("The configured job discovery cron has no next run.")
    return next_run


async def ensure_default_discovery_schedule(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
) -> bool:
    """Create/update the default schedule once; preserve an explicit cancellation."""
    async with session_factory() as session:
        result = await session.execute(
            select(ScheduledJob)
            .where(
                ScheduledJob.task_type == DEFAULT_TASK_TYPE,
            )
            .limit(1)
        )
        existing = result.scalar_one_or_none()

        if not settings.job_discovery_schedule_enabled:
            if existing is not None and existing.is_active:
                existing.is_active = False
                existing.next_run_at = None
                existing.pending_scheduled_for = None
                await session.commit()
                return True
            return False

        if existing is not None:
            # A user-cancelled schedule stays cancelled across restarts.
            if not existing.is_active:
                return False
            changed = False
            if existing.cron_expression != settings.job_discovery_cron:
                existing.cron_expression = settings.job_discovery_cron
                changed = True
            if existing.timezone != settings.job_discovery_timezone:
                existing.timezone = settings.job_discovery_timezone
                changed = True
            expected_payload = {"max_candidates": settings.job_discovery_max_jobs}
            if existing.payload != expected_payload:
                existing.payload = expected_payload
                changed = True
            if changed:
                existing.next_run_at = _next_run(
                    settings.job_discovery_cron,
                    settings.job_discovery_timezone,
                )
                await session.commit()
                return True
            return False

        session.add(
            ScheduledJob(
                name=DEFAULT_JOB_NAME,
                description="Search public job vacancies and match them against the saved career profile.",
                task_type=DEFAULT_TASK_TYPE,
                payload={"max_candidates": settings.job_discovery_max_jobs},
                schedule_type="cron",
                cron_expression=settings.job_discovery_cron,
                timezone=settings.job_discovery_timezone,
                is_active=True,
                next_run_at=_next_run(
                    settings.job_discovery_cron,
                    settings.job_discovery_timezone,
                ),
                max_retries=1,
                retry_delay_seconds=300,
            )
        )
        await session.commit()
        return True
