from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.models.job_research import RecruiterContact
from app.db.models.resume_manager import ResumeCompanyResearch

logger = logging.getLogger(__name__)


def _key(value: str | None) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", (value or "").casefold()))[:300]


def _parse_results(raw: Any) -> list[dict[str, Any]]:
    try:
        payload = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return []
    values = payload.get("results", []) if isinstance(payload, dict) else []
    result = []
    for row in values:
        if not isinstance(row, dict):
            continue
        url = str(row.get("url") or "")
        try:
            parsed = urlsplit(url)
            if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
                continue
        except ValueError:
            continue
        result.append({
            "title": str(row.get("title") or "")[:240],
            "url": url[:2000],
            "snippet": str(row.get("snippet") or row.get("content") or "")[:500],
            "published_date": str(row.get("published_date") or row.get("publishedDate") or "")[:80] or None,
        })
    return result


def _classify(result: dict[str, Any], company: str) -> str:
    text = " ".join(str(result.get(key) or "") for key in ("title", "snippet", "url")).casefold()
    has_company = bool(_key(company)) and _key(company) in _key(text)
    if has_company and re.search(r"\b(resume|résumé|cv|curriculum vitae|portfolio)\b", text):
        return "public_resume_reference_unverified"
    if re.search(r"\b(careers?|hiring|recruit(ing|ment)|engineering team|technology team|job description)\b", text):
        return "company_or_hiring_context"
    return "role_or_industry_context"


def _safe_result(result: dict[str, Any], company: str) -> dict[str, Any]:
    return {**result, "kind": _classify(result, company)}


async def research_company_role(
    session: AsyncSession,
    *,
    company: str | None,
    job_title: str,
) -> dict[str, Any]:
    """Search each company/role pair once per cache window; do not infer hiring success."""
    company_name = (company or "").strip()
    role = (job_title or "").strip()
    if not company_name:
        return {
            "status": "skipped", "reason": "Company name is not available in the saved vacancy.",
            "sources": [], "public_resume_reference_count": 0,
            "interpretation": "No company-specific research was possible without a company name.",
        }
    company_key, role_key = _key(company_name), _key(role)
    now = datetime.now(timezone.utc)
    cached = await session.execute(
        select(ResumeCompanyResearch).where(
            ResumeCompanyResearch.company_key == company_key,
            ResumeCompanyResearch.role_key == role_key,
        )
    )
    entry = cached.scalar_one_or_none()
    if entry is not None and entry.expires_at > now:
        data = dict(entry.research or {})
        data["status"] = "cached"
        return data

    settings = get_settings()
    queries = [
        f'"{company_name}" "{role}" (careers OR hiring OR engineering OR technology team)',
        f'"{company_name}" "{role}" (resume OR résumé OR CV OR portfolio OR hired OR joined OR "employee profile" OR "career story")',
    ]
    # The existing shared search tool caps query input at 500 characters.
    queries = [query[:500] for query in queries]
    sources: list[dict[str, Any]] = []
    errors: list[str] = []
    try:
        from app.tools.web_search import build_web_search_tool
        search = build_web_search_tool(settings.searxng_base_url)
        for query in queries:
            try:
                response = await asyncio.wait_for(
                    search.ainvoke({
                        "query": query,
                        "categories": "general",
                        "max_results": settings.resume_company_research_results_per_query,
                    }),
                    timeout=25,
                )
                if isinstance(response, str) and response.startswith("Web search failed:"):
                    raise RuntimeError(response[:250])
                for result in _parse_results(response):
                    normalized = _safe_result(result, company_name)
                    if not any(old.get("url") == normalized["url"] for old in sources):
                        sources.append(normalized)
            except Exception as exc:
                errors.append(f"{type(exc).__name__}: {str(exc)[:250]}")
    except Exception as exc:
        errors.append(f"Search unavailable: {type(exc).__name__}: {str(exc)[:250]}")

    # Only propose email addresses already independently stored with high evidence confidence.
    contact_result = await session.execute(
        select(RecruiterContact)
        .where(RecruiterContact.company_name.ilike(f"%{company_name[:100]}%"), RecruiterContact.confidence >= 85)
        .order_by(RecruiterContact.confidence.desc(), RecruiterContact.last_verified_at.desc())
        .limit(5)
    )
    contacts = [
        {
            "email": row.email,
            "name": row.full_name,
            "title": row.job_title,
            "source_url": row.source_url,
            "confidence": row.confidence,
        }
        for row in contact_result.scalars().all()
        if row.email and "@" in row.email
    ]
    public_resume_count = sum(1 for row in sources if row["kind"] == "public_resume_reference_unverified")
    data = {
        "status": "researched" if sources else "no_results",
        "company": company_name,
        "role": role,
        "researched_at": now.isoformat(),
        "queries": queries,
        "sources": sources[: settings.resume_company_research_results_per_query * 2],
        "public_resume_reference_count": public_resume_count,
        "public_resume_note": (
            "Publicly indexed résumé/CV/portfolio references were found, but this search does not establish that an individual was hired or successful at this company. "
            "They are not copied into the candidate's resume; no third-party personal details are used as candidate evidence."
            if public_resume_count else
            "No clearly labelled public résumé/CV reference was found in these results. This does not prove none exists."
        ),
        "interpretation": "Company, role and public hiring context are research leads only; use vacancy text and verified profile evidence for resume content.",
        "errors": errors[:4],
        "suggested_contacts": contacts,
    }
    expires_at = now + timedelta(days=settings.resume_company_research_cache_days)
    if entry is None:
        entry = ResumeCompanyResearch(
            company_key=company_key, role_key=role_key, company_name=company_name,
            job_title=role, research=data, researched_at=now, expires_at=expires_at,
        )
        session.add(entry)
    else:
        entry.research = data
        entry.researched_at = now
        entry.expires_at = expires_at
    await session.flush()
    return data
