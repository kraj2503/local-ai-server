from __future__ import annotations

import asyncio
import hashlib
import logging
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.db.models.career_profile import CareerProfileRevision
from app.db.models.job_listing import JobListing, JobMatch
from app.db.models.resume_manager import ResumeApplicationEmail, ResumeBatchItem, ResumeBatchRun, ResumeVersion, TailoredResume
from app.job_assistant.matching import calculate_job_match
from app.services.latex_resume_service import GENERATOR_VERSION, ResumeGenerationError, generate_one_page_resume
from app.services.resume_company_research import research_company_role
from app.services.resume_manager_service import resolve_private_path

logger = logging.getLogger(__name__)


class ResumeManagerWorker:
    """Persistent, sequential per-job processing worker with restart recovery."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        poll_interval: float = 2.0,
        lease_seconds: int = 300,
    ):
        self.session_factory = session_factory
        self.poll_interval = poll_interval
        self.lease_seconds = lease_seconds
        self._running = False
        self.worker_id = uuid.uuid4()

    def stop(self) -> None:
        self._running = False

    async def recover_interrupted(self) -> None:
        """Release work left by a process shutdown; completed item artefacts are retained."""
        async with self.session_factory() as session:
            now = datetime.now(timezone.utc)
            stale_ids_result = await session.execute(
                select(ResumeBatchRun.id).where(
                    ResumeBatchRun.status == "processing",
                    or_(ResumeBatchRun.lease_until.is_(None), ResumeBatchRun.lease_until < now),
                )
            )
            stale_ids = list(stale_ids_result.scalars().all())
            if stale_ids:
                await session.execute(
                    update(ResumeBatchItem)
                    .where(ResumeBatchItem.run_id.in_(stale_ids), ResumeBatchItem.status == "processing")
                    .values(status="queued", stage="queued", progress_message="Resuming after server restart")
                )
                await session.execute(
                    update(ResumeBatchRun)
                    .where(ResumeBatchRun.id.in_(stale_ids))
                    .values(status="queued", current_job_id=None, current_stage="queued", worker_token=None, lease_until=None)
                )
            # A process can exit after committing 'sending' but before it records
            # the SMTP result. After a conservative grace window, mark this as
            # uncertain rather than leave a permanently stuck button or retry it.
            uncertain_cutoff = now - timedelta(minutes=10)
            uncertain = await session.execute(
                update(ResumeApplicationEmail)
                .where(
                    ResumeApplicationEmail.status == "sending",
                    ResumeApplicationEmail.created_at < uncertain_cutoff,
                )
                .values(
                    status="unknown",
                    error="Server restarted while SMTP delivery was in progress. Check Gmail Sent before any retry.",
                )
            )
            await session.commit()
            logger.info(
                "Resume Manager restart recovery inspected %s stale run(s) and marked %s uncertain SMTP send(s)",
                len(stale_ids), uncertain.rowcount or 0,
            )

    async def run_forever(self) -> None:
        self._running = True
        logger.info("Resume Manager worker %s started", self.worker_id)
        sweeper = asyncio.create_task(self._sweep_loop())
        try:
            await self._run_loop()
        finally:
            sweeper.cancel()
            try:
                await sweeper
            except asyncio.CancelledError:
                pass
        logger.info("Resume Manager worker stopped")

    async def _sweep_loop(self) -> None:
        """Independent of batch processing so a held report is never stranded."""
        from app.job_assistant.report_pipeline import sweep_due_reports

        while self._running:
            try:
                await asyncio.sleep(60)
                await sweep_due_reports(self.session_factory)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Discovery report sweep failed; retrying in 60s")

    async def _notify_report(self, run_id: uuid.UUID) -> None:
        """A finished auto batch releases its held discovery report. Never raises."""
        try:
            async with self.session_factory() as session:
                run = await session.get(ResumeBatchRun, run_id)
                discovery_run_id = run.discovery_run_id if run is not None else None
            if discovery_run_id is None:
                return
            from app.job_assistant.report_pipeline import deliver_pending_report

            await deliver_pending_report(self.session_factory, discovery_run_id)
        except Exception:
            logger.exception("Could not deliver discovery report for resume batch %s", run_id)

    async def _run_loop(self) -> None:
        recovery_complete = False
        while self._running:
            try:
                # Recovery is retried until the database is reachable. A transient
                # startup DB outage must not escape this background task and break
                # FastAPI lifespan shutdown (for example, unrelated chat streams).
                if not recovery_complete:
                    await self.recover_interrupted()
                    recovery_complete = True
                run_id = await self._claim_run()
                if run_id is None:
                    await asyncio.sleep(self.poll_interval)
                    continue
                await self._process_run(run_id)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Resume Manager worker iteration failed; retrying")
                await asyncio.sleep(self.poll_interval)

    async def _claim_run(self) -> uuid.UUID | None:
        async with self.session_factory() as session:
            now = datetime.now(timezone.utc)
            result = await session.execute(
                select(ResumeBatchRun)
                .where(
                    or_(
                        ResumeBatchRun.status == "queued",
                        (ResumeBatchRun.status == "processing") & (ResumeBatchRun.lease_until < now),
                    )
                )
                .order_by(ResumeBatchRun.created_at.asc(), ResumeBatchRun.id.asc())
                .with_for_update(skip_locked=True)
                .limit(1)
            )
            run = result.scalar_one_or_none()
            if run is None:
                return None
            # Re-queue an item that was in-flight when its previous worker lease expired.
            await session.execute(
                update(ResumeBatchItem)
                .where(ResumeBatchItem.run_id == run.id, ResumeBatchItem.status == "processing")
                .values(status="queued", stage="queued", progress_message="Resuming after worker lease expiry")
            )
            run.status = "processing"
            run.worker_token = self.worker_id
            run.lease_until = now + timedelta(seconds=self.lease_seconds)
            run.started_at = run.started_at or now
            run.current_stage = "starting"
            await session.commit()
            return run.id

    async def _heartbeat(self, run_id: uuid.UUID, *, job_id: uuid.UUID | None = None, stage: str | None = None) -> bool:
        async with self.session_factory() as session:
            result = await session.execute(
                select(ResumeBatchRun).where(ResumeBatchRun.id == run_id).with_for_update()
            )
            run = result.scalar_one_or_none()
            if run is None or run.worker_token != self.worker_id:
                return False
            if run.cancel_requested:
                return False
            run.lease_until = datetime.now(timezone.utc) + timedelta(seconds=self.lease_seconds)
            if job_id is not None:
                run.current_job_id = job_id
            if stage is not None:
                run.current_stage = stage
            await session.commit()
            return True

    async def _set_item_stage(self, run_id: uuid.UUID, item_id: uuid.UUID, stage: str, message: str) -> bool:
        async with self.session_factory() as session:
            run_result = await session.execute(select(ResumeBatchRun).where(ResumeBatchRun.id == run_id))
            run = run_result.scalar_one_or_none()
            if run is None or run.cancel_requested or run.worker_token != self.worker_id:
                return False
            item = await session.get(ResumeBatchItem, item_id)
            if item is None:
                return False
            item.status = "processing"
            item.stage = stage
            item.progress_message = message[:500]
            item.started_at = item.started_at or datetime.now(timezone.utc)
            run.current_job_id = item.job_id
            run.current_stage = stage
            run.lease_until = datetime.now(timezone.utc) + timedelta(seconds=self.lease_seconds)
            await session.commit()
            return True

    async def _process_run(self, run_id: uuid.UUID) -> None:
        while self._running:
            async with self.session_factory() as session:
                run = await session.get(ResumeBatchRun, run_id)
                if run is None:
                    return
                if run.worker_token != self.worker_id:
                    return
                if run.cancel_requested:
                    pending = await session.execute(
                        select(ResumeBatchItem).where(
                            ResumeBatchItem.run_id == run_id,
                            ResumeBatchItem.status.in_(["queued", "processing"]),
                        )
                    )
                    for item in pending.scalars().all():
                        item.status = "cancelled"
                        item.stage = "cancelled"
                        item.progress_message = "Cancelled by user"
                        item.completed_at = datetime.now(timezone.utc)
                    run.status = "cancelled"
                    run.current_stage = "cancelled"
                    run.finished_at = datetime.now(timezone.utc)
                    run.worker_token = None
                    run.lease_until = None
                    await session.commit()
                    await self._notify_report(run_id)
                    return
                item_result = await session.execute(
                    select(ResumeBatchItem)
                    .where(ResumeBatchItem.run_id == run_id, ResumeBatchItem.status == "queued")
                    .order_by(ResumeBatchItem.created_at.asc(), ResumeBatchItem.id.asc())
                    .limit(1)
                )
                item = item_result.scalar_one_or_none()
                if item is None:
                    counts = await session.execute(
                        select(ResumeBatchItem.status).where(ResumeBatchItem.run_id == run_id)
                    )
                    states = list(counts.scalars().all())
                    ready = sum(1 for status in states if status == "ready")
                    failed = sum(1 for status in states if status == "failed")
                    cancelled = sum(1 for status in states if status == "cancelled")
                    run.ready_count = ready
                    run.failed_count = failed
                    if run.cancel_requested or (cancelled and ready + failed + cancelled == run.total_count):
                        run.status = "cancelled"
                    else:
                        run.status = "completed" if failed == 0 else "partial" if ready else "failed"
                    run.current_job_id = None
                    run.current_stage = run.status
                    run.finished_at = datetime.now(timezone.utc)
                    run.worker_token = None
                    run.lease_until = None
                    await session.commit()
                    await self._notify_report(run_id)
                    return
                item_id = item.id
                job_id = item.job_id
                item.status = "processing"
                item.stage = "starting"
                item.progress_message = "Loading verified profile and vacancy"
                item.started_at = datetime.now(timezone.utc)
                run.current_job_id = job_id
                run.current_stage = "starting"
                run.lease_until = datetime.now(timezone.utc) + timedelta(seconds=self.lease_seconds)
                await session.commit()
            await self._process_item(run_id, item_id, job_id)

    async def _process_item(self, run_id: uuid.UUID, item_id: uuid.UUID, job_id: uuid.UUID) -> None:
        try:
            async with self.session_factory() as session:
                run = await session.get(ResumeBatchRun, run_id)
                item = await session.get(ResumeBatchItem, item_id)
                job = await session.get(JobListing, job_id)
                if run is None or item is None or job is None or run.worker_token != self.worker_id:
                    raise RuntimeError("Batch item, job, or worker lease is no longer available.")
                version = await session.get(ResumeVersion, run.resume_version_id)
                revision_result = await session.execute(
                    select(CareerProfileRevision).where(
                        CareerProfileRevision.profile_id == 1,
                        CareerProfileRevision.revision == run.profile_revision,
                    )
                )
                revision = revision_result.scalar_one_or_none()
                if version is None or revision is None:
                    raise RuntimeError("The source resume version or pinned career profile revision is missing.")
                profile = dict(revision.snapshot or {})
                profile_revision_number = int(revision.revision)
                resume_version_id = version.id
                skip_research = bool((run.options or {}).get("skip_research"))
                job_data = {
                    "title": job.title,
                    "company": job.company,
                    "location": job.location,
                    "description": job.description,
                    "required_skills": job.required_skills or [],
                    "work_arrangement": job.work_arrangement,
                    "salary_text": job.salary_text,
                    "experience_required": job.experience_required,
                }
                await session.commit()

            if not await self._set_item_stage(run_id, item_id, "matching", "Re-scoring this vacancy against the pinned profile revision"):
                await self._mark_cancelled(run_id, item_id)
                return

            score = calculate_job_match(profile, job_data, profile_revision=profile_revision_number)
            async with self.session_factory() as session:
                statement = pg_insert(JobMatch).values(
                    job_id=job_id,
                    profile_revision=profile_revision_number,
                    score=score["score"],
                    category=score["category"],
                    matched_skills=score["matched_skills"],
                    missing_skills=score["missing_skills"],
                    reasons=score["reasons"],
                    scoring_evidence=score["scoring_evidence"],
                ).on_conflict_do_update(
                    constraint="uq_job_matches_job_profile_revision",
                    set_={
                        "score": score["score"], "category": score["category"],
                        "matched_skills": score["matched_skills"], "missing_skills": score["missing_skills"],
                        "reasons": score["reasons"], "scoring_evidence": score["scoring_evidence"],
                        "scored_at": datetime.now(timezone.utc),
                    },
                )
                await session.execute(statement)
                item = await session.get(ResumeBatchItem, item_id)
                item.match_score = score["score"]
                item.match_category = score["category"]
                await session.commit()

            if skip_research:
                research = {"skipped": True, "reason": "Company research is disabled for automatic discovery batches."}
            else:
                if not await self._set_item_stage(run_id, item_id, "company_research", "Researching this company and role; checking public CV/resume references"):
                    await self._mark_cancelled(run_id, item_id)
                    return
                async with self.session_factory() as session:
                    research = await research_company_role(session, company=job_data["company"], job_title=job_data["title"])
            async with self.session_factory() as session:
                item = await session.get(ResumeBatchItem, item_id)
                item.research_data = research
                contacts = research.get("suggested_contacts") or []
                item.suggested_recipient = contacts[0].get("email") if contacts else None
                item.email_subject = f"Application for {job_data['title']} — {job_data['company']}"[:300] if job_data["company"] else f"Application for {job_data['title']}"[:300]
                summary = str((profile.get("professional_summary") or "")).strip()
                headline = str(profile.get("professional_headline") or "").strip()
                full_name = str((profile.get("personal") or {}).get("full_name") or "").strip()
                body = ["Hello,", "", f"I am writing to apply for the {job_data['title']} role at {job_data['company']}." if job_data["company"] else f"I am writing to apply for the {job_data['title']} role."]
                if headline:
                    body.extend(["", f"My professional background is described as: {headline}."])
                if summary:
                    body.extend(["", summary])
                body.extend(["", "I have attached my resume for your consideration. Thank you for your time.", "", "Regards,", full_name])
                item.email_body = "\n".join(body)[:12000]
                await session.commit()

            if not await self._set_item_stage(run_id, item_id, "latex_generation", "Selecting evidence-backed content and generating a one-page LaTeX resume plus DOCX copy"):
                await self._mark_cancelled(run_id, item_id)
                return
            job_fingerprint = hashlib.sha256(
                "\x1f".join([
                    str(job_data["title"]), str(job_data["company"]), str(job_data["description"]),
                    "\x1e".join(str(x) for x in job_data["required_skills"]),
                ]).encode("utf-8")
            ).hexdigest()
            started = time.monotonic()
            reused = await self._find_reusable(job_id, profile_revision_number, resume_version_id, job_fingerprint)
            if reused is not None:
                latex_relative, pdf_relative, pdf_sha, page_count, validation, docx_relative, coverage = reused
                logger.info("Resume Manager reused existing resume for job %s", job_id)
            else:
                # Each item gets a unique, private directory; source and PDF are not static assets.
                root = Path(get_settings().resume_storage_dir).expanduser()
                if not root.is_absolute():
                    root = Path.cwd() / root
                root = root.resolve()
                output_dir = root / "generated" / run_id.hex / item_id.hex
                artifact = await asyncio.to_thread(generate_one_page_resume, profile, job_data, output_dir)
                latex_relative = artifact.latex_path.relative_to(root).as_posix()
                pdf_relative = artifact.pdf_path.relative_to(root).as_posix()
                pdf_sha, page_count = artifact.pdf_sha256, artifact.page_count
                validation = dict(artifact.ats_validation)
                validation["generator_version"] = GENERATOR_VERSION
                validation["job_fingerprint"] = job_fingerprint
                docx_relative = artifact.docx_path.relative_to(root).as_posix() if artifact.docx_path else None
                coverage = dict(artifact.keyword_coverage or {})
                logger.info("Resume Manager generated resume for job %s in %.1fs", job_id, time.monotonic() - started)

            async with self.session_factory() as session:
                item = await session.get(ResumeBatchItem, item_id)
                existing = await session.execute(select(TailoredResume).where(TailoredResume.item_id == item_id))
                tailored = existing.scalar_one_or_none()
                if tailored is None:
                    tailored = TailoredResume(
                        item_id=item_id,
                        job_id=job_id,
                        resume_version_id=resume_version_id,
                        profile_revision=profile_revision_number,
                        latex_relative_path=latex_relative,
                        pdf_relative_path=pdf_relative,
                        pdf_sha256=pdf_sha,
                        page_count=page_count,
                        ats_validation=validation,
                        docx_relative_path=docx_relative,
                        keyword_coverage=coverage,
                    )
                    session.add(tailored)
                else:
                    tailored.latex_relative_path = latex_relative
                    tailored.pdf_relative_path = pdf_relative
                    tailored.pdf_sha256 = pdf_sha
                    tailored.page_count = page_count
                    tailored.ats_validation = validation
                    tailored.docx_relative_path = docx_relative
                    tailored.keyword_coverage = coverage
                item.status = "ready"
                item.stage = "ready"
                item.progress_message = "One-page PDF generated and text-layer/page-count checks passed; review the email draft before sending"
                item.completed_at = datetime.now(timezone.utc)
                run = await session.get(ResumeBatchRun, run_id)
                if run:
                    run.ready_count = int(run.ready_count or 0) + 1
                    run.lease_until = datetime.now(timezone.utc) + timedelta(seconds=self.lease_seconds)
                await session.commit()

        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("Resume Manager item %s failed", item_id)
            await self._mark_failed(run_id, item_id, f"{type(exc).__name__}: {str(exc)[:3000]}")

    async def _find_reusable(
        self, job_id: uuid.UUID, profile_revision: int, resume_version_id: uuid.UUID, job_fingerprint: str,
    ) -> tuple | None:
        """An identical earlier artefact (same job text, profile, source and generator) skips a compile."""
        async with self.session_factory() as session:
            rows = await session.execute(
                select(TailoredResume)
                .where(
                    TailoredResume.job_id == job_id,
                    TailoredResume.profile_revision == profile_revision,
                    TailoredResume.resume_version_id == resume_version_id,
                )
                .order_by(TailoredResume.created_at.desc())
                .limit(5)
            )
            for row in rows.scalars().all():
                validation = row.ats_validation or {}
                if validation.get("generator_version") != GENERATOR_VERSION:
                    continue
                if validation.get("job_fingerprint") != job_fingerprint:
                    continue
                try:
                    pdf = resolve_private_path(row.pdf_relative_path)
                    tex = resolve_private_path(row.latex_relative_path)
                    if not pdf.is_file() or not tex.is_file():
                        continue
                    if hashlib.sha256(pdf.read_bytes()).hexdigest() != row.pdf_sha256:
                        continue
                    if row.docx_relative_path and not resolve_private_path(row.docx_relative_path).is_file():
                        continue
                except (OSError, ValueError):
                    continue
                return (
                    row.latex_relative_path, row.pdf_relative_path, row.pdf_sha256, row.page_count,
                    dict(validation), row.docx_relative_path, dict(row.keyword_coverage or {}),
                )
        return None

    async def _mark_failed(self, run_id: uuid.UUID, item_id: uuid.UUID, error: str) -> None:
        async with self.session_factory() as session:
            item = await session.get(ResumeBatchItem, item_id)
            run = await session.get(ResumeBatchRun, run_id)
            if item and item.status not in {"ready", "cancelled"}:
                item.status = "failed"
                item.stage = "failed"
                item.error = error[:3000]
                item.progress_message = "This job could not be processed; see the error details"
                item.completed_at = datetime.now(timezone.utc)
            if run:
                run.failed_count = int(run.failed_count or 0) + 1
                run.lease_until = datetime.now(timezone.utc) + timedelta(seconds=self.lease_seconds)
            await session.commit()

    async def _mark_cancelled(self, run_id: uuid.UUID, item_id: uuid.UUID) -> None:
        async with self.session_factory() as session:
            item = await session.get(ResumeBatchItem, item_id)
            if item and item.status != "ready":
                item.status = "cancelled"
                item.stage = "cancelled"
                item.progress_message = "Cancelled by user"
                item.completed_at = datetime.now(timezone.utc)
            await session.commit()
