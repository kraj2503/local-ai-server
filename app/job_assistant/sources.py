from __future__ import annotations

import asyncio
import ipaddress
from email.utils import parsedate_to_datetime
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from html import unescape
from typing import Any
from urllib.parse import quote, urlsplit

import httpx
from bs4 import BeautifulSoup


FEED_TIMEOUT = httpx.Timeout(18.0, connect=6.0)
MAX_FEED_BYTES = 5 * 1024 * 1024
USER_AGENT = "HomeAIResearch/1.0 (+personal job discovery; respects public feed terms)"


def _plain(value: Any, limit: int = 12000) -> str:
    if not isinstance(value, str):
        return ""
    soup = BeautifulSoup(unescape(value), "html.parser")
    return " ".join(soup.get_text(" ", strip=True).split())[:limit]


def _published_iso(value: Any) -> str | None:
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(float(value), tz=timezone.utc).isoformat()
        except (OverflowError, OSError, ValueError):
            return None
    if isinstance(value, str) and value.strip():
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            try:
                parsed = parsedate_to_datetime(value)
            except (TypeError, ValueError, OverflowError):
                return value[:80]
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc).isoformat()
    return None


def _safe_http_url(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = urlsplit(value.strip())
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
            return None
        if parsed.port not in (None, 80, 443):
            return None
        if parsed.hostname.casefold().endswith((".local", ".internal", ".localhost")):
            return None
        try:
            address = ipaddress.ip_address(parsed.hostname)
            if not address.is_global:
                return None
        except ValueError:
            pass
        return value.strip()[:2000]
    except ValueError:
        return None


def _payload(*, source_url: str, title: str, company: str, description: str,
             location: str = "", salary: str = "", employment: str = "",
             arrangement: str = "") -> str:
    headers = [f"Source URL: {source_url}", "Content type: Job feed", f"Title: {title}"]
    body = ["Source attribution: Original job-board listing"]
    if company:
        body.append(f"Company: {company}")
    if location:
        body.append(f"Location: {location}")
    if salary:
        body.append(f"Salary: {salary}")
    if employment:
        body.append(f"Employment Type: {employment}")
    if arrangement:
        body.append(f"Work arrangement: {arrangement}")
    body.extend(["Job Description", description])
    return ("\n".join(headers) + "\n\n" + "\n".join(body))[:30000]


def _normalize_feed_job(*, source_name: str, source_url: Any, title: Any, company: Any,
                        description: Any, application_url: Any = None, location: Any = None,
                        salary: Any = None, employment: Any = None, arrangement: Any = None,
                        published: Any = None, provider_id: Any = None) -> dict[str, Any] | None:
    url = _safe_http_url(source_url)
    title_text = " ".join(str(title or "").split())[:500]
    company_text = " ".join(str(company or "").split())[:300]
    description_text = _plain(str(description or ""))
    if not url or len(title_text) < 4 or len(company_text) < 2 or len(description_text) < 180:
        return None
    app_url = _safe_http_url(application_url) or url
    location_text = " ".join(str(location or "").split())[:300] or None
    salary_text = " ".join(str(salary or "").split())[:300] or None
    employment_text = " ".join(str(employment or "").split())[:100] or None
    arrangement_text = " ".join(str(arrangement or "").split())[:100] or None
    payload = _payload(
        source_url=url, title=title_text, company=company_text,
        description=description_text, location=location_text or "",
        salary=salary_text or "", employment=employment_text or "",
        arrangement=arrangement_text or "",
    )
    return {
        "url": url,
        "title": title_text,
        "snippet": description_text[:1200],
        "published_date": published,
        "source_name": source_name,
        "source_type": "remote_job_board",
        "application_url": app_url,
        "_prefetched_payload": payload,
        "_provider_id": str(provider_id or "")[:200],
        "_attribution": source_name,
    }


class FeedDomainBlocked(RuntimeError):
    pass


async def _get(
    client: httpx.AsyncClient,
    url: str,
    *,
    params: dict[str, Any] | None = None,
    blocked_domains: set[str] | None = None,
) -> httpx.Response:
    host = (urlsplit(url).hostname or "").casefold()
    if blocked_domains and host in blocked_domains:
        raise FeedDomainBlocked(host)
    response = await client.get(url, params=params, headers={"User-Agent": USER_AGENT, "Accept": "application/json, application/rss+xml, application/xml, text/xml;q=0.9, */*;q=0.5"})
    response.raise_for_status()
    if len(response.content) > MAX_FEED_BYTES:
        raise ValueError("feed_response_too_large")
    return response


def _himalayas_listing_url(job: dict[str, Any]) -> str | None:
    for candidate in (job.get("url"), job.get("guid")):
        if isinstance(candidate, str) and candidate.startswith(("https://", "http://")):
            return candidate
    guid = job.get("guid")
    if isinstance(guid, str) and guid.startswith("/companies/"):
        return "https://himalayas.app" + guid
    if isinstance(guid, str) and "/" in guid and not guid.startswith(("http://", "https://")):
        return "https://himalayas.app/companies/" + guid.strip("/")
    company_slug = job.get("companySlug")
    slug = job.get("slug")
    if company_slug and slug:
        return f"https://himalayas.app/companies/{quote(str(company_slug), safe='-_')}/jobs/{quote(str(slug), safe='-_')}"
    return None


def _profile_relevant(item: dict[str, Any], titles: list[str], skills: list[str]) -> bool:
    from app.job_assistant.role_match import title_matches_preferences

    if title_matches_preferences(str(item.get("title") or ""), titles):
        return True
    text = f"{item.get('title') or ''} {item.get('snippet') or ''}".casefold()
    skill_hits = sum(1 for skill in skills if skill.casefold() in text)
    return skill_hits >= 2


def _normalize_jobicy_job(job: dict[str, Any]) -> dict[str, Any] | None:
    salary = None
    if job.get("salaryMin") or job.get("salaryMax"):
        currency = str(job.get("salaryCurrency") or "").strip()
        period = str(job.get("salaryPeriod") or "annual").strip()
        salary = f"{currency} {job.get('salaryMin') or '?'}–{job.get('salaryMax') or '?'} ({period})".strip()
    return _normalize_feed_job(
        source_name="Jobicy", source_url=job.get("url"),
        title=job.get("jobTitle"), company=job.get("companyName"),
        description=job.get("jobDescription"),
        application_url=job.get("applyUrl") or job.get("url"),
        location=job.get("jobGeo") or "Remote — check listing for eligible countries",
        salary=salary, employment=job.get("jobType"), arrangement="Remote",
        published=_published_iso(job.get("pubDate")), provider_id=job.get("id"),
    )


def _normalize_remotive_job(job: dict[str, Any]) -> dict[str, Any] | None:
    return _normalize_feed_job(
        source_name="Remotive", source_url=job.get("url"),
        title=job.get("title"), company=job.get("company_name"),
        description=job.get("description"), application_url=job.get("url"),
        location=job.get("candidate_required_location") or "Remote — check listing for eligible countries",
        salary=job.get("salary"), employment=job.get("job_type"), arrangement="Remote",
        published=_published_iso(job.get("publication_date")), provider_id=job.get("id"),
    )

async def fetch_public_job_feeds(
    profile: Any,
    *,
    enabled: bool = True,
    blocked_domains: set[str] | None = None,
    on_access_denied: Any | None = None,
    provider_enabled: set[str] | None = None,
    provider_limits: dict[str, int] | None = None,
    return_provider_status: bool = False,
) -> tuple[list[dict[str, Any]], list[str]] | tuple[list[dict[str, Any]], list[str], dict[str, bool]]:
    """Fetch bounded public feeds while honoring persisted host-level access denials."""
    if not enabled:
        return ([], [], {}) if return_provider_status else ([], [])
    titles = list(dict.fromkeys((profile.preferences.preferred_titles or [profile.professional_headline or ""])[:3]))
    titles = [title for title in titles if title]
    skills = list(dict.fromkeys((profile.skills or [])[:4]))
    keyword = " ".join(titles[:2] + skills[:2]).strip() or "software engineer"
    results: list[dict[str, Any]] = []
    errors: list[str] = []

    async with httpx.AsyncClient(timeout=FEED_TIMEOUT, trust_env=False, follow_redirects=False) as client:
        async def himalayas() -> list[dict[str, Any]]:
            response = await _get(client, "https://himalayas.app/jobs/api/search", params={"q": keyword[:100], "sort": "recent", "page": 1}, blocked_domains=blocked_domains)
            data = response.json()
            jobs = data.get("jobs", []) if isinstance(data, dict) else []
            normalized = []
            for job in jobs[:20]:
                if not isinstance(job, dict):
                    continue
                expiry = job.get("expiryDate")
                try:
                    if expiry and float(expiry) < datetime.now(timezone.utc).timestamp():
                        continue
                except (TypeError, ValueError):
                    pass
                salary = None
                if job.get("minSalary") or job.get("maxSalary"):
                    currency = str(job.get("currency") or "").strip()
                    period = str(job.get("salaryPeriod") or "annual").strip()
                    salary = f"{currency} {job.get('minSalary') or '?'}–{job.get('maxSalary') or '?'} ({period})".strip()
                # Preserve provider eligibility metadata without applying an India-only
                # filter. Work authorization remains a per-listing decision for the user.
                restrictions = job.get("locationRestrictions") or []
                timezone_restrictions = job.get("timezoneRestrictions") or []
                if isinstance(restrictions, str):
                    restrictions = [restrictions]
                elif not isinstance(restrictions, (list, tuple)):
                    restrictions = []
                if isinstance(timezone_restrictions, str):
                    timezone_restrictions = [timezone_restrictions]
                elif not isinstance(timezone_restrictions, (list, tuple)):
                    timezone_restrictions = []
                raw_location = str(job.get("location") or "Remote").strip()
                eligibility_parts = []
                if restrictions:
                    eligibility_parts.append(
                        "Eligible locations: " + ", ".join(str(value) for value in restrictions[:12])
                    )
                if timezone_restrictions:
                    eligibility_parts.append(
                        "Timezone restrictions: " + ", ".join(str(value) for value in timezone_restrictions[:12])
                    )
                location = " — ".join([raw_location, *eligibility_parts]) if eligibility_parts else raw_location
                item = _normalize_feed_job(
                    source_name="Himalayas", source_url=_himalayas_listing_url(job),
                    title=job.get("title"), company=job.get("companyName"),
                    description=job.get("description"), application_url=job.get("applicationLink"),
                    location=location, salary=salary, employment=job.get("employmentType"),
                    arrangement="Remote", published=_published_iso(job.get("pubDate")), provider_id=job.get("guid"),
                )
                if item:
                    results.append(item)
                    normalized.append(item)
            return normalized

        async def remoteok() -> list[dict[str, Any]]:
            response = await _get(client, "https://remoteok.com/api", blocked_domains=blocked_domains)
            data = response.json()
            normalized = []
            for job in (data[1:] if isinstance(data, list) else []):
                if not isinstance(job, dict):
                    continue
                item = _normalize_feed_job(
                    source_name="Remote OK", source_url=job.get("url"), title=job.get("position"),
                    company=job.get("company"), description=job.get("description"),
                    application_url=job.get("apply_url") or job.get("url"), location=job.get("location") or "Remote — country eligibility unconfirmed",
                    salary=job.get("salary"), arrangement="Remote",
                    published=_published_iso(job.get("date")), provider_id=job.get("id"),
                )
                if item:
                    results.append(item)
                    normalized.append(item)
                if len(normalized) >= 30:
                    break
            return normalized

        async def wwr() -> list[dict[str, Any]]:
            response = await _get(client, "https://weworkremotely.com/categories/remote-programming-jobs.rss", blocked_domains=blocked_domains)
            root = ET.fromstring(response.content)
            normalized = []
            for entry in root.findall(".//item")[:40]:
                title = entry.findtext("title") or ""
                link = entry.findtext("link") or ""
                description = entry.findtext("description") or ""
                # WWR title convention is generally "Company: Role".
                company, role = (title.split(":", 1) + [""])[:2] if ":" in title else ("", title)
                item = _normalize_feed_job(
                    source_name="We Work Remotely", source_url=link, title=role or title,
                    company=company, description=description, application_url=link,
                    location="Remote; country eligibility must be checked in the listing",
                    arrangement="Remote", published=_published_iso(entry.findtext("pubDate")),
                )
                if item:
                    results.append(item)
                    normalized.append(item)
            return normalized

        async def jobicy() -> list[dict[str, Any]]:
            limit = min(100, max(1, (provider_limits or {}).get("Jobicy", 100)))
            response = await _get(
                client, "https://jobicy.com/api/jobs",
                params={"count": limit, "geo": "Remote", "tag": keyword[:80]},
                blocked_domains=blocked_domains,
            )
            data = response.json()
            if not isinstance(data, dict) or not isinstance(data.get("jobs", []), list):
                raise ValueError("jobicy_invalid_response")
            normalized = []
            for job in data.get("jobs", [])[:limit]:
                if isinstance(job, dict):
                    item = _normalize_jobicy_job(job)
                    if item:
                        results.append(item)
                        normalized.append(item)
            return normalized

        async def remotive() -> list[dict[str, Any]]:
            limit = min(100, max(1, (provider_limits or {}).get("Remotive", 100)))
            response = await _get(
                client, "https://remotive.com/api/remote-jobs",
                params={"search": keyword[:80], "limit": limit},
                blocked_domains=blocked_domains,
            )
            data = response.json()
            if not isinstance(data, dict) or not isinstance(data.get("jobs", []), list):
                raise ValueError("remotive_invalid_response")
            normalized = []
            for job in data.get("jobs", [])[:limit]:
                if isinstance(job, dict):
                    item = _normalize_remotive_job(job)
                    if item:
                        results.append(item)
                        normalized.append(item)
            return normalized

        adapters = [("Himalayas", himalayas), ("Remote OK", remoteok), ("We Work Remotely", wwr)]
        if provider_enabled is None or "Jobicy" in provider_enabled:
            adapters.append(("Jobicy", jobicy))
        if provider_enabled is None or "Remotive" in provider_enabled:
            adapters.append(("Remotive", remotive))
        outcomes = await asyncio.gather(*(adapter() for _, adapter in adapters), return_exceptions=True)
        provider_status: dict[str, bool] = {}
        for (name, adapter), outcome in zip(adapters, outcomes):
            if name in {"Jobicy", "Remotive"}:
                provider_status[name] = not isinstance(outcome, BaseException)
            if isinstance(outcome, FeedDomainBlocked):
                continue
            if isinstance(outcome, httpx.HTTPStatusError):
                status = outcome.response.status_code
                endpoint = str(outcome.request.url)
                host = (urlsplit(endpoint).hostname or "").casefold()
                if status in {401, 403} and host and on_access_denied is not None:
                    await on_access_denied(host, status, endpoint, f"HTTP {status} from public feed")
                errors.append(f"{name} feed unavailable: HTTP {status}.")
            elif isinstance(outcome, BaseException):
                errors.append(f"{name} feed unavailable: {type(outcome).__name__}.")

    titles = list(dict.fromkeys((profile.preferences.preferred_titles or [])[:3]))
    skills = list(dict.fromkeys((profile.skills or [])[:12]))
    filtered = [item for item in results if _profile_relevant(item, titles, skills)]
    deduped: dict[str, dict[str, Any]] = {}
    for item in filtered:
        deduped.setdefault(item["url"], item)
    normalized_results = list(deduped.values())
    if return_provider_status:
        return normalized_results[:100], errors, provider_status
    return normalized_results[:50], errors


def extract_funded_company(result: dict[str, Any]) -> str | None:
    """Conservative company-name extraction from funding-news headlines only."""
    title = " ".join(str(result.get("title") or "").split())
    patterns = (
        r"^(.{2,70}?)\s+(?:raises?|raised|secures?|secured|closes?|closed|lands?|landed)\s+(?:a\s+)?(?:\$|₹|€|£|[0-9])",
        r"^(.{2,70}?)\s+(?:announces?|announced)\s+(?:a\s+)?(?:series\s+[a-f]|seed|funding)",
    )
    for pattern in patterns:
        match = re.search(pattern, title, re.I)
        if not match:
            continue
        company = match.group(1).strip(" -:|.,")
        company = re.sub(r"\s+(?:raises?|raised|secures?|secured)$", "", company, flags=re.I)
        if len(company) < 2 or len(company.split()) > 7:
            return None
        if re.search(r"\b(?:startup funding|funding news|venture capital|techcrunch|yourstory|crunchbase|businesswire)\b", company, re.I):
            return None
        return company[:100]
    return None


def extract_roundup_companies(result: dict[str, Any]) -> list[str]:
    """Company names from weekly funding-roundup headlines such as
    "From Boldfit To Origin — Indian Startups Raised Over $236 Mn This Week"."""
    title = " ".join(str(result.get("title") or "").split())
    match = re.match(r"^From\s+(.{2,40}?)\s+to\s+(.{2,40}?)\s*(?:[—–:|,-]|\bIndian\b|\bStartups?\b)", title, re.I)
    if not match:
        return []
    names = []
    for raw in match.groups():
        name = raw.strip(" -:|.,")
        if 2 <= len(name) <= 40 and len(name.split()) <= 4:
            names.append(name)
    return names
