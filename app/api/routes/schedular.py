import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db_session
from app.schemas.scheduled_job import (
    ScheduledJobCreate,
    ScheduledJobResponse,
    JobExecutionResponse,
)
from app.services.scheduler_service import SchedulerService

router = APIRouter(
    prefix="/scheduler/jobs",
    tags=["Scheduler"],
)


def get_scheduler_service(
    session: AsyncSession = Depends(get_db_session),
) -> SchedulerService:
    return SchedulerService(session)


@router.post(
    "",
    response_model=ScheduledJobResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_scheduled_job(
    data: ScheduledJobCreate,
    service: SchedulerService = Depends(get_scheduler_service),
):
    try:
        return await service.create_job(data)
    except (ValueError, KeyError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc


@router.get(
    "",
    response_model=list[ScheduledJobResponse],
)
async def list_scheduled_jobs(
    active_only: bool = False,
    service: SchedulerService = Depends(get_scheduler_service),
):
    return await service.list_jobs(active_only=active_only)


@router.get(
    "/{job_id}",
    response_model=ScheduledJobResponse,
)
async def get_scheduled_job(
    job_id: uuid.UUID,
    service: SchedulerService = Depends(get_scheduler_service),
):
    job = await service.get_job(job_id)

    if job is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Scheduled job not found.",
        )

    return job


@router.delete(
    "/{job_id}",
    response_model=ScheduledJobResponse,
)
async def cancel_scheduled_job(
    job_id: uuid.UUID,
    service: SchedulerService = Depends(get_scheduler_service),
):
    job = await service.cancel_job(job_id)

    if job is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Scheduled job not found.",
        )

    return job


@router.get(
    "/{job_id}/executions",
    response_model=list[JobExecutionResponse],
)
async def get_scheduled_job_executions(
    job_id: uuid.UUID,
    limit: int = Query(default=50, ge=1, le=200),
    service: SchedulerService = Depends(get_scheduler_service),
):
    executions = await service.get_execution_history(
        job_id,
        limit=limit,
    )

    if executions is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Scheduled job not found.",
        )

    return executions
