import asyncio
import logging
import uuid

from datetime import datetime, timedelta, timezone

from apscheduler.triggers.cron import CronTrigger
from sqlalchemy.ext.asyncio import async_sessionmaker, AsyncSession

from app.db.models.job_execution import JobExecution
from app.db.models.scheduled_job import ScheduledJob
from app.repositories.scheduled_job_repository import ScheduledJobRepository
from app.repositories.job_execution_repository import JobExecutionRepository
from app.scheduler.registry import task_registry


logger = logging.getLogger(__name__)


class SchedulerWorker:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        poll_interval: int = 5,
        lease_seconds: int = 600,
        batch_size: int = 20,
    ):
        self.session_factory = session_factory
        self.poll_interval = poll_interval
        self.lease_seconds = lease_seconds
        self.batch_size = batch_size
        self._running = False

    async def run_forever(self):
        self._running = True
        logger.info("Scheduler worker started.")

        while self._running:
            try:
                await self.run_once()
            except Exception:
                logger.exception("Scheduler polling failed.")

            await asyncio.sleep(self.poll_interval)

        logger.info("Scheduler worker stopped.")

    def stop(self):
        self._running = False

    async def run_once(self):
        claimed_jobs = await self._claim_jobs()

        for job_data in claimed_jobs:
            await self._execute_job(**job_data)

    
    async def _claim_jobs(self):
        now = datetime.now(timezone.utc)
        lease_until = now + timedelta(seconds=self.lease_seconds)

        claimed = []

        async with self.session_factory() as session:
            jobs_repo = ScheduledJobRepository(session)
            executions_repo = JobExecutionRepository(session)

            try:
                jobs = await jobs_repo.get_due_jobs(
                    now,
                    limit=self.batch_size,
                )

                for job in jobs:
                    scheduled_for = (
                        job.pending_scheduled_for or job.next_run_at
                    )

                    if scheduled_for is None:
                        continue

                    # Each job needs its own unique lease token.
                    lease_token = uuid.uuid4()

                    job.pending_scheduled_for = scheduled_for
                    job.locked_until = lease_until
                    job.lease_token = lease_token
                    job.last_run_at = now

                    attempt_number = (
                        await executions_repo.count_attempts(
                            job.id,
                            scheduled_for,
                        )
                    ) + 1

                    execution = await executions_repo.create(
                        job_id=job.id,
                        scheduled_for=scheduled_for,
                        status="running",
                        attempt_number=attempt_number,
                    )

                    claimed.append({
                        "job_id": job.id,
                        "execution_id": execution.id,
                        "task_type": job.task_type,
                        "payload": job.payload,
                        "attempt_number": attempt_number,
                        "max_retries": job.max_retries,
                        "lease_token": lease_token,
                        "retry_delay_seconds": job.retry_delay_seconds,
                        "scheduled_for": scheduled_for,
                    })

                await session.commit()

            except Exception:
                await session.rollback()
                raise

        return claimed
    
    async def _execute_job(self, **job_data):
        try:
            handler = task_registry.get(job_data["task_type"])
            result = await handler(job_data["payload"])

            await self._finish_success(
                job_data,
                result,
            )

        except Exception as exc:
            logger.exception(
                "Scheduled job %s failed.",
                job_data["job_id"],
            )

            await self._finish_failure(
                job_data,
                str(exc),
            )

    async def _finish_success(self, job_data, result):
        async with self.session_factory() as session:
            jobs_repo = ScheduledJobRepository(session)

            try:
                job = await jobs_repo.get_by_id(
                    job_data["job_id"],
                    for_update=True,
                )

                execution = await session.get(
                    JobExecution,
                    job_data["execution_id"],
                )

                if execution is None:
                    raise RuntimeError("Execution record disappeared.")

                if job is None or job.lease_token != job_data["lease_token"]:
                    execution.status = "abandoned"
                    execution.error = "Execution lease expired; job was claimed again."
                    execution.finished_at = datetime.now(timezone.utc)
                    await session.commit()
                    return

                execution.status = "succeeded"
                execution.result = str(result) if result is not None else None
                execution.finished_at = datetime.now(timezone.utc)

                job.locked_until = None
                job.lease_token = None

                if job.is_active:
                    self._advance_schedule(
                        job,
                        job_data["scheduled_for"],
                    )
                    job.pending_scheduled_for = None

                await session.commit()

            except Exception:
                await session.rollback()
                raise
            
            
            
    async def _finish_failure(self, job_data, error):
        async with self.session_factory() as session:
            jobs_repo = ScheduledJobRepository(session)

            try:
                job = await jobs_repo.get_by_id(
                    job_data["job_id"],
                    for_update=True,
                )

                execution = await session.get(
                    JobExecution,
                    job_data["execution_id"],
                )

                if execution is None:
                    raise RuntimeError("Execution record disappeared.")

                if job is None or job.lease_token != job_data["lease_token"]:
                    execution.status = "abandoned"
                    execution.error = "Execution lease expired; job was claimed again."
                    execution.finished_at = datetime.now(timezone.utc)
                    await session.commit()
                    return

                now = datetime.now(timezone.utc)

                execution.status = "failed"
                execution.error = error[:4000]
                execution.finished_at = now

                job.locked_until = None
                job.lease_token = None

                if not job.is_active:
                    job.pending_scheduled_for = None

                elif job_data["attempt_number"] <= job_data["max_retries"]:
                    # Retry the same scheduled occurrence.
                    job.next_run_at = now + timedelta(
                        seconds=job_data["retry_delay_seconds"]
                    )

                else:
                    # All retries exhausted.
                    self._advance_schedule(
                        job,
                        job_data["scheduled_for"],
                    )
                    job.pending_scheduled_for = None

                await session.commit()

            except Exception:
                await session.rollback()
                raise
 
 
 
    @staticmethod
    def _advance_schedule(
        job: ScheduledJob,
        previous: datetime,
    ) -> None:
        """Calculate the next occurrence of a scheduled job."""

        if job.schedule_type == "once":
            job.is_active = False
            job.next_run_at = None
            return

        if job.schedule_type == "cron":
            trigger = CronTrigger.from_crontab(
                job.cron_expression,
                timezone=job.timezone,
            )

            job.next_run_at = trigger.get_next_fire_time(
                previous_fire_time=previous,
                now=datetime.now(timezone.utc),
            )
