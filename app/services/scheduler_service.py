import uuid

from datetime import datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from apscheduler.triggers.cron import CronTrigger
from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.scheduled_job_repository import (
    ScheduledJobRepository,
)
from app.repositories.job_execution_repository import (
    JobExecutionRepository,
)
from app.scheduler.registry import task_registry
from app.schemas.scheduled_job import ScheduledJobCreate


class SchedulerService:
    def __init__(self, session: AsyncSession):
        self.session = session
        self.jobs = ScheduledJobRepository(session)
        self.executions = JobExecutionRepository(session)

    async def create_job(self, data: ScheduledJobCreate):
        try:
            task_registry.get(data.task_type)

            try:
                tz = ZoneInfo(data.timezone)
            except ZoneInfoNotFoundError as exc:
                raise ValueError("Invalid timezone.") from exc

            now = datetime.now(timezone.utc)

            if data.schedule_type == "once":
                scheduled_at = data.scheduled_at.astimezone(timezone.utc)

                if scheduled_at <= now:
                    raise ValueError("One-time jobs must be scheduled in the future.")

                next_run_at = scheduled_at

            else:
                trigger = CronTrigger.from_crontab(
                    data.cron_expression,
                    timezone=tz,
                )

                next_run_at = trigger.get_next_fire_time(None, now)

                if next_run_at is None:
                    raise ValueError("Could not calculate the next cron execution.")

            job = await self.jobs.create(
                name=data.name,
                description=data.description,
                task_type=data.task_type,
                payload=data.payload,
                schedule_type=data.schedule_type,
                scheduled_at=(
                    data.scheduled_at.astimezone(timezone.utc)
                    if data.scheduled_at
                    else None
                ),
                cron_expression=data.cron_expression,
                timezone=data.timezone,
                is_active=True,
                next_run_at=next_run_at,
                max_retries=data.max_retries,
                retry_delay_seconds=data.retry_delay_seconds,
            )

            await self.session.commit()
            await self.session.refresh(job)

            return job

        except Exception:
            await self.session.rollback()
            raise

    async def list_jobs(self, active_only: bool = False):
        return await self.jobs.list_all(active_only=active_only)

    async def get_job(self, job_id: uuid.UUID):
        return await self.jobs.get_by_id(job_id)

    async def cancel_job(self, job_id: uuid.UUID):
        try:
            job = await self.jobs.get_by_id(
                job_id,
                for_update=True,
            )

            if job is None:
                return None

            await self.jobs.deactivate(job)
            job.next_run_at = None

            await self.session.commit()
            await self.session.refresh(job)

            return job

        except Exception:
            await self.session.rollback()
            raise

    async def get_execution_history(
        self,
        job_id: uuid.UUID,
        limit: int = 50,
    ):
        job = await self.jobs.get_by_id(job_id)

        if job is None:
            return None

        return await self.executions.list_for_job(
            job_id,
            limit=limit,
        )
