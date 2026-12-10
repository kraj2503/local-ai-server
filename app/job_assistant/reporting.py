from __future__ import annotations

import asyncio
import logging
import smtplib
import ssl
import uuid
from collections import defaultdict
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import make_msgid
from io import BytesIO

from openpyxl import Workbook
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.models.job_discovery_report import JobDiscoveryReportDelivery
from app.db.models.job_listing import JobDiscoveryRun, JobDiscoveryRunJob, JobListing, JobMatch
from app.db.models.job_research import RecruiterContact
from app.job_assistant.ats import identify_ats

logger = logging.getLogger(__name__)


HEADERS = [
    "Job ID", "Role", "Company", "Location", "Match Score", "Match Category",
    "Requisition ID", "ATS", "Job URL", "Application URL", "Source",
    "Active", "Verification Status", "First Discovered", "Last Seen",
    "Recruiter Name(s)", "Recruiter Title(s)", "Recruiter Email(s)",
    "Recruiter LinkedIn(s)", "Contact Source URL(s)", "Contact Evidence",
    "Contact Confidence", "Contact Last Verified",
]


def _email_key(value: str | None) -> str | None:
    value = (value or "").strip().casefold()
    return value if value and "@" in value and not any(c.isspace() for c in value) else None


def _company_key(value: str | None) -> str:
    return " ".join((value or "").casefold().split())


async def _build_workbook(session: AsyncSession, run: JobDiscoveryRun) -> bytes:
    """Build one workbook with current-run new jobs and the complete job history."""
    book = Workbook()
    new_sheet = book.active
    new_sheet.title = "Newly Discovered"
    all_sheet = book.create_sheet("All Jobs Discovered")
    new_sheet.append(HEADERS)
    all_sheet.append(HEADERS)

    all_result = await session.execute(
        select(JobListing).order_by(JobListing.discovered_at.desc(), JobListing.company, JobListing.title)
    )
    all_jobs = all_result.scalars().all()

    matches_result = await session.execute(
        select(JobMatch).order_by(JobMatch.profile_revision.desc())
    )
    matches_by_job = {}
    for match_row in matches_result.scalars().all():
        matches_by_job.setdefault(match_row.job_id, match_row)

    new_result = await session.execute(
        select(JobListing)
        .join(JobDiscoveryRunJob, JobDiscoveryRunJob.job_id == JobListing.id)
        .where(
            JobDiscoveryRunJob.run_id == run.id,
            JobDiscoveryRunJob.discovery_status == "new",
        )
        .order_by(JobListing.discovered_at.desc(), JobListing.company, JobListing.title)
    )
    new_jobs = new_result.scalars().all()

    company_keys = sorted({_company_key(job.company) for job in all_jobs if _company_key(job.company)})
    contacts_by_company: dict[str, list[RecruiterContact]] = defaultdict(list)
    if company_keys:
        contacts_result = await session.execute(
            select(RecruiterContact).order_by(
                RecruiterContact.confidence.desc(),
                RecruiterContact.last_verified_at.desc(),
            )
        )
        seen_contacts: set[tuple[str, str]] = set()
        for contact in contacts_result.scalars().all():
            company_key = _company_key(contact.company_name)
            email_key = _email_key(contact.email)
            # Prefer one record per company/email; contacts without an email are
            # deduplicated by profile/source URL instead.
            identity = (company_key, email_key or (contact.profile_url or contact.source_url).casefold())
            if identity in seen_contacts:
                continue
            seen_contacts.add(identity)
            contacts_by_company[company_key].append(contact)

    async def append_job(sheet, job: JobListing) -> None:
        match = matches_by_job.get(job.id)
        contacts = contacts_by_company.get(_company_key(job.company), [])

        def joined(attribute: str) -> str:
            values = []
            seen = set()
            for contact in contacts:
                value = getattr(contact, attribute, None)
                value = (value or "").strip()
                if not value:
                    continue
                key = value.casefold()
                if key not in seen:
                    seen.add(key)
                    values.append(value)
            return " | ".join(values)

        emails = []
        seen_emails = set()
        for contact in contacts:
            email = _email_key(contact.email)
            if email and email not in seen_emails:
                seen_emails.add(email)
                emails.append(email)
        confidence = max((contact.confidence for contact in contacts), default="")
        verified = max(
            (contact.last_verified_at for contact in contacts if contact.last_verified_at),
            default=None,
        )
        sheet.append([
            str(job.id), job.title, job.company or "", job.location or "",
            match.score if match else "", match.category if match else "",
            job.requisition_id or "", identify_ats(job.application_url) or "career_site",
            job.canonical_url, job.application_url, job.source_name or job.source_domain,
            "Yes" if job.is_active else "No", job.verification_status or "",
            job.first_seen_at.isoformat() if job.first_seen_at else "",
            job.last_seen_at.isoformat() if job.last_seen_at else "",
            joined("full_name"), joined("job_title"), " | ".join(emails),
            joined("profile_url"), joined("source_url"), joined("evidence_text"),
            confidence, verified.isoformat() if verified else "",
        ])

    for job in new_jobs:
        await append_job(new_sheet, job)
    for job in all_jobs:
        await append_job(all_sheet, job)

    for sheet in book.worksheets:
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions
        for column in sheet.columns:
            width = min(
                max(max((len(str(cell.value or "")) for cell in column), default=10) + 2, 12),
                55,
            )
            sheet.column_dimensions[column[0].column_letter].width = width
    output = BytesIO()
    book.save(output)
    return output.getvalue()


