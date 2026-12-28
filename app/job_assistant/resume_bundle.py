from __future__ import annotations

import asyncio
import csv
import hashlib
import io
import re
import unicodedata
import uuid
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.career_profile import CareerProfileRevision
from app.db.models.job_listing import JobListing
from app.db.models.resume_manager import ResumeBatchItem, ResumeBatchRun, TailoredResume
from app.job_assistant.ats import identify_ats
from app.services.resume_manager_service import resolve_private_path

# Fixed timestamp keeps the archive byte-for-byte reproducible for the same inputs.
_ZIP_TIMESTAMP = (2026, 1, 1, 0, 0, 0)
_MAX_SEGMENT = 80

INDEX_COLUMNS = [
    "rank", "score", "category", "company", "role", "location", "job_url", "apply_url",
    "ats", "folder", "keyword_coverage_pct", "skills_not_in_profile",
]


@dataclass
class BundleEntry:
    job_id: uuid.UUID
    score: int
    category: str
    company: str
    role: str
    location: str
    job_url: str
    apply_url: str
    pdf_bytes: bytes
    docx_bytes: bytes | None = None
    keyword_coverage: dict[str, Any] = field(default_factory=dict)
    folder: str = ""


@dataclass
class BundleResult:
    zip_bytes: bytes | None
    included: list[BundleEntry]
    # (job_id, human reason) for every job that is in the batch but not in the ZIP.
    skipped: dict[uuid.UUID, str]
    dropped_for_size: list[BundleEntry]
    zip_sha256: str | None = None

    @property
    def folder_by_job(self) -> dict[uuid.UUID, str]:
        return {entry.job_id: entry.folder for entry in self.included}


def safe_segment(value: str | None, limit: int = _MAX_SEGMENT) -> str:
    """ASCII-only file-name segment: no separators, no dots-only names, bounded length."""
    text = unicodedata.normalize("NFKD", str(value or "")).encode("ascii", "ignore").decode("ascii")
    text = re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_")
    return text[:limit].strip("_")


def candidate_file_stem(full_name: str | None) -> str:
    parts = [safe_segment(part, 30) for part in str(full_name or "").split()]
    parts = [part for part in parts if part]
    if not parts:
        return "Resume"
    name = "_".join([parts[0], parts[-1]] if len(parts) > 1 else parts)
    return f"{name}_Resume"[:_MAX_SEGMENT]


def _csv_cell(value: Any) -> str:
    text = "" if value is None else str(value)
    # Neutralise spreadsheet formula injection from scraped job text.
    if text and text[0] in "=+-@\t\r":
        return "'" + text
    return text


def _folder_names(entries: list[BundleEntry]) -> None:
    used: set[str] = set()
    for rank, entry in enumerate(entries, start=1):
        tail = f"_{entry.score}"
        body = "_".join(part for part in (safe_segment(entry.company, 28), safe_segment(entry.role, 36)) if part) or "Job"
        base = f"{rank:02d}_{body}"[: _MAX_SEGMENT - len(tail)].rstrip("_") + tail
        name, counter = base, 2
        while name.casefold() in used:
            suffix = f"_{counter}"
            name = base[: _MAX_SEGMENT - len(suffix)] + suffix
            counter += 1
        used.add(name.casefold())
        entry.folder = name


def _index_csv(entries: list[BundleEntry]) -> bytes:
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(INDEX_COLUMNS)
    for rank, entry in enumerate(entries, start=1):
        coverage = entry.keyword_coverage or {}
        pct = coverage.get("pct")
        gaps = coverage.get("missing_unbacked") or []
        writer.writerow([_csv_cell(v) for v in (
            rank, entry.score, entry.category, entry.company, entry.role, entry.location,
            entry.job_url, entry.apply_url, identify_ats(entry.apply_url) or "career_site",
            entry.folder, "" if pct is None else pct, "; ".join(str(x) for x in gaps),
        )])
    return ("\ufeff" + buffer.getvalue()).encode("utf-8")


def _build_zip(entries: list[BundleEntry], file_stem: str) -> bytes:
    _folder_names(entries)
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        def add(name: str, data: bytes) -> None:
            info = zipfile.ZipInfo(name, date_time=_ZIP_TIMESTAMP)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, data)

        add("00_INDEX.csv", _index_csv(entries))
        for entry in entries:
            add(f"{entry.folder}/{file_stem}.pdf", entry.pdf_bytes)
            if entry.docx_bytes:
                add(f"{entry.folder}/{file_stem}.docx", entry.docx_bytes)
            link = [f"Role: {entry.role}", f"Company: {entry.company}", f"Match score: {entry.score}",
                    f"Job page: {entry.job_url}", f"Apply: {entry.apply_url}",
                    f"ATS: {identify_ats(entry.apply_url) or 'career_site'}"]
            add(f"{entry.folder}/job_link.txt", ("\n".join(link) + "\n").encode("utf-8"))
    return output.getvalue()


