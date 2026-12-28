from __future__ import annotations

import asyncio
import hashlib
import os
import re
import shutil
import smtplib
import ssl
import uuid
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import make_msgid
from pathlib import Path
from typing import Any

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.models.career_profile import CareerProfile, CareerProfileRevision
from app.db.models.job_listing import JobListing, JobMatch
from app.db.models.job_research import RecruiterContact
from app.db.models.resume_manager import (
    ResumeApplicationEmail,
    ResumeBatchItem,
    ResumeBatchRun,
    ResumeVersion,
    TailoredResume,
)
from app.schemas.career_profile import CareerProfileData
from app.schemas.resume_manager import ResumeApplicationEmailRequest
from app.services.resume_import_service import ResumeImportError, extract_resume_text
from app.services.resume_profile_parser import merge_into_profile, parse_master_resume


TERMINAL_RUN_STATES = {"completed", "partial", "failed", "cancelled"}
TERMINAL_ITEM_STATES = {"ready", "failed", "cancelled"}
MAX_RESUME_UPLOAD_BYTES = 8 * 1024 * 1024


def storage_root() -> Path:
    configured = Path(get_settings().resume_storage_dir).expanduser()
    root = configured if configured.is_absolute() else Path.cwd() / configured
    root = root.resolve()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        # Restrict only the dedicated resume directory, never an arbitrary parent
        # supplied by RESUME_STORAGE_DIR (which may be a user-managed mount).
        root.chmod(0o700)
    except OSError:
        pass
    return root


def resolve_private_path(relative_path: str) -> Path:
    root = storage_root()
    candidate = (root / relative_path).resolve()
    if not candidate.is_relative_to(root):
        raise ValueError("Stored resume path is outside the private resume directory.")
    return candidate


def verify_source_version(version: ResumeVersion) -> Path:
    path = resolve_private_path(version.stored_relative_path)
    if not path.is_file():
        raise HTTPException(status_code=410, detail="The private source file for this resume version is missing.")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if digest != version.content_sha256:
        raise HTTPException(status_code=409, detail="The stored source file failed its SHA-256 integrity check.")
    return path


def _safe_filename(filename: str) -> tuple[str, str]:
    safe = Path(filename or "").name.strip()
    if not safe or safe in {".", ".."}:
        raise HTTPException(status_code=422, detail="A valid resume filename is required.")
    extension = Path(safe).suffix.lower()
    if extension not in {".pdf", ".txt", ".md"}:
        raise HTTPException(status_code=422, detail="Supported source formats are PDF, TXT and Markdown.")
    # CareerProfileData.master_resume_filename is limited to 180 characters.
    return safe[:180], extension


def _profile_snapshot(record: CareerProfile) -> dict[str, Any]:
    return CareerProfileData.model_validate(record.profile_data or {}).model_dump(mode="json")


async def list_resume_versions(session: AsyncSession) -> list[dict[str, Any]]:
    result = await session.execute(select(ResumeVersion).order_by(ResumeVersion.version_number.desc()).limit(100))
    return [
        {
            "id": str(row.id),
            "version_number": row.version_number,
            "filename": row.original_filename,
            "sha256": row.content_sha256,
            "uploaded_profile_revision": row.uploaded_profile_revision,
            "is_active": row.is_active,
            "created_at": row.created_at.isoformat() if row.created_at else None,
            "activated_at": row.activated_at.isoformat() if row.activated_at else None,
        }
        for row in result.scalars().all()
    ]


async def _activate_existing_version(
    session: AsyncSession,
    version: ResumeVersion,
    *,
    profile_record: CareerProfile | None = None,
) -> ResumeVersion:
    record = profile_record
    if record is None:
        profile = await session.execute(select(CareerProfile).where(CareerProfile.id == 1).with_for_update())
        record = profile.scalar_one_or_none()
    if record is None:
        raise HTTPException(status_code=503, detail="Career profile is not initialized.")

    now = datetime.now(timezone.utc)
    source_revision_result = await session.execute(
        select(CareerProfileRevision).where(
            CareerProfileRevision.profile_id == 1,
            CareerProfileRevision.revision == version.uploaded_profile_revision,
        )
    )
    source_revision = source_revision_result.scalar_one_or_none()
    if source_revision is None:
        raise HTTPException(
            status_code=409,
            detail="The structured profile snapshot associated with this resume version is missing; restore was stopped to avoid mixing profile versions.",
        )
    # Restore the complete point-in-time profile associated with the source file,
    # then create a new immutable revision rather than mutating history.
    profile_data = CareerProfileData.model_validate(source_revision.snapshot).model_dump(mode="json")
    next_revision = int(record.revision or 0) + 1
    snapshot = CareerProfileData.model_validate(profile_data).model_dump(mode="json")
    revision = CareerProfileRevision(
        profile_id=1,
        revision=next_revision,
        snapshot=snapshot,
        change_note=f"Restored master resume file version {version.version_number}",
    )
    rows = await session.execute(
        select(ResumeVersion).where(ResumeVersion.is_active.is_(True)).with_for_update()
    )
    for active in rows.scalars().all():
        active.is_active = False
    version.is_active = True
    version.activated_at = now
    record.profile_data = snapshot
    record.revision = next_revision
    session.add(revision)
    await session.commit()
    await session.refresh(version)
    return version


