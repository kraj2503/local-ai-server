"""Chat tools for the job assistant: discovery, ranked matches and tailored resumes.

Every tool is read-only except two explicit actions: starting a discovery run and
queueing a tailoring batch. Nothing is ever sent to an employer. Download links are
the same private PWA endpoints the Jobs tab uses.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field
from sqlalchemy import and_, select

from app.core.config import get_settings
from app.db.models.career_profile import CareerProfile
from app.db.models.job_discovery_report import JobDiscoveryReportDelivery
from app.db.models.job_listing import JobDiscoveryRun, JobDiscoveryRunJob, JobListing, JobMatch
from app.db.models.resume_manager import TailoredResume
from app.job_assistant.discovery_service import JobDiscoveryService
from app.job_assistant.report_pipeline import start_report_pipeline

logger = logging.getLogger(__name__)

JOB_TOOL_NAMES = {
    "list_job_matches",
    "get_job_discovery_status",
    "run_job_discovery",
    "tailor_resumes",
    "get_resume_batch_status",
}

BATCH_ITEMS_SHOWN = 10
_background_tasks: set[asyncio.Task] = set()
_discovery_running = False


class ListJobMatchesInput(BaseModel):
    limit: int = Field(default=5, ge=1, le=15, description="How many jobs to return.")
    min_score: int | None = Field(default=None, ge=0, le=100, description="Minimum match score.")
    only_new: bool = Field(default=False, description="Only jobs first found in the latest run.")
    query: str | None = Field(default=None, max_length=100, description="Words in title or company.")


class TailorResumesInput(BaseModel):
    top: int = Field(default=5, ge=1, le=15, description="Tailor the best N active matches.")
    min_score: int = Field(default=50, ge=0, le=100, description="Skip jobs scoring below this.")


class NoInput(BaseModel):
    pass


def _download_links(resume_id, has_docx: bool) -> str:
    base = f"/pwa/jobs/resume-manager/resumes/{resume_id}/download"
    links = [f"[PDF]({base}?format=pdf)"]
    if has_docx:
        links.append(f"[DOCX]({base}?format=docx)")
    return " ".join(links)


def build_job_tools(session, session_factory):
    """Request-scoped job tools. ``session_factory`` is used only by the background run."""

    async def _profile_revision() -> int:
        profile = await session.get(CareerProfile, 1)
        return profile.revision if profile is not None else 0

    async def list_job_matches(
        limit: int = 5,
        min_score: int | None = None,
        only_new: bool = False,
        query: str | None = None,
    ) -> str:
        revision = await _profile_revision()
        stmt = (
            select(JobListing, JobMatch)
            .join(JobMatch, and_(JobMatch.job_id == JobListing.id, JobMatch.profile_revision == revision))
            .where(JobListing.is_active.is_(True))
        )
        if min_score is not None:
            stmt = stmt.where(JobMatch.score >= min_score)
        if query:
            pattern = f"%{query.strip()}%"
            stmt = stmt.where(JobListing.title.ilike(pattern) | JobListing.company.ilike(pattern))
        if only_new:
            latest_run = (await session.execute(
                select(JobDiscoveryRun.id).order_by(JobDiscoveryRun.started_at.desc()).limit(1)
            )).scalar_one_or_none()
            if latest_run is None:
                return "No discovery run has happened yet."
            stmt = stmt.where(JobListing.id.in_(
                select(JobDiscoveryRunJob.job_id).where(
                    JobDiscoveryRunJob.run_id == latest_run,
                    JobDiscoveryRunJob.discovery_status == "new",
                )
            ))
        rows = (await session.execute(stmt.order_by(JobMatch.score.desc()).limit(limit))).all()
        if not rows:
            return "No saved openings match that. Try running job discovery."
        resumes = {}
        resume_rows = await session.execute(
            select(TailoredResume)
            .where(TailoredResume.job_id.in_([job.id for job, _ in rows]))
            .order_by(TailoredResume.created_at.desc())
        )
        for resume in resume_rows.scalars():
            resumes.setdefault(resume.job_id, resume)
        lines = []
        for rank, (job, match) in enumerate(rows, 1):
            where = ", ".join(part for part in (job.company, job.location) if part)
            line = f"{rank}. {job.title} | {where or job.source_domain} | score {match.score} ({match.category})"
            if job.canonical_url or job.application_url:
                line += f" | {job.application_url or job.canonical_url}"
            resume = resumes.get(job.id)
            if resume is not None:
                coverage = (resume.keyword_coverage or {}).get("pct")
                cov = f", keyword coverage {round(coverage)}%" if coverage is not None else ""
                line += f"\n   Tailored resume ready{cov}: {_download_links(resume.id, bool(resume.docx_relative_path))}"
            lines.append(line)
        return "\n".join(lines)

    async def get_job_discovery_status() -> str:
        run = (await session.execute(
            select(JobDiscoveryRun).order_by(JobDiscoveryRun.started_at.desc()).limit(1)
        )).scalar_one_or_none()
        if run is None:
            return "No discovery run has happened yet."
        text = (
            f"Latest run ({run.trigger}, {run.status}) started "
            f"{run.started_at.astimezone(ZoneInfo(get_settings().job_discovery_timezone)):%d %b %Y, %I:%M %p %Z}: "
            f"{run.inserted_count} new, {run.updated_count} updated, {run.duplicate_count} duplicates."
        )
        delivery = (await session.execute(
            select(JobDiscoveryReportDelivery).where(JobDiscoveryReportDelivery.run_id == run.id)
        )).scalar_one_or_none()
        if delivery is not None:
            text += f" Report email: {delivery.status}, {delivery.attached_resume_count or 0} tailored resume(s)."
            if delivery.resume_batch_id and (delivery.attached_resume_count or 0) > 0:
                text += f" ZIP: [download](/pwa/jobs/discovery/runs/{run.id}/resumes.zip)"
        if _discovery_running:
            text += " A chat-started discovery run is still in progress."
        return text

    async def _discovery_in_background() -> None:
        global _discovery_running
        try:
            async with session_factory() as bg_session:
                result = await JobDiscoveryService(bg_session).run(max_candidates=100, trigger="manual")
                await start_report_pipeline(bg_session, result)
        except Exception:
            logger.exception("Chat-started job discovery failed")
        finally:
            _discovery_running = False

    async def run_job_discovery() -> str:
        global _discovery_running
        if _discovery_running:
            return "A discovery run started from chat is already in progress."
        recent = datetime.now(timezone.utc) - timedelta(hours=2)
        busy = (await session.execute(
            select(JobDiscoveryRun.id).where(
                JobDiscoveryRun.status == "running", JobDiscoveryRun.started_at >= recent
            ).limit(1)
        )).scalar_one_or_none()
        if busy is not None:
            return "A discovery run is already in progress. Ask for the discovery status in a few minutes."
        _discovery_running = True
        task = asyncio.create_task(_discovery_in_background())
        _background_tasks.add(task)
        task.add_done_callback(_background_tasks.discard)
        return (
            "Job discovery started in the background. It can take several minutes. "
            "Ask for the discovery status later; the report email and tailored resumes follow the normal pipeline."
        )

    async def tailor_resumes(top: int = 5, min_score: int = 50) -> str:
        from app.services.resume_manager_service import ResumeBatchUnavailable, enqueue_resume_batch

        revision = await _profile_revision()
        job_ids = [
            row[0] for row in (await session.execute(
                select(JobListing.id)
                .join(JobMatch, and_(JobMatch.job_id == JobListing.id, JobMatch.profile_revision == revision))
                .where(JobListing.is_active.is_(True), JobMatch.score >= min_score)
                .order_by(JobMatch.score.desc())
                .limit(top)
            )).all()
        ]
        if not job_ids:
            return f"No active openings score {min_score} or higher, so nothing was queued."
        try:
            batch = await enqueue_resume_batch(session, job_ids=job_ids, trigger="manual", reject_if_busy=True)
        except ResumeBatchUnavailable as exc:
            return f"Could not start tailoring: {exc.detail}"
        return (
            f"Queued tailored resumes for the top {len(job_ids)} openings (batch {str(batch.id)[:8]}). "
            "Ask for the resume batch status to get the download links."
        )

    async def get_resume_batch_status() -> str:
        from app.services.resume_manager_service import get_latest_resume_batch

        batch = await get_latest_resume_batch(session)
        if batch is None:
            return "No resume batch has run yet."
        lines = [
            f"Batch {batch['id'][:8]} ({batch.get('trigger', 'manual')}): {batch['status']}, "
            f"{batch['ready_count']} ready, {batch['failed_count']} failed of {batch['total_count']}."
        ]
        items = sorted(batch["items"], key=lambda item: -(item.get("match_score") or 0))
        failed = [item for item in items if item["status"] == "failed"]
        shown = (items[:BATCH_ITEMS_SHOWN] + [item for item in failed if item not in items[:BATCH_ITEMS_SHOWN]])[:BATCH_ITEMS_SHOWN + 5]
        if len(items) > len(shown):
            lines.append(f"Showing the {len(shown)} best-scoring items; the rest are in the Jobs tab.")
        for item in shown:
            line = f"- {item['title']} at {item['company'] or 'unknown'}: {item['status']}"
            if item.get("tailored_resume_id"):
                line += f" {_download_links(item['tailored_resume_id'], bool(item.get('has_docx')))}"
            lines.append(line)
        return "\n".join(lines)

    return [
        StructuredTool.from_function(
            name="list_job_matches",
            description=(
                "List the user's best saved job openings by match score, with tailored-resume "
                "download links when they exist. Use for 'show my top jobs' or 'any new matches'."
            ),
            coroutine=list_job_matches,
            args_schema=ListJobMatchesInput,
        ),
        StructuredTool.from_function(
            name="get_job_discovery_status",
            description="Report the latest job discovery run, its report email status and the resumes ZIP link.",
            coroutine=get_job_discovery_status,
            args_schema=NoInput,
        ),
        StructuredTool.from_function(
            name="run_job_discovery",
            description="Start a job discovery run in the background now. Only when the user asks to search for jobs.",
            coroutine=run_job_discovery,
            args_schema=NoInput,
        ),
        StructuredTool.from_function(
            name="tailor_resumes",
            description=(
                "Queue tailored one-page resumes for the best N active job matches. Only when the user "
                "asks to tailor or generate resumes. Never sends anything to employers."
            ),
            coroutine=tailor_resumes,
            args_schema=TailorResumesInput,
        ),
        StructuredTool.from_function(
            name="get_resume_batch_status",
            description="Show the latest tailored-resume batch, per-job status and PDF/DOCX download links.",
            coroutine=get_resume_batch_status,
            args_schema=NoInput,
        ),
    ]