def _smtp_send(settings, recipient: str, subject: str, body: str, attachment: bytes, message_id: str) -> None:
    username = (settings.gmail_smtp_username or "").strip()
    password = settings.gmail_smtp_app_password.get_secret_value()
    message = EmailMessage()
    message["From"] = f"{settings.gmail_smtp_from_name} <{username}>"
    message["To"] = recipient
    message["Subject"] = subject
    message["Message-ID"] = message_id
    message.set_content(body)
    message.add_attachment(
        attachment, maintype="application",
        subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        filename="HomeAI_Job_Discovery.xlsx",
    )
    context = ssl.create_default_context()
    if settings.gmail_smtp_port == 465:
        with smtplib.SMTP_SSL(settings.gmail_smtp_host, 465, context=context, timeout=30) as smtp:
            smtp.login(username, password)
            smtp.send_message(message)
    else:
        with smtplib.SMTP(settings.gmail_smtp_host, settings.gmail_smtp_port, timeout=30) as smtp:
            smtp.ehlo()
            smtp.starttls(context=context)
            smtp.ehlo()
            smtp.login(username, password)
            smtp.send_message(message)


async def deliver_discovery_report(session: AsyncSession, run: JobDiscoveryRun) -> str:
    """Attempt once per run; uncertain SMTP outcomes are not retried automatically."""
    settings = get_settings()
    recipient = (settings.job_report_email_to or "").strip()
    username = (settings.gmail_smtp_username or "").strip()
    password = settings.gmail_smtp_app_password
    if not settings.job_report_email_enabled:
        return "disabled"
    if not recipient or not username or password is None or not password.get_secret_value():
        logger.warning("Job report email enabled but recipient or Gmail SMTP credentials are missing.")
        return "not_configured"
    message_id = make_msgid(domain=username.partition("@")[2] or "localhost")
    claim = pg_insert(JobDiscoveryReportDelivery).values(
        id=uuid.uuid4(), run_id=run.id, status="sending", recipient=recipient, message_id=message_id,
    ).on_conflict_do_nothing(index_elements=[JobDiscoveryReportDelivery.run_id]).returning(
        JobDiscoveryReportDelivery.id
    )
    claimed = (await session.execute(claim)).scalar_one_or_none()
    await session.commit()
    if claimed is None:
        previous = await session.execute(
            select(JobDiscoveryReportDelivery.status).where(JobDiscoveryReportDelivery.run_id == run.id)
        )
        return previous.scalar_one_or_none() or "already_claimed"
    try:
        attachment = await _build_workbook(session, run)
        body_lines = [
            f"Discovery run: {run.id}",
            f"Status: {run.status}",
            f"New jobs: {run.inserted_count}",
            f"Updated jobs: {run.updated_count}",
            f"Duplicates: {run.duplicate_count}",
            f"Rejected candidates: {run.rejected_count}",
            "",
            "The attached workbook has exactly two worksheets:",
            "- Newly Discovered: jobs first found in this run.",
            "- All Jobs Discovered: the complete saved job history, including inactive/expired listings.",
            "Recruiter contact details are included as columns on each worksheet.",
        ]
        if run.status == "partial":
            body_lines.extend([
                "",
                "Why this run is partial: one or more discovery steps reported errors while some jobs were saved.",
            ])
        if run.errors:
            body_lines.extend(["", "Discovery warnings/errors:"])
            body_lines.extend(f"- {str(error)[:1000]}" for error in run.errors[:30])
        body = "\n".join(body_lines) + "\n"
        await asyncio.to_thread(
            _smtp_send, settings, recipient,
            f"Home AI job discovery: {run.inserted_count} new jobs ({run.status})",
            body, attachment, message_id,
        )
        row = (await session.execute(
            select(JobDiscoveryReportDelivery).where(JobDiscoveryReportDelivery.run_id == run.id)
        )).scalar_one()
        row.status = "sent"
        row.sent_at = datetime.now(timezone.utc)
        await session.commit()
        return "sent"
    except Exception as exc:
        await session.rollback()
        row = (await session.execute(
            select(JobDiscoveryReportDelivery).where(JobDiscoveryReportDelivery.run_id == run.id)
        )).scalar_one_or_none()
        if row:
            # SMTP can accept a message before a connection failure is observed.
            # Keep the outcome unknown instead of risking a duplicate on retry.
            row.status = "unknown"
            row.error = f"{type(exc).__name__}: {str(exc)[:1500]}"
            await session.commit()
        logger.exception("Discovery report outcome is uncertain for run %s", run.id)
        return "unknown"