async def upload_resume_version(session: AsyncSession, filename: str, content: bytes) -> ResumeVersion:
    safe_name, extension = _safe_filename(filename)
    if not content:
        raise HTTPException(status_code=422, detail="The selected resume file is empty.")
    if len(content) > MAX_RESUME_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="Resume uploads are limited to 8 MB.")
    try:
        extracted = extract_resume_text(safe_name, content)
    except ResumeImportError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    digest = hashlib.sha256(content).hexdigest()
    existing = await session.execute(select(ResumeVersion).where(ResumeVersion.content_sha256 == digest))
    duplicate = existing.scalar_one_or_none()
    if duplicate is not None:
        verify_source_version(duplicate)
        # Re-uploading the already-active binary is a no-op; do not roll a
        # user's later manual profile edits back to the old upload snapshot.
        if duplicate.is_active:
            return duplicate
        return await _activate_existing_version(session, duplicate)

    profile_result = await session.execute(select(CareerProfile).where(CareerProfile.id == 1).with_for_update())
    profile = profile_result.scalar_one_or_none()
    if profile is None:
        raise HTTPException(status_code=503, detail="Career profile is not initialized. Run the career-profile migration first.")

    # Recheck the content hash after obtaining the serializing profile lock. This
    # prevents two simultaneous uploads of the same file creating duplicate versions.
    duplicate_result = await session.execute(select(ResumeVersion).where(ResumeVersion.content_sha256 == digest))
    duplicate = duplicate_result.scalar_one_or_none()
    if duplicate is not None:
        verify_source_version(duplicate)
        if duplicate.is_active:
            await session.commit()
            return duplicate
        return await _activate_existing_version(session, duplicate, profile_record=profile)

    version_result = await session.execute(select(func.max(ResumeVersion.version_number)))
    next_version = int(version_result.scalar_one_or_none() or 0) + 1
    relative_path = f"source/{uuid.uuid4().hex}{extension}"
    full_path = resolve_private_path(relative_path)
    full_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    full_path.write_bytes(content)
    try:
        full_path.chmod(0o600)
    except OSError:
        pass

    try:
        now = datetime.now(timezone.utc)
        profile_data = _profile_snapshot(profile)
        profile_data["master_resume_text"] = extracted
        profile_data["master_resume_filename"] = safe_name
        profile_data["master_resume_uploaded_at"] = now.isoformat()
        import_note = ""
        try:
            # Fill only structured sections that are still empty, using the resume's own wording.
            candidate, notes = merge_into_profile(profile_data, parse_master_resume(extracted))
            candidate = CareerProfileData.model_validate(candidate).model_dump(mode="json")
            profile_data = candidate
            import_note = ("; structured sections filled: " + ", ".join(notes))[:300] if notes else ""
        except Exception:  # never block an upload on the convenience import
            import_note = ""
        next_revision = int(profile.revision or 0) + 1
        snapshot = CareerProfileData.model_validate(profile_data).model_dump(mode="json")
        profile_revision = CareerProfileRevision(
            profile_id=1,
            revision=next_revision,
            snapshot=snapshot,
            change_note=f"Imported master resume file version {next_version}: {safe_name[:120]}{import_note}"[:500],
        )
        old_versions = await session.execute(select(ResumeVersion).where(ResumeVersion.is_active.is_(True)).with_for_update())
        for old in old_versions.scalars().all():
            old.is_active = False
        version = ResumeVersion(
            version_number=next_version,
            original_filename=safe_name,
            stored_relative_path=relative_path,
            content_sha256=digest,
            extracted_text=extracted,
            uploaded_profile_revision=next_revision,
            is_active=True,
            activated_at=now,
        )
        profile.profile_data = snapshot
        profile.revision = next_revision
        session.add_all([profile_revision, version])
        await session.commit()
        await session.refresh(version)
        return version
    except Exception:
        await session.rollback()
        full_path.unlink(missing_ok=True)
        raise


