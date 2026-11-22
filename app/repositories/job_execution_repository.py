from datetime import datetime
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.job_execution import JobExecution


class JobExecutionRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def create(self, **kwargs) -> JobExecution:
        execution = JobExecution(**kwargs)
        self.session.add(execution)
        await self.session.flush()
        return execution

    async def count_attempts(
        self,
        job_id: UUID,
        scheduled_for: datetime,
    ) -> int:
        statement = (
            select(func.count())
            .select_from(JobExecution)
            .where(
                JobExecution.job_id == job_id,
                JobExecution.scheduled_for == scheduled_for,
            )
        )

        result = await self.session.execute(statement)
        return result.scalar_one()

    async def list_for_job(
        self,
        job_id: UUID,
        limit: int = 50,
    ) -> list[JobExecution]:
        statement = (
            select(JobExecution)
            .where(JobExecution.job_id == job_id)
            .order_by(JobExecution.started_at.desc())
            .limit(limit)
        )

        result = await self.session.execute(statement)
        return list(result.scalars().all())
