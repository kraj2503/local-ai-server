from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from fastapi import Response
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.pwa_auth import require_pwa_session, verify_same_origin
from app.db.models.career_profile import CareerProfile
from app.db.models.job_listing import JobDiscoveryRun, JobDiscoveryRunJob, JobListing, JobMatch
from app.db.models.job_discovery_report import JobDiscoveryReportDelivery
from app.db.models.resume_manager import ResumeBatchRun, TailoredResume
from app.job_assistant.resume_bundle import (
    build_resume_bundle, profile_full_name, resumes_zip_filename, zip_timestamp_label,
)
from app.db.models.job_research import CompanySource, RecruiterContact
from app.db.models.scheduled_job import ScheduledJob
from app.db.session import get_db_session
from app.job_assistant.discovery_service import JobDiscoveryService
from app.job_assistant.discovery_history import calculate_discovery_freshness
from app.job_assistant.report_pipeline import start_report_pipeline
from app.schemas.job_assistant import (
    JobDiscoveryRequest,
    JobDiscoveryRunResponse,
    JobDiscoveryHistoryItem,
    JobDiscoveryStatusResponse,
    JobListingListResponse,
    JobListingResponse,
    JobRunReportSummary,
    JobTailoredResumeSummary,
    JobMatchSummary,
    CompanySourceResponse,
    RecruiterContactResponse,
)

router = APIRouter(
    prefix="/pwa/jobs",
    tags=["Job Discovery"],
    dependencies=[Depends(require_pwa_session)],
)


def _serialize_job(
    job: JobListing,
    match: JobMatch | None,
    discovery_status: str | None = None,
) -> JobListingResponse:
    match_summary = JobMatchSummary()
    if match is not None:
        match_summary = JobMatchSummary(
            score=match.score,
            category=match.category,
            matched_skills=match.matched_skills or [],
            missing_skills=match.missing_skills or [],
            reasons=match.reasons or [],
            profile_revision=match.profile_revision,
        )
    return JobListingResponse(
        id=job.id,
        title=job.title,
        company=job.company,
        location=job.location,
        source_domain=job.source_domain,
        canonical_url=job.canonical_url,
        source_name=job.source_name,
        application_url=job.application_url,
        salary_text=job.salary_text,
        experience_required=job.experience_required,
        employment_type=job.employment_type,
        work_arrangement=job.work_arrangement,
        posted_at=job.posted_at,
        discovered_at=job.discovered_at,
        last_seen_at=job.last_seen_at,
        first_seen_at=job.first_seen_at,
        last_checked_at=job.last_checked_at,
        discovery_freshness=calculate_discovery_freshness(job.last_seen_at),
        discovery_status=discovery_status,
        description=job.description,
        extraction_confidence=job.extraction_confidence,
        verification_status=job.verification_status,
        source_type=job.source_type,
        required_skills=job.required_skills or [],
        match=match_summary,
    )


async def _latest_tailored_resumes(
    session: AsyncSession, job_ids: list[uuid.UUID]
) -> dict[uuid.UUID, JobTailoredResumeSummary]:
    """Newest tailored resume per job, for the cards in the job list."""
    if not job_ids:
        return {}
    rows = await session.execute(
        select(TailoredResume)
        .where(TailoredResume.job_id.in_(job_ids))
        .order_by(TailoredResume.created_at.desc())
    )
    latest: dict[uuid.UUID, JobTailoredResumeSummary] = {}
    for resume in rows.scalars():
        if resume.job_id in latest:
            continue
        coverage = resume.keyword_coverage or {}
        latest[resume.job_id] = JobTailoredResumeSummary(
            id=resume.id,
            created_at=resume.created_at,
            has_docx=bool(resume.docx_relative_path),
            coverage_pct=coverage.get("pct"),
            covered=list(coverage.get("covered") or []),
            missing_backed=list(coverage.get("missing_backed") or []),
            missing_unbacked=list(coverage.get("missing_unbacked") or []),
        )
    return latest