async def activate_resume_version(session: AsyncSession, version_id: uuid.UUID) -> ResumeVersion:
    # All version activation paths lock CareerProfile first, then ResumeVersion
    # rows. A single lock order avoids upload/restore deadlocks.
    profile_result = await session.execute(select(CareerProfile).where(CareerProfile.id == 1).with_for_update())
    profile = profile_result.scalar_one_or_none()
    if profile is None:
        raise HTTPException(status_code=503, detail="Career profile is not initialized.")
    result = await session.execute(
        select(ResumeVersion).where(ResumeVersion.id == version_id).with_for_update()
    )
    version = result.scalar_one_or_none()
    if version is None:
        raise HTTPException(status_code=404, detail="Resume version not found.")
    verify_source_version(version)
    return await _activate_existing_version(session, version, profile_record=profile)


class ResumeBatchUnavailable(Exception):
    """A resume batch cannot be created; ``reason`` is a stable machine-readable code."""

    # Reasons: no_latex | no_profile | no_resume_version | no_jobs | busy
    def __init__(self, reason: str, detail: str, *, http_status: int = 409):
        super().__init__(detail)
        self.reason = reason
        self.detail = detail
        self.http_status = http_status


async def enqueue_resume_batch(
    session: AsyncSession,
    *,
    job_ids: list[uuid.UUID] | None = None,
    trigger: str = "manual",
    discovery_run_id: uuid.UUID | None = None,
    options: dict[str, Any] | None = None,
    reject_if_busy: bool = False,
) -> ResumeBatchRun:
    """Queue a durable tailoring batch. Domain errors are ``ResumeBatchUnavailable``.

    ``job_ids=None`` means every active job (manual behaviour). An explicit list keeps
    the caller's order (e.g. score descending). Auto batches may queue behind a busy
    worker; only the manual path passes ``reject_if_busy``.
    """
    settings = get_settings()
    engine = shutil.which(settings.resume_latex_engine)
    if not engine:
        raise ResumeBatchUnavailable(
            "no_latex",
            f"LaTeX engine '{settings.resume_latex_engine}' is not installed. Install LuaLaTeX (texlive-luatex) and retry.",
            http_status=503,
        )
    # Serialize batch creation against profile/version activation and a concurrent click.
    profile_result = await session.execute(
        select(CareerProfile).where(CareerProfile.id == 1).with_for_update()
    )
    profile = profile_result.scalar_one_or_none()
    if profile is None or int(profile.revision or 0) < 1:
        raise ResumeBatchUnavailable("no_profile", "Save and verify your career profile before running Resume Manager.")
    active_result = await session.execute(select(ResumeVersion).where(ResumeVersion.is_active.is_(True)))
    active_version = active_result.scalar_one_or_none()
    if active_version is None:
        raise ResumeBatchUnavailable("no_resume_version", "Upload a master resume to create the first immutable resume version.")
    try:
        verify_source_version(active_version)
    except HTTPException as exc:
        raise ResumeBatchUnavailable("no_resume_version", str(exc.detail), http_status=exc.status_code) from exc
    if reject_if_busy:
        latest = await session.execute(
            select(ResumeBatchRun).where(ResumeBatchRun.status.in_(["queued", "processing"])).order_by(ResumeBatchRun.created_at.desc()).limit(1)
        )
        if latest.scalar_one_or_none() is not None:
            raise ResumeBatchUnavailable("busy", "A Resume Manager batch is already queued or processing.")

    if job_ids is None:
        score = select(JobMatch.score).where(
            JobMatch.job_id == JobListing.id,
            JobMatch.profile_revision == profile.revision,
        ).scalar_subquery()
        jobs_result = await session.execute(
            select(JobListing.id).where(JobListing.is_active.is_(True)).order_by(score.desc().nullslast(), JobListing.discovered_at.desc(), JobListing.id.asc())
        )
        ordered_ids = list(jobs_result.scalars().all())
    else:
        ordered_ids = list(dict.fromkeys(job_ids))
    if not ordered_ids:
        raise ResumeBatchUnavailable("no_jobs", "There are no active job openings to process.")

    run = ResumeBatchRun(
        resume_version_id=active_version.id,
        profile_revision=profile.revision,
        status="queued",
        total_count=len(ordered_ids),
        trigger=trigger,
        discovery_run_id=discovery_run_id,
        options=dict(options or {}),
    )
    session.add(run)
    await session.flush()
    # Items are processed oldest-first; space created_at so the caller's order is kept.
    base = datetime.now(timezone.utc)
    session.add_all(
        ResumeBatchItem(
            run_id=run.id, job_id=job_id, status="queued", stage="queued",
            progress_message="Waiting in queue", created_at=base + timedelta(milliseconds=index),
        )
        for index, job_id in enumerate(ordered_ids)
    )
    await session.commit()
    await session.refresh(run)
    return run


