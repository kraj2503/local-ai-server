"""Discovery report orchestration: tailor resumes for new matches, then email one report."""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.db.models.career_profile import CareerProfile
from app.db.models.job_discovery_report import JobDiscoveryReportDelivery
from app.db.models.job_listing import JobDiscoveryRun, JobDiscoveryRunJob, JobListing, JobMatch
from app.job_assistant.reporting import (
    claim_delivery,
    deliver_discovery_report,
    report_config_status,
    send_claimed_report,
)
from app.services.resume_manager_service import ResumeBatchUnavailable, enqueue_resume_batch

logger = logging.getLogger(__name__)

# A claim that never advanced (process died between claim and enqueue) is released after this.
PREPARING_STALE_MINUTES = 15

_REASON_TEXT = {
    "no_latex": "the LaTeX engine is not installed",
    "no_profile": "the career profile is not verified yet",
    "no_resume_version": "no master resume version is active",
    "no_jobs": "there were no jobs to tailor",
}


async def select_resume_candidates(
    session: AsyncSession, run_id: uuid.UUID, profile_revision: int, *, min_score: int, limit: int,
) -> list[uuid.UUID]:
    """New jobs of this run that are strong/possible matches, best score first."""
    rows = await session.execute(
        select(JobListing.id)
        .join(JobDiscoveryRunJob, JobDiscoveryRunJob.job_id == JobListing.id)
        .join(
            JobMatch,
            (JobMatch.job_id == JobListing.id) & (JobMatch.profile_revision == profile_revision),
        )
        .where(
            JobDiscoveryRunJob.run_id == run_id,
            JobDiscoveryRunJob.discovery_status == "new",
            JobMatch.score >= min_score,
            JobMatch.category.in_(["strong_match", "possible_match"]),
            JobListing.is_active.is_(True),
        )
        .order_by(JobMatch.score.desc(), JobListing.discovered_at.desc(), JobListing.id.asc())
        .limit(limit)
    )
    return list(rows.scalars().all())


async def _transition(
    session: AsyncSession, run_id: uuid.UUID, from_statuses: list[str], to_status: str,
) -> bool:
    """Atomic compare-and-set so the worker hook and the sweeper never both send."""
    result = await session.execute(
        update(JobDiscoveryReportDelivery)
        .where(JobDiscoveryReportDelivery.run_id == run_id, JobDiscoveryReportDelivery.status.in_(from_statuses))
        .values(status=to_status)
        .returning(JobDiscoveryReportDelivery.id)
    )
    won = result.scalar_one_or_none() is not None
    await session.commit()
    return won


async def start_report_pipeline(session: AsyncSession, run: JobDiscoveryRun) -> str:
    """Called when a discovery run ends. Never waits for tailoring."""
    settings = get_settings()
    recipient, problem = report_config_status(settings)
    if recipient is None:
        return problem or "not_configured"
    if not settings.job_report_attach_resumes:
        return await deliver_discovery_report(session, run)

    claimed, existing = await claim_delivery(session, run, "preparing")
    if not claimed:
        return existing

    async def send_now(note: str | None) -> str:
        if not await _transition(session, run.id, ["preparing"], "sending"):
            return "already_claimed"
        return await send_claimed_report(session, run, note=note)

    try:
        profile = await session.get(CareerProfile, 1)
        revision = int(profile.revision or 0) if profile is not None else 0
        job_ids = await select_resume_candidates(
            session, run.id, revision,
            min_score=settings.job_report_resume_min_score,
            limit=settings.job_report_resume_max_per_run,
        )
        if not job_ids:
            return await send_now("No new suitable jobs in this run, so no resumes were generated.")
        try:
            batch = await enqueue_resume_batch(
                session, job_ids=job_ids, trigger="discovery", discovery_run_id=run.id,
                options={"skip_research": not settings.resume_auto_company_research},
            )
        except ResumeBatchUnavailable as exc:
            await session.rollback()
            return await send_now(f"Resumes were not generated: {_REASON_TEXT.get(exc.reason, exc.detail)}.")
        await session.execute(
            update(JobDiscoveryReportDelivery)
            .where(JobDiscoveryReportDelivery.run_id == run.id, JobDiscoveryReportDelivery.status == "preparing")
            .values(
                status="awaiting_resumes", resume_batch_id=batch.id,
                ready_after=datetime.now(timezone.utc) + timedelta(minutes=settings.job_report_resume_wait_minutes),
            )
        )
        await session.commit()
        return "awaiting_resumes"
    except Exception:
        await session.rollback()
        logger.exception("Report pipeline failed for run %s; sending the workbook only", run.id)
        return await send_now("Resume generation could not be started; only the workbook is attached.")


async def deliver_pending_report(
    session_factory: async_sessionmaker[AsyncSession], discovery_run_id: uuid.UUID, *, note: str | None = None,
) -> str:
    """Send the held report if nobody else has. Safe to call from the worker and the sweeper."""
    async with session_factory() as session:
        if not await _transition(session, discovery_run_id, ["awaiting_resumes"], "sending"):
            return "not_pending"
        run = await session.get(JobDiscoveryRun, discovery_run_id)
        if run is None:
            return "missing_run"
        return await send_claimed_report(session, run, note=note)


async def sweep_due_reports(session_factory: async_sessionmaker[AsyncSession]) -> int:
    """Send reports whose wait deadline passed (worker down/stuck) or whose claim went stale."""
    now = datetime.now(timezone.utc)
    async with session_factory() as session:
        due = (await session.execute(
            select(JobDiscoveryReportDelivery.run_id).where(
                JobDiscoveryReportDelivery.status == "awaiting_resumes",
                JobDiscoveryReportDelivery.ready_after < now,
            )
        )).scalars().all()
        stale = (await session.execute(
            select(JobDiscoveryReportDelivery.run_id).where(
                JobDiscoveryReportDelivery.status == "preparing",
                JobDiscoveryReportDelivery.created_at < now - timedelta(minutes=PREPARING_STALE_MINUTES),
            )
        )).scalars().all()
    sent = 0
    for run_id in due:
        try:
            result = await deliver_pending_report(
                session_factory, run_id,
                note="The report was sent without waiting longer for resumes; any not finished are marked in the workbook.",
            )
            sent += result in {"sent", "unknown", "failed"}
        except Exception:
            logger.exception("Report sweeper failed for run %s", run_id)
    for run_id in stale:
        try:
            async with session_factory() as session:
                if await _transition(session, run_id, ["preparing"], "sending"):
                    run = await session.get(JobDiscoveryRun, run_id)
                    if run is not None:
                        await send_claimed_report(session, run, note="Resume generation was not started; only the workbook is attached.")
                        sent += 1
        except Exception:
            logger.exception("Report sweeper failed for stale run %s", run_id)
    return sent