@router.post("/discovery/run", response_model=JobDiscoveryRunResponse)
async def run_job_discovery(
    payload: JobDiscoveryRequest,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
):
    verify_same_origin(request)
    try:
        result = await JobDiscoveryService(session).run(
            max_candidates=payload.max_candidates,
            max_jobs=payload.max_jobs,
            trigger="manual",
        )
        await start_report_pipeline(session, result)
        return result
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/openings", response_model=JobListingListResponse)
async def list_job_openings(
    q: str | None = Query(default=None, max_length=200),
    category: str | None = Query(default=None, pattern="^(strong_match|possible_match|poor_match)$"),
    min_score: int | None = Query(default=None, ge=0, le=100),
    discovery_status: str | None = Query(default=None, pattern="^(new|known|rediscovered)$"),
    freshness: str | None = Query(default=None, pattern="^(fresh|aging|stale)$"),
    sort_by: str = Query(default="match_score", pattern="^(match_score|newest|last_seen|title)$"),
    sort_order: str = Query(default="desc", pattern="^(asc|desc)$"),
    limit: int = Query(default=30, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_db_session),
):
    profile = await session.get(CareerProfile, 1)
    profile_revision = profile.revision if profile is not None else 0
    latest_discovery_status = (
        select(JobDiscoveryRunJob.discovery_status)
        .where(JobDiscoveryRunJob.job_id == JobListing.id)
        .order_by(JobDiscoveryRunJob.seen_at.desc())
        .limit(1)
        .scalar_subquery()
    )
    conditions = [JobListing.is_active.is_(True)]
    if q:
        pattern = f"%{q.strip()}%"
        conditions.append(
            or_(
                JobListing.title.ilike(pattern),
                JobListing.company.ilike(pattern),
                JobListing.location.ilike(pattern),
                JobListing.source_domain.ilike(pattern),
                JobListing.description.ilike(pattern),
            )
        )
    if category:
        conditions.append(JobMatch.category == category)
    if min_score is not None:
        conditions.append(JobMatch.score >= min_score)
    if discovery_status:
        conditions.append(latest_discovery_status == discovery_status)
    if freshness:
        # Keep freshness semantics identical to the serializer (7/30 day thresholds).
        now = datetime.now(timezone.utc)
        seven_day_cutoff = now - timedelta(days=7)
        thirty_day_cutoff = now - timedelta(days=30)
        if freshness == "fresh":
            conditions.append(JobListing.last_seen_at >= seven_day_cutoff)
        elif freshness == "aging":
            conditions.extend([
                JobListing.last_seen_at < seven_day_cutoff,
                JobListing.last_seen_at >= thirty_day_cutoff,
            ])
        else:
            conditions.append(JobListing.last_seen_at < thirty_day_cutoff)

    base = (
        select(JobListing, JobMatch, latest_discovery_status.label("discovery_status"))
        .outerjoin(
            JobMatch,
            and_(
                JobMatch.job_id == JobListing.id,
                JobMatch.profile_revision == profile_revision,
            ),
        )
        .where(*conditions)
    )
    total_result = await session.execute(
        select(func.count(JobListing.id))
        .select_from(JobListing)
        .outerjoin(
            JobMatch,
            and_(
                JobMatch.job_id == JobListing.id,
                JobMatch.profile_revision == profile_revision,
            ),
        )
        .where(*conditions)
    )
    total = total_result.scalar_one()
    sort_columns = {
        "match_score": JobMatch.score,
        "newest": JobListing.discovered_at,
        "last_seen": JobListing.last_seen_at,
        "title": JobListing.title,
    }
    sort_column = sort_columns[sort_by]
    ordering = sort_column.asc() if sort_order == "asc" else sort_column.desc()
    if sort_by == "match_score":
        ordering = ordering.nullslast()
    rows_result = await session.execute(
        base.order_by(ordering, JobListing.discovered_at.desc(), JobListing.id.asc())
        .limit(limit).offset(offset)
    )
    rows = rows_result.all()
    tailored = await _latest_tailored_resumes(session, [job.id for job, _, _ in rows])
    items = [_serialize_job(job, match, discovery_status) for job, match, discovery_status in rows]
    for item in items:
        item.tailored_resume = tailored.get(item.id)
    return JobListingListResponse(
        items=items,
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/openings/{job_id}", response_model=JobListingResponse)
async def get_job_opening(
    job_id: uuid.UUID,
    session: AsyncSession = Depends(get_db_session),
):
    profile = await session.get(CareerProfile, 1)
    profile_revision = profile.revision if profile is not None else 0
    latest_discovery_status = (
        select(JobDiscoveryRunJob.discovery_status)
        .where(JobDiscoveryRunJob.job_id == JobListing.id)
        .order_by(JobDiscoveryRunJob.seen_at.desc())
        .limit(1)
        .scalar_subquery()
    )
    result = await session.execute(
        select(JobListing, JobMatch, latest_discovery_status.label("discovery_status"))
        .outerjoin(
            JobMatch,
            and_(
                JobMatch.job_id == JobListing.id,
                JobMatch.profile_revision == profile_revision,
            ),
        )
        .where(JobListing.id == job_id)
    )
    row = result.one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Job opening not found.")
    detail = _serialize_job(row[0], row[1], row[2])
    detail.tailored_resume = (await _latest_tailored_resumes(session, [job_id])).get(job_id)
    return detail


@router.get(
    "/openings/{job_id}/discovery-history",
    response_model=list[JobDiscoveryHistoryItem],
)
async def list_job_discovery_history(
    job_id: uuid.UUID,
    limit: int = Query(default=20, ge=1, le=100),
    session: AsyncSession = Depends(get_db_session),
):
    job = await session.get(JobListing, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job opening not found.")
    result = await session.execute(
        select(JobDiscoveryRunJob, JobDiscoveryRun)
        .join(JobDiscoveryRun, JobDiscoveryRun.id == JobDiscoveryRunJob.run_id)
        .where(JobDiscoveryRunJob.job_id == job_id)
        .order_by(JobDiscoveryRun.started_at.desc())
        .limit(limit)
    )
    return [
        JobDiscoveryHistoryItem(
            run_id=run.id,
            trigger=run.trigger,
            run_status=run.status,
            discovery_status=association.discovery_status,
            run_started_at=run.started_at,
            run_finished_at=run.finished_at,
            seen_at=association.seen_at,
        )
        for association, run in result.all()
    ]


@router.get("/discovery/runs", response_model=list[JobDiscoveryRunResponse])
async def list_discovery_runs(
    limit: int = Query(default=20, ge=1, le=100),
    session: AsyncSession = Depends(get_db_session),
):
    result = await session.execute(
        select(JobDiscoveryRun)
        .order_by(JobDiscoveryRun.started_at.desc())
        .limit(limit)
    )
    runs = list(result.scalars().all())
    deliveries = {}
    if runs:
        delivery_rows = await session.execute(
            select(JobDiscoveryReportDelivery).where(
                JobDiscoveryReportDelivery.run_id.in_([run.id for run in runs])
            )
        )
        deliveries = {row.run_id: row for row in delivery_rows.scalars()}
    responses = []
    for run in runs:
        response = JobDiscoveryRunResponse.model_validate(run)
        delivery = deliveries.get(run.id)
        if delivery is not None:
            response.report = JobRunReportSummary(
                status=delivery.status,
                attached_resume_count=delivery.attached_resume_count or 0,
                sent_at=delivery.sent_at,
                ready_after=delivery.ready_after,
                has_zip=bool(delivery.resume_batch_id and (delivery.attached_resume_count or 0) > 0),
            )
        responses.append(response)
    return responses


@router.get("/discovery/runs/{run_id}/resumes.zip")
async def download_run_resumes_zip(
    run_id: uuid.UUID,
    session: AsyncSession = Depends(get_db_session),
):
    delivery = (await session.execute(
        select(JobDiscoveryReportDelivery).where(JobDiscoveryReportDelivery.run_id == run_id)
    )).scalar_one_or_none()
    if delivery is None or delivery.resume_batch_id is None:
        raise HTTPException(status_code=404, detail="This run has no tailored resumes.")
    bundle = await build_resume_bundle(
        session,
        delivery.resume_batch_id,
        max_bytes=int(get_settings().job_report_attachment_max_mb * 1024 * 1024),
    )
    if bundle.zip_bytes is None:
        raise HTTPException(status_code=410, detail="The tailored resume files are no longer available.")
    batch = await session.get(ResumeBatchRun, delivery.resume_batch_id)
    full_name = await profile_full_name(session, batch.profile_revision if batch else None)
    return Response(
        content=bundle.zip_bytes,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{resumes_zip_filename(full_name, zip_timestamp_label())}"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/discovery/status", response_model=JobDiscoveryStatusResponse)
async def discovery_status(session: AsyncSession = Depends(get_db_session)):
    settings = get_settings()
    scheduled = await session.execute(
        select(ScheduledJob)
        .where(
            ScheduledJob.task_type == "job_discovery",
        )
        .limit(1)
    )
    schedule = scheduled.scalar_one_or_none()
    last_run_result = await session.execute(
        select(JobDiscoveryRun)
        .order_by(JobDiscoveryRun.started_at.desc())
        .limit(1)
    )
    last_run = last_run_result.scalar_one_or_none()
    return JobDiscoveryStatusResponse(
        enabled=bool(schedule and schedule.is_active),
        cron_expression=(schedule.cron_expression if schedule else settings.job_discovery_cron),
        timezone=(schedule.timezone if schedule else settings.job_discovery_timezone),
        next_run_at=(schedule.next_run_at if schedule else None),
        last_run=last_run,
    )


@router.get("/hr/contacts", response_model=list[RecruiterContactResponse])
async def list_recruiter_contacts(
    company: str | None = Query(default=None, max_length=300),
    min_confidence: int = Query(default=0, ge=0, le=100),
    limit: int = Query(default=50, ge=1, le=100),
    session: AsyncSession = Depends(get_db_session),
):
    conditions = [RecruiterContact.confidence >= min_confidence]
    if company:
        conditions.append(RecruiterContact.company_name.ilike(f"%{company.strip()}%"))
    result = await session.execute(
        select(RecruiterContact).where(*conditions)
        .order_by(RecruiterContact.confidence.desc(), RecruiterContact.last_verified_at.desc())
        .limit(limit)
    )
    return list(result.scalars().all())


@router.get("/hr/company-sources", response_model=list[CompanySourceResponse])
async def list_company_sources(
    company: str | None = Query(default=None, max_length=300),
    source_type: str | None = Query(default=None, max_length=40),
    limit: int = Query(default=50, ge=1, le=100),
    session: AsyncSession = Depends(get_db_session),
):
    query = select(CompanySource)
    if company:
        query = query.where(CompanySource.company_name.ilike(f"%{company.strip()}%"))
    if source_type:
        query = query.where(CompanySource.source_type == source_type)
    result = await session.execute(
        query.order_by(CompanySource.relevance_score.desc(), CompanySource.last_verified_at.desc()).limit(limit)
    )
    return list(result.scalars().all())
