import uuid

from sqlalchemy import select, or_
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.scheduled_job import ScheduledJob


class ScheduledJobRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def create(self, **kwargs) -> ScheduledJob:
        job = ScheduledJob(**kwargs)
        self.session.add(job)
        await self.session.flush()
        return job

    async def get_by_id(
        self,
        job_id: uuid.UUID,
        *,
        for_update: bool = False,
    ) -> ScheduledJob | None:
        statement = select(ScheduledJob).where(ScheduledJob.id == job_id)

        if for_update:
            statement = statement.with_for_update()

        result = await self.session.execute(statement)
        return result.scalar_one_or_none()

    async def list_all(
        self,
        *,
        active_only: bool = False,
    ) -> list[ScheduledJob]:
        statement = select(ScheduledJob).order_by(ScheduledJob.created_at.desc())

        if active_only:
            statement = statement.where(ScheduledJob.is_active.is_(True))

        result = await self.session.execute(statement)
        return list(result.scalars().all())




    async def get_due_jobs(self, now, limit: int = 20):
        statement = (
            select(ScheduledJob)
            .where(
                ScheduledJob.is_active.is_(True),
                ScheduledJob.next_run_at <= now,
                or_(
                    ScheduledJob.locked_until.is_(None),
                    ScheduledJob.locked_until <= now,
                ),
            )
            .order_by(ScheduledJob.next_run_at.asc())
            .limit(limit)
            .with_for_update(skip_locked=True)
        )

        result = await self.session.execute(statement)
        return list(result.scalars().all())

    async def deactivate(self, job: ScheduledJob) -> None:
        job.is_active = False
        await self.session.flush()