def assemble_bundle(
    entries: list[BundleEntry],
    *,
    full_name: str | None,
    max_bytes: int,
    skipped: dict[uuid.UUID, str] | None = None,
) -> BundleResult:
    """Order by score, build the archive and drop the lowest scores until it fits."""
    ordered = sorted(entries, key=lambda e: (-e.score, e.company.casefold(), e.role.casefold()))
    dropped: list[BundleEntry] = []
    stem = candidate_file_stem(full_name)
    skipped = dict(skipped or {})
    while ordered:
        data = _build_zip(ordered, stem)
        if len(data) <= max_bytes:
            break
        dropped.insert(0, ordered.pop())
    else:
        data = None
    for entry in dropped:
        skipped[entry.job_id] = "dropped: attachment size limit"
    if data is None:
        return BundleResult(None, [], skipped, dropped)
    return BundleResult(data, ordered, skipped, dropped, hashlib.sha256(data).hexdigest())


def _read_verified(relative_path: str, expected_sha256: str | None) -> bytes | None:
    try:
        path = resolve_private_path(relative_path)
        if not path.is_file():
            return None
        data = path.read_bytes()
    except (OSError, ValueError):
        return None
    if expected_sha256 and hashlib.sha256(data).hexdigest() != expected_sha256:
        return None
    return data


def _load_files(rows: list[tuple[uuid.UUID, str, str | None, str | None]]) -> dict[uuid.UUID, tuple[bytes | None, bytes | None]]:
    return {
        job_id: (_read_verified(pdf, sha), _read_verified(docx, None) if docx else None)
        for job_id, pdf, sha, docx in rows
    }


async def build_resume_bundle(session: AsyncSession, batch_id: uuid.UUID, *, max_bytes: int) -> BundleResult:
    """Collect the ready resumes of one batch; failures are reported per job, never raised."""
    batch = await session.get(ResumeBatchRun, batch_id)
    if batch is None:
        return BundleResult(None, [], {}, [])
    rows = (await session.execute(
        select(ResumeBatchItem, JobListing, TailoredResume)
        .join(JobListing, JobListing.id == ResumeBatchItem.job_id)
        .outerjoin(TailoredResume, TailoredResume.item_id == ResumeBatchItem.id)
        .where(ResumeBatchItem.run_id == batch_id)
        .order_by(ResumeBatchItem.created_at.asc())
    )).all()
    revision = (await session.execute(
        select(CareerProfileRevision).where(
            CareerProfileRevision.profile_id == 1,
            CareerProfileRevision.revision == batch.profile_revision,
        )
    )).scalar_one_or_none()
    full_name = str(((revision.snapshot or {}).get("personal") or {}).get("full_name") or "") if revision else ""

    skipped: dict[uuid.UUID, str] = {}
    candidates: list[tuple[ResumeBatchItem, JobListing, TailoredResume]] = []
    for item, job, resume in rows:
        if item.status == "ready" and resume is not None:
            candidates.append((item, job, resume))
        elif item.status == "failed":
            skipped[job.id] = "generation failed"
        elif item.status == "cancelled":
            skipped[job.id] = "cancelled"
        else:
            skipped[job.id] = "not finished before the report was sent"

    files = await asyncio.to_thread(
        _load_files,
        [(job.id, resume.pdf_relative_path, resume.pdf_sha256, resume.docx_relative_path) for _, job, resume in candidates],
    )
    entries: list[BundleEntry] = []
    for item, job, resume in candidates:
        pdf, docx = files[job.id]
        if pdf is None:
            skipped[job.id] = "PDF missing or failed its checksum"
            continue
        entries.append(BundleEntry(
            job_id=job.id, score=int(item.match_score or 0), category=item.match_category or "",
            company=job.company or "", role=job.title, location=job.location or "",
            job_url=job.canonical_url, apply_url=job.application_url,
            pdf_bytes=pdf, docx_bytes=docx, keyword_coverage=dict(resume.keyword_coverage or {}),
        ))
    return await asyncio.to_thread(
        assemble_bundle, entries, full_name=full_name, max_bytes=max_bytes, skipped=skipped,
    )


def zip_timestamp_label(now: datetime | None = None) -> str:
    return (now or datetime.now(timezone.utc)).strftime("%Y-%m-%d_%H%M")
