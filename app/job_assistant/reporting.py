from __future__ import annotations

import asyncio
import logging
import smtplib
import ssl
import uuid
from collections import Counter, defaultdict
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import make_msgid
from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.models.job_discovery_report import JobDiscoveryReportDelivery
from app.db.models.job_listing import JobDiscoveryRun, JobDiscoveryRunJob, JobListing, JobMatch
from app.db.models.job_research import RecruiterContact
from app.job_assistant.ats import identify_ats
from app.job_assistant.resume_bundle import (
    BundleResult, build_resume_bundle, profile_full_name, resumes_zip_filename, zip_timestamp_label,
)

logger = logging.getLogger(__name__)


HEADERS = [
    "Job ID", "Role", "Company", "Location", "Match Score", "Match Category",
    "Matched Skills", "Missing Skills", "Tailored Resume", "ATS Keyword Coverage %",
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


_GREEN = PatternFill("solid", start_color="C6EFCE", end_color="C6EFCE")
_AMBER = PatternFill("solid", start_color="FFEB9C", end_color="FFEB9C")
_HYPERLINK_COLUMNS = ("Job URL", "Application URL")


def _score_sort_key(job: JobListing, matches: dict) -> tuple:
    match = matches.get(job.id)
    score = match.score if match is not None else None
    discovered = job.discovered_at.timestamp() if job.discovered_at else 0.0
    # Highest score first, unscored last, newest first within equal scores.
    return (score is None, -(score or 0), -discovered, job.company or "", job.title)


async def _build_workbook(
    session: AsyncSession,
    run: JobDiscoveryRun,
    *,
    resume_status: dict[uuid.UUID, str] | None = None,
    coverage_by_job: dict[uuid.UUID, float] | None = None,
) -> tuple[bytes, list[dict]]:
    """Build the workbook; also return the top new matches for the email body."""
    resume_status = resume_status or {}
    coverage_by_job = coverage_by_job or {}
    top_rows: list[dict] = []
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
    new_jobs = sorted(new_result.scalars().all(), key=lambda job: _score_sort_key(job, matches_by_job))
    all_jobs = sorted(all_jobs, key=lambda job: _score_sort_key(job, matches_by_job))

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
        coverage = coverage_by_job.get(job.id)
        sheet.append([
            str(job.id), job.title, job.company or "", job.location or "",
            match.score if match else "", match.category if match else "",
            ", ".join(match.matched_skills or []) if match else "",
            ", ".join(match.missing_skills or []) if match else "",
            resume_status.get(job.id, ""),
            "" if coverage is None else coverage,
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
        match = matches_by_job.get(job.id)
        if len(top_rows) < 10 and match is not None and match.category != "poor_match":
            top_rows.append({
                "score": match.score, "role": job.title, "company": job.company or "",
                "url": job.application_url or job.canonical_url,
            })
    for job in all_jobs:
        await append_job(all_sheet, job)

    for sheet in book.worksheets:
        headers = [cell.value for cell in sheet[1]]
        score_col = headers.index("Match Score") + 1
        link_cols = [headers.index(name) + 1 for name in _HYPERLINK_COLUMNS]
        for cell in sheet[1]:
            cell.font = Font(bold=True)
        for row in sheet.iter_rows(min_row=2):
            score_cell = row[score_col - 1]
            if isinstance(score_cell.value, int):
                if score_cell.value >= 75:
                    score_cell.fill = _GREEN
                elif score_cell.value >= 50:
                    score_cell.fill = _AMBER
            for column in link_cols:
                cell = row[column - 1]
                if isinstance(cell.value, str) and cell.value.startswith(("http://", "https://")):
                    cell.hyperlink = cell.value
                    cell.font = Font(color="0563C1", underline="single")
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
    return output.getvalue(), top_rows


Attachment = tuple[bytes, str, str, str]  # (data, maintype, subtype, filename)
XLSX_SUBTYPE = "vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _smtp_send(
    settings, recipient: str, subject: str, body: str, attachments: list[Attachment],
    message_id: str, html_body: str | None = None,
) -> None:
    username = (settings.gmail_smtp_username or "").strip()
    password = settings.gmail_smtp_app_password.get_secret_value()
    message = EmailMessage()
    message["From"] = f"{settings.gmail_smtp_from_name} <{username}>"
    message["To"] = recipient
    message["Subject"] = subject
    message["Message-ID"] = message_id
    message.set_content(body)
    if html_body:
        message.add_alternative(html_body, subtype="html")
    for data, maintype, subtype, filename in attachments:
        message.add_attachment(data, maintype=maintype, subtype=subtype, filename=filename)
    context = ssl.create_default_context()
    if settings.gmail_smtp_port == 465:
        with smtplib.SMTP_SSL(settings.gmail_smtp_host, 465, context=context, timeout=60) as smtp:
            smtp.login(username, password)
            smtp.send_message(message)
    else:
        with smtplib.SMTP(settings.gmail_smtp_host, settings.gmail_smtp_port, timeout=60) as smtp:
            smtp.ehlo()
            smtp.starttls(context=context)
            smtp.ehlo()
            smtp.login(username, password)
            smtp.send_message(message)


def report_config_status(settings) -> tuple[str | None, str | None]:
    """Return (recipient, None) when email can be sent, else (None, status)."""
    recipient = (settings.job_report_email_to or "").strip()
    username = (settings.gmail_smtp_username or "").strip()
    password = settings.gmail_smtp_app_password
    if not settings.job_report_email_enabled:
        return None, "disabled"
    if not recipient or not username or password is None or not password.get_secret_value():
        logger.warning("Job report email enabled but recipient or Gmail SMTP credentials are missing.")
        return None, "not_configured"
    return recipient, None


def _escape_html(value: str) -> str:
    return (value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;"))


def compose_report_bodies(
    run: JobDiscoveryRun,
    top_rows: list[dict],
    resume_lines: list[str],
) -> tuple[str, str]:
    lines = [
        f"Discovery run: {run.id}",
        f"Status: {run.status}",
        f"New jobs: {run.inserted_count}",
        f"Updated jobs: {run.updated_count}",
        f"Duplicates: {run.duplicate_count}",
        f"Rejected candidates: {run.rejected_count}",
        "",
        "The attached workbook has exactly two worksheets:",
        "- Newly Discovered: jobs first found in this run, best match first.",
        "- All Jobs Discovered: the complete saved job history, including inactive/expired listings.",
        "Recruiter contact details are included as columns on each worksheet.",
    ]
    if resume_lines:
        lines.extend(["", "Tailored resumes:"])
        lines.extend(f"- {line}" for line in resume_lines)
    if run.status == "partial":
        lines.extend([
            "",
            "Why this run is partial: one or more discovery steps reported errors while some jobs were saved.",
        ])
    if run.errors:
        lines.extend(["", "Discovery warnings/errors:"])
        lines.extend(f"- {str(error)[:1000]}" for error in run.errors[:30])
    plain = "\n".join(lines) + "\n"

    html = ["<html><body style=\"font-family:Arial,sans-serif;font-size:14px\">",
            f"<p><b>Home AI job discovery</b> &mdash; {run.inserted_count} new, {run.updated_count} updated, "
            f"{run.duplicate_count} duplicates ({_escape_html(str(run.status))}).</p>"]
    if top_rows:
        html.append("<table cellpadding=\"6\" cellspacing=\"0\" border=\"1\" style=\"border-collapse:collapse\">"
                    "<tr><th>Score</th><th>Role</th><th>Company</th><th>Link</th></tr>")
        for row in top_rows:
            url = str(row["url"])
            link = f'<a href="{_escape_html(url)}">open</a>' if url.startswith(("http://", "https://")) else ""
            html.append(
                f"<tr><td>{row['score']}</td><td>{_escape_html(row['role'])}</td>"
                f"<td>{_escape_html(row['company'])}</td><td>{link}</td></tr>"
            )
        html.append("</table>")
    else:
        html.append("<p>No new suitable matches in this run.</p>")
    if resume_lines:
        html.append("<p><b>Tailored resumes</b></p><ul>" + "".join(f"<li>{_escape_html(x)}</li>" for x in resume_lines) + "</ul>")
    html.append("<p>The workbook has the full list; the ZIP has one folder per tailored resume. "
                "Resumes use only facts from your verified profile and pass automated ATS-readability checks "
                "(no guarantee for any specific employer system).</p></body></html>")
    return plain, "".join(html)


async def send_claimed_report(session: AsyncSession, run: JobDiscoveryRun, *, note: str | None = None) -> str:
    """Send the report for a delivery row already moved to 'sending' by the caller.

    Build-stage problems (ZIP/workbook) end as 'failed' because nothing was sent; only an
    SMTP-stage exception is 'unknown' (the server may have accepted the message).
    """
    settings = get_settings()
    recipient, status = report_config_status(settings)
    row = (await session.execute(
        select(JobDiscoveryReportDelivery).where(JobDiscoveryReportDelivery.run_id == run.id)
    )).scalar_one()
    if recipient is None:
        row.status = "failed"
        row.error = f"Email {status}."
        await session.commit()
        return "failed"
    resume_lines: list[str] = [note] if note else []
    attachments: list[Attachment] = []
    bundle: BundleResult | None = None
    try:
        if row.resume_batch_id is not None:
            try:
                bundle = await build_resume_bundle(
                    session, row.resume_batch_id, max_bytes=int(settings.job_report_attachment_max_mb * 1024 * 1024 / 1.37),
                )
            except Exception as exc:  # the workbook alone is still worth sending
                await session.rollback()
                logger.exception("Could not build resume ZIP for run %s", run.id)
                resume_lines.append(f"The resume ZIP could not be built ({type(exc).__name__}); only the workbook is attached.")
        resume_status: dict[uuid.UUID, str] = {}
        coverage_by_job: dict[uuid.UUID, float] = {}
        if bundle is not None:
            folders = bundle.folder_by_job
            for job_id, folder in folders.items():
                resume_status[job_id] = folder
            for job_id, reason in bundle.skipped.items():
                resume_status[job_id] = f"not generated: {reason}"
            for entry in bundle.included:
                pct = (entry.keyword_coverage or {}).get("pct")
                if pct is not None:
                    coverage_by_job[entry.job_id] = pct
            if bundle.zip_bytes:
                resume_lines.append(f"{len(bundle.included)} tailored resume(s) attached in the ZIP (best match first; see 00_INDEX.csv).")
                attachments.append((bundle.zip_bytes, "application", "zip", resumes_zip_filename(await profile_full_name(session, None), zip_timestamp_label())))
            elif bundle.skipped or bundle.dropped_for_size:
                resume_lines.append("No tailored resume could be attached.")
            reasons = Counter(
                reason for job_id, reason in bundle.skipped.items()
                if job_id not in folders and not reason.startswith("dropped")
            )
            for reason, count in reasons.items():
                resume_lines.append(f"{count} job(s) without a resume: {reason}.")
            if bundle.dropped_for_size:
                resume_lines.append(
                    f"{len(bundle.dropped_for_size)} lower-scored resume(s) left out to stay under the "
                    f"{settings.job_report_attachment_max_mb} MB attachment limit: "
                    + "; ".join(f"{e.role} at {e.company}" for e in bundle.dropped_for_size[:10])
                )
        workbook, top_rows = await _build_workbook(
            session, run, resume_status=resume_status, coverage_by_job=coverage_by_job,
        )
        attachments.insert(0, (workbook, "application", XLSX_SUBTYPE, "HomeAI_Job_Discovery.xlsx"))
        plain, html = compose_report_bodies(run, top_rows, resume_lines)
        attached = len(bundle.included) if bundle is not None and bundle.zip_bytes else 0
        subject = f"Home AI job discovery: {run.inserted_count} new, {attached} tailored resumes ({run.status})"
    except Exception as exc:
        await session.rollback()
        row = (await session.execute(
            select(JobDiscoveryReportDelivery).where(JobDiscoveryReportDelivery.run_id == run.id)
        )).scalar_one()
        row.status = "failed"
        row.error = f"Report build failed before sending: {type(exc).__name__}: {str(exc)[:1500]}"
        await session.commit()
        logger.exception("Discovery report could not be built for run %s", run.id)
        return "failed"

    try:
        await asyncio.to_thread(
            _smtp_send, settings, recipient, subject, plain, attachments, row.message_id, html,
        )
        row = (await session.execute(
            select(JobDiscoveryReportDelivery).where(JobDiscoveryReportDelivery.run_id == run.id)
        )).scalar_one()
        row.status = "sent"
        row.sent_at = datetime.now(timezone.utc)
        row.attached_resume_count = attached
        row.zip_sha256 = bundle.zip_sha256 if attached and bundle else None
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


async def claim_delivery(session: AsyncSession, run: JobDiscoveryRun, status: str) -> tuple[bool, str]:
    """Insert the one-per-run delivery row. Returns (claimed, existing_status)."""
    settings = get_settings()
    recipient, problem = report_config_status(settings)
    if recipient is None:
        return False, problem or "not_configured"
    username = (settings.gmail_smtp_username or "").strip()
    message_id = make_msgid(domain=username.partition("@")[2] or "localhost")
    claim = pg_insert(JobDiscoveryReportDelivery).values(
        id=uuid.uuid4(), run_id=run.id, status=status, recipient=recipient, message_id=message_id,
    ).on_conflict_do_nothing(index_elements=[JobDiscoveryReportDelivery.run_id]).returning(
        JobDiscoveryReportDelivery.id
    )
    claimed = (await session.execute(claim)).scalar_one_or_none()
    await session.commit()
    if claimed is not None:
        return True, status
    previous = await session.execute(
        select(JobDiscoveryReportDelivery.status).where(JobDiscoveryReportDelivery.run_id == run.id)
    )
    return False, previous.scalar_one_or_none() or "already_claimed"


async def deliver_discovery_report(session: AsyncSession, run: JobDiscoveryRun, *, note: str | None = None) -> str:
    """Claim and send a workbook-only report once for this run (no resume tailoring)."""
    claimed, status = await claim_delivery(session, run, "sending")
    if not claimed:
        return status
    return await send_claimed_report(session, run, note=note)