async def create_resume_batch(session: AsyncSession) -> ResumeBatchRun:
    """Manual endpoint wrapper: all active jobs, 409 while another batch is busy."""
    try:
        return await enqueue_resume_batch(session, trigger="manual", reject_if_busy=True)
    except ResumeBatchUnavailable as exc:
        raise HTTPException(status_code=exc.http_status, detail=exc.detail) from exc


async def _run_payload(session: AsyncSession, run: ResumeBatchRun | None) -> dict[str, Any] | None:
    if run is None:
        return None
    rows = await session.execute(
        select(ResumeBatchItem, JobListing, TailoredResume, ResumeApplicationEmail)
        .join(JobListing, JobListing.id == ResumeBatchItem.job_id)
        .outerjoin(TailoredResume, TailoredResume.item_id == ResumeBatchItem.id)
        .outerjoin(ResumeApplicationEmail, ResumeApplicationEmail.item_id == ResumeBatchItem.id)
        .where(ResumeBatchItem.run_id == run.id)
        .order_by(ResumeBatchItem.created_at.asc(), ResumeBatchItem.id.asc())
    )
    items = []
    for item, job, resume, email_record in rows.all():
        items.append({
            "id": str(item.id),
            "job_id": str(job.id),
            "title": job.title,
            "company": job.company,
            "job_url": job.canonical_url,
            "application_url": job.application_url,
            "status": item.status,
            "stage": item.stage,
            "progress_message": item.progress_message,
            "match_score": item.match_score,
            "match_category": item.match_category,
            "research": item.research_data or {},
            "suggested_recipient": item.suggested_recipient,
            "email_subject": item.email_subject,
            "email_body": item.email_body,
            "error": item.error,
            "tailored_resume_id": str(resume.id) if resume else None,
            "page_count": resume.page_count if resume else None,
            "has_docx": bool(resume and resume.docx_relative_path),
            "keyword_coverage": (resume.keyword_coverage or {}) if resume else None,
            "ats_validation": resume.ats_validation if resume else None,
            "email_status": email_record.status if email_record else None,
            "email_error": email_record.error if email_record else None,
        })
    return {
        "id": str(run.id),
        "resume_version_id": str(run.resume_version_id),
        "profile_revision": run.profile_revision,
        "trigger": run.trigger,
        "discovery_run_id": str(run.discovery_run_id) if run.discovery_run_id else None,
        "status": run.status,
        "total_count": run.total_count,
        "ready_count": run.ready_count,
        "failed_count": run.failed_count,
        "current_job_id": str(run.current_job_id) if run.current_job_id else None,
        "current_stage": run.current_stage,
        "cancel_requested": run.cancel_requested,
        "created_at": run.created_at.isoformat() if run.created_at else None,
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
        "items": items,
    }


async def get_resume_batch(session: AsyncSession, run_id: uuid.UUID) -> dict[str, Any] | None:
    run = await session.get(ResumeBatchRun, run_id)
    return await _run_payload(session, run)


async def get_latest_resume_batch(session: AsyncSession) -> dict[str, Any] | None:
    result = await session.execute(select(ResumeBatchRun).order_by(ResumeBatchRun.created_at.desc()).limit(1))
    return await _run_payload(session, result.scalar_one_or_none())


async def request_resume_batch_cancel(session: AsyncSession, run_id: uuid.UUID) -> dict[str, Any]:
    result = await session.execute(select(ResumeBatchRun).where(ResumeBatchRun.id == run_id).with_for_update())
    run = result.scalar_one_or_none()
    if run is None:
        raise HTTPException(status_code=404, detail="Resume batch not found.")
    if run.status not in TERMINAL_RUN_STATES:
        run.cancel_requested = True
        await session.commit()
    payload = await get_resume_batch(session, run_id)
    return payload or {}


def _smtp_send(settings, recipient: str, subject: str, body: str, attachment: bytes, filename: str, message_id: str) -> None:
    username = (settings.gmail_smtp_username or "").strip()
    secret = settings.gmail_smtp_app_password
    if not username or secret is None or not secret.get_secret_value():
        raise RuntimeError("Gmail SMTP sender address or app password is not configured.")
    message = EmailMessage()
    message["From"] = f"{settings.gmail_smtp_from_name} <{username}>"
    message["To"] = recipient
    message["Subject"] = subject
    message["Message-ID"] = message_id
    message.set_content(body)
    message.add_attachment(attachment, maintype="application", subtype="pdf", filename=filename)
    context = ssl.create_default_context()
    password = secret.get_secret_value()
    if settings.gmail_smtp_port == 465:
        with smtplib.SMTP_SSL(settings.gmail_smtp_host, 465, context=context, timeout=30) as smtp:
            smtp.login(username, password)
            refused = smtp.send_message(message)
    else:
        with smtplib.SMTP(settings.gmail_smtp_host, settings.gmail_smtp_port, timeout=30) as smtp:
            smtp.ehlo()
            smtp.starttls(context=context)
            smtp.ehlo()
            smtp.login(username, password)
            refused = smtp.send_message(message)
    if refused:
        raise smtplib.SMTPRecipientsRefused(refused)


async def send_resume_application_email(
    session: AsyncSession,
    item_id: uuid.UUID,
    payload: ResumeApplicationEmailRequest,
) -> dict[str, Any]:
    settings = get_settings()
    if not settings.gmail_smtp_username or settings.gmail_smtp_app_password is None or not settings.gmail_smtp_app_password.get_secret_value():
        raise HTTPException(status_code=503, detail="Gmail SMTP is not configured. Set GMAIL_SMTP_USERNAME and GMAIL_SMTP_APP_PASSWORD in .env.")
    rows = await session.execute(
        select(ResumeBatchItem, TailoredResume)
        .join(TailoredResume, TailoredResume.item_id == ResumeBatchItem.id)
        .where(ResumeBatchItem.id == item_id)
        .with_for_update(of=ResumeBatchItem)
    )
    pair = rows.one_or_none()
    if pair is None:
        raise HTTPException(status_code=404, detail="A generated tailored resume for this job was not found.")
    item, tailored = pair
    if item.status != "ready":
        raise HTTPException(status_code=409, detail="This job's tailored resume is not ready to send.")
    pdf_path = resolve_private_path(tailored.pdf_relative_path)
    if not pdf_path.is_file():
        raise HTTPException(status_code=410, detail="The generated PDF is no longer available.")
    attachment = pdf_path.read_bytes()
    actual_hash = hashlib.sha256(attachment).hexdigest()
    if actual_hash != tailored.pdf_sha256:
        raise HTTPException(status_code=409, detail="The generated PDF failed its integrity check; regenerate the resume before sending.")

    existing_result = await session.execute(
        select(ResumeApplicationEmail).where(ResumeApplicationEmail.item_id == item_id).with_for_update()
    )
    email_record = existing_result.scalar_one_or_none()
    if email_record and email_record.status in {"sent", "sending", "unknown"}:
        raise HTTPException(status_code=409, detail=f"Email status is '{email_record.status}'. Duplicate sends are blocked; an unknown SMTP outcome must be checked in Gmail before any retry.")

    message_id = make_msgid(domain=settings.gmail_smtp_username.partition("@")[2] or "localhost")
    safe_company = re.sub(r"[^A-Za-z0-9_-]+", "_", (item.email_subject or "Application"))[:60].strip("_") or "Application"
    if email_record is None:
        email_record = ResumeApplicationEmail(
            item_id=item_id, provider="gmail_smtp", status="sending", recipient=payload.recipient,
            subject=payload.subject, body=payload.body, message_id=message_id,
            attachment_sha256=actual_hash, attempt_count=1,
        )
        session.add(email_record)
    else:
        email_record.status = "sending"
        email_record.recipient = payload.recipient
        email_record.subject = payload.subject
        email_record.body = payload.body
        email_record.message_id = message_id
        email_record.attachment_sha256 = actual_hash
        email_record.attempt_count += 1
        email_record.error = None
    await session.commit()

    try:
        await asyncio.to_thread(
            _smtp_send, settings, payload.recipient, payload.subject, payload.body,
            attachment, f"{safe_company}_Resume.pdf", message_id,
        )
    except Exception as exc:
        # SMTP may accept DATA before a socket error reaches the client. Never auto-retry.
        email_record.status = "unknown"
        email_record.error = f"{type(exc).__name__}: {str(exc)[:1500]}"
        await session.commit()
        raise HTTPException(status_code=502, detail="SMTP outcome is unknown. Check the Gmail Sent folder before retrying; Home AI has blocked an automatic duplicate.") from exc

    email_record.status = "sent"
    email_record.sent_at = datetime.now(timezone.utc)
    email_record.error = None
    await session.commit()
    return {"status": "sent", "message_id": message_id, "recipient": payload.recipient}
