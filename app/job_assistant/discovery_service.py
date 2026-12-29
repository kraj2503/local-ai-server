from __future__ import annotations

import asyncio
import json
import logging
import re
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.core.config import Settings, get_settings
from app.db.models.career_profile import CareerProfile
from app.db.models.job_listing import JobDiscoveryRun, JobDiscoveryRunJob, JobListing, JobMatch
from app.db.models.job_research import CompanySource, JobFeedSyncState, JobSourceBlocklist, JobSourceHealth, RecruiterContact
from app.job_assistant.ats_boards import board_from_url, fetch_ats_board_candidates, probe_company_boards
from app.job_assistant.ats import ATSFetchError, ats_api_hostname, fetch_public_ats_posting, looks_like_search_or_category_url
from app.job_assistant.extraction import detect_expired_marker, extract_job_fields, normalize_company_name
from app.job_assistant.discovery_history import classify_discovery_status
from app.job_assistant.llm_extraction import extract_with_local_ollama_detailed
from app.job_assistant.matching import calculate_job_match
from app.job_assistant.normalization import canonicalize_url
from app.job_assistant.query_planner import build_job_search_queries
from app.job_assistant.sources import extract_funded_company, extract_roundup_companies, fetch_public_job_feeds
from app.job_assistant.job_board_parsers import (
    build_job_board_candidates_from_listing_pages,
    is_job_board_listing_url,
)
from app.job_assistant.source_health import cooldown_remaining, is_persistable_source_failure, mark_source_failure, mark_source_success
from app.providers.ollama import OllamaProvider
from app.schemas.career_profile import CareerProfileData

logger = logging.getLogger(__name__)
PROFILE_ID = 1
PERSONAL_EMAIL_DOMAINS = {
    "gmail.com", "yahoo.com", "outlook.com", "hotmail.com", "icloud.com",
    "proton.me", "protonmail.com", "live.com", "aol.com",
}
EMAIL_RE = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.I)
NAME_ROLE_RE = re.compile(
    r"\b([A-Z][a-z]{1,30}(?:\s+[A-Z][a-z]{1,30}){1,2})\s*[,|–-]?\s*"
    r"(Talent Acquisition|Talent Partner|Recruiter|Recruitment|HR Business Partner|People Partner)\b",
)


class ConsecutiveTimeoutCircuitBreaker:
    """Open after a configurable run of consecutive local-LLM timeouts."""

    def __init__(self, threshold: int = 2):
        if threshold < 1:
            raise ValueError("Circuit-breaker threshold must be at least one.")
        self.threshold = threshold
        self.consecutive_timeouts = 0
        self.opened = False

    @property
    def is_open(self) -> bool:
        return self.opened

    def record(self, status: str) -> bool:
        if self.opened:
            return True
        if status == "timeout":
            self.consecutive_timeouts += 1
            if self.consecutive_timeouts >= self.threshold:
                self.opened = True
        else:
            # A non-timeout result breaks the consecutive-timeout streak.
            self.consecutive_timeouts = 0
        return self.opened


class CareerProfileRequiredError(RuntimeError):
    """Raised when there is not enough verified profile data to search."""


class JobDiscoveryService:
    def __init__(
        self,
        session: AsyncSession,
        *,
        settings: Settings | None = None,
        search_tool: Any | None = None,
        fetch_tool: Any | None = None,
        llm_provider: Any | None = None,
    ):
        self.session = session
        self.settings = settings or get_settings()
        self.search_tool = search_tool
        self.fetch_tool = fetch_tool
        self.llm_provider = llm_provider
        # Run-scoped source health: a failing host is skipped for the rest of this run.
        self._failed_domains: set[str] = set()
        self._domain_locks: dict[str, asyncio.Lock] = {}
        self._attempted_urls: set[str] = set()
        self._blocked_domains: set[str] = set()
        self._blocklist_lock = asyncio.Lock()
        self._persisted_cooldowns: dict[str, datetime] = {}

    async def _load_blocked_domains(self) -> set[str]:
        """Load exact denied hostnames once at the start of a discovery run."""
        result = await self.session.execute(select(JobSourceBlocklist.domain))
        self._blocked_domains = {str(domain).casefold() for domain in result.scalars().all()}
        return self._blocked_domains

    async def _load_persisted_cooldowns(self) -> None:
        """Restore active host cooldowns before starting concurrent fetch workers."""
        now = datetime.now(timezone.utc)
        result = await self.session.execute(
            select(JobSourceHealth.domain, JobSourceHealth.cooldown_until).where(
                JobSourceHealth.cooldown_until > now
            )
        )
        self._persisted_cooldowns = {
            str(domain).casefold(): until
            for domain, until in result.all()
            if until is not None
        }

    async def _record_source_health(
        self,
        domain: str,
        *,
        failure_category: str | None = None,
        detail: str = "",
    ) -> None:
        """Persist one completed fetch outcome; called sequentially by the run loop."""
        host = (domain or "").strip().rstrip(".").casefold()
        if not host or len(host) > 253:
            return
        if failure_category is not None and not is_persistable_source_failure(failure_category):
            return
        now = datetime.now(timezone.utc)
        result = await self.session.execute(
            select(JobSourceHealth).where(JobSourceHealth.domain == host)
        )
        health = result.scalar_one_or_none()
        if health is None:
            health = JobSourceHealth(domain=host)
            self.session.add(health)
        if failure_category is not None:
            health.failure_count = (health.failure_count or 0) + 1
            health.consecutive_failure_count = (health.consecutive_failure_count or 0) + 1
            health.last_failure_category = failure_category[:80]
            health.last_failure_detail = (detail or failure_category)[:1000]
            health.last_failure_at = now
            remaining = cooldown_remaining(host, now=now)
            health.cooldown_until = now + timedelta(seconds=remaining) if remaining > 0 else None
            if health.cooldown_until is not None:
                self._persisted_cooldowns[host] = health.cooldown_until
        else:
            health.consecutive_failure_count = 0
            health.last_success_at = now
            health.cooldown_until = None
            self._persisted_cooldowns.pop(host, None)
        await self.session.flush()

    async def _record_access_denial(
        self, domain: str, status_code: int, url: str, reason: str,
    ) -> None:
        """Persist an explicit 401/403 denial; never generalize to sibling subdomains."""
        host = (domain or "").strip().rstrip(".").casefold()
        if not host or status_code not in {401, 403}:
            return
        if len(host) > 253:
            return
        lock = getattr(self, "_blocklist_lock", None)
        if lock is None:
            lock = self._blocklist_lock = asyncio.Lock()
        async with lock:
            now = datetime.now(timezone.utc)
            statement = pg_insert(JobSourceBlocklist).values(
                domain=host,
                status_code=status_code,
                reason=(reason or f"HTTP {status_code}")[:500],
                last_url=url[:2000] if url else None,
                occurrence_count=1,
                first_seen_at=now,
                last_seen_at=now,
            )
            statement = statement.on_conflict_do_update(
                index_elements=[JobSourceBlocklist.domain],
                set_={
                    "status_code": statement.excluded.status_code,
                    "reason": statement.excluded.reason,
                    "last_url": statement.excluded.last_url,
                    "occurrence_count": JobSourceBlocklist.occurrence_count + 1,
                    "last_seen_at": now,
                },
            )
            await self.session.execute(statement)
            await self.session.commit()
            self._blocked_domains.add(host)
            self._failed_domains.add(host)

    @staticmethod
    def _denial_status(detail: str) -> int | None:
        match = re.search(r"\bhttp\s+(401|403)\b", detail or "", flags=re.I)
        return int(match.group(1)) if match else None

    @staticmethod
    def _denial_host(detail: str, fallback: str) -> tuple[str, str]:
        match = re.search(r"\bURL:\s*(https?://[^\s]+)", detail or "", flags=re.I)
        if match:
            denied_url = match.group(1).rstrip(".,);]")
            try:
                denied_host = (urlsplit(denied_url).hostname or "").casefold()
                if denied_host:
                    return denied_host, denied_url
            except ValueError:
                pass
        return fallback, ""

    def _build_queries(self, profile: CareerProfileData) -> list[str]:
        return build_job_search_queries(profile)

    def _get_tools(self):
        if self.search_tool is None:
            from app.tools.web_search import build_web_search_tool
            self.search_tool = build_web_search_tool(self.settings.searxng_base_url)
        if self.fetch_tool is None:
            from app.tools.web_fetch import build_web_fetch_tool
            self.fetch_tool = build_web_fetch_tool()
        return self.search_tool, self.fetch_tool

    def _get_llm_provider(self):
        if self.llm_provider is None:
            self.llm_provider = OllamaProvider(settings=self.settings)
        return self.llm_provider

    async def _search(self, query: str, *, categories: str = "general", time_range: str | None = None) -> list[dict[str, Any]]:
        search_tool, _ = self._get_tools()
        response = await search_tool.ainvoke({
            "query": query,
            "categories": categories,
            "time_range": time_range,
            "max_results": min(20, self.settings.job_discovery_results_per_query),
        })
        try:
            payload = json.loads(response) if isinstance(response, str) else response
        except (TypeError, ValueError) as exc:
            raise RuntimeError("SearXNG returned an invalid search response.") from exc
        results = payload.get("results", []) if isinstance(payload, dict) else []
        return [item for item in results if isinstance(item, dict)]

    async def _search_many(self, queries: list[str], *, categories: str = "general") -> tuple[list[dict[str, Any]], list[str], int]:
        semaphore = asyncio.Semaphore(self.settings.job_discovery_search_concurrency)

        async def one(query: str):
            async with semaphore:
                try:
                    return query, await self._search(query, categories=categories), None
                except Exception as exc:
                    return query, [], f"Search failed for query '{query}': {type(exc).__name__}."

        outcomes = await asyncio.gather(*(one(query) for query in queries))
        combined: dict[str, dict[str, Any]] = {}
        errors: list[str] = []
        raw_result_count = 0
        for query, results, error in outcomes:
            raw_result_count += len(results)
            if error:
                errors.append(error)
            for item in results:
                raw_url = item.get("url")
                if not isinstance(raw_url, str):
                    continue
                try:
                    normalized_url = canonicalize_url(raw_url)
                except ValueError:
                    continue
                if looks_like_search_or_category_url(normalized_url):
                    continue
                host = (urlsplit(normalized_url).hostname or "").casefold()
                if host in getattr(self, "_blocked_domains", set()):
                    continue
                combined.setdefault(normalized_url, item)
        return list(combined.values()), errors, raw_result_count

    async def _fetch_candidate(
        self, item: dict[str, Any], semaphore: asyncio.Semaphore,
    ) -> tuple[dict[str, Any], str | None, str | None]:
        url = item.get("url")
        if not isinstance(url, str) or not url.startswith(("http://", "https://")):
            return item, None, "invalid_url"
        try:
            host = (urlsplit(url).hostname or "").casefold()
        except ValueError:
            return item, None, "invalid_url"
        if not host:
            return item, None, "invalid_url"
        try:
            normalized_url = canonicalize_url(url)
        except ValueError:
            return item, None, "invalid_url"
        if normalized_url in self._attempted_urls:
            return item, None, "duplicate_url_skipped"
        self._attempted_urls.add(normalized_url)

        # A structured feed payload still belongs to its source hostname and must
        # respect the same persistent blocklist as fetched pages.
        if host in getattr(self, "_blocked_domains", set()):
            return item, None, "domain_blocklisted"
        prefetched = item.get("_prefetched_payload")
        if isinstance(prefetched, str) and prefetched:
            return item, prefetched, None

        _, fetch_tool = self._get_tools()
        api_host = ats_api_hostname(url)
        if api_host and api_host in getattr(self, "_blocked_domains", set()):
            return item, None, "ats_api_domain_blocklisted"

        if host in self._failed_domains:
            return item, None, "domain_skipped_after_previous_failure"
        persisted_until = getattr(self, "_persisted_cooldowns", {}).get(host)
        if persisted_until is not None and persisted_until > datetime.now(timezone.utc):
            return item, None, "domain_in_cooldown"
        if cooldown_remaining(host) > 0:
            return item, None, "domain_in_cooldown"

        lock = self._domain_locks.setdefault(host, asyncio.Lock())
        async with lock:
            if host in getattr(self, "_blocked_domains", set()):
                return item, None, "domain_blocklisted"
            if api_host and api_host in getattr(self, "_blocked_domains", set()):
                return item, None, "ats_api_domain_blocklisted"
            persisted_until = getattr(self, "_persisted_cooldowns", {}).get(host)
            if persisted_until is not None and persisted_until > datetime.now(timezone.utc):
                return item, None, "domain_in_cooldown"
            if host in self._failed_domains or cooldown_remaining(host) > 0:
                return item, None, "domain_skipped_after_previous_failure"
            async with semaphore:
                try:
                    payload = await asyncio.wait_for(fetch_public_ats_posting(url), timeout=15)
                    if payload is None:
                        payload = await asyncio.wait_for(fetch_tool.ainvoke({"url": url}), timeout=25)
                except ATSFetchError as exc:
                    self._failed_domains.add(host)
                    mark_source_failure(host, exc.category, detail=exc.detail)
                    if exc.status_code in {401, 403}:
                        await self._record_access_denial(host, exc.status_code, url, exc.detail)
                        if api_host:
                            await self._record_access_denial(
                                api_host, exc.status_code, url, f"ATS API denied: {exc.detail}",
                            )
                    return item, None, exc.category
                except asyncio.TimeoutError:
                    self._failed_domains.add(host)
                    mark_source_failure(host, "connection_timeout")
                    return item, None, "connection_timeout"
                except Exception as exc:
                    logger.info("Job source fetch failed for %s: %s", url, type(exc).__name__)
                    self._failed_domains.add(host)
                    mark_source_failure(host, "network_error")
                    return item, None, f"network_error:{type(exc).__name__}"

        if not isinstance(payload, str):
            return item, None, "invalid_fetch_response"
        if payload.startswith("Web fetch failed:"):
            detail = payload.partition(":")[2].strip()
            folded = detail.casefold()
            if "http 404" in folded:
                return item, payload, "http_404_not_found"
            denied_status = self._denial_status(detail)
            if denied_status:
                category = "http_401_auth_required" if denied_status == 401 else "http_403_access_restricted"
                denied_host, denied_url = self._denial_host(detail, host)
                await self._record_access_denial(denied_host, denied_status, denied_url or url, detail)
                mark_source_failure(denied_host, category, detail=detail)
                return item, payload, category
            if "http 429" in folded:
                mark_source_failure(host, "http_429_rate_limited", detail=detail)
                return item, payload, "http_429_rate_limited"
            if re.search(r"\bhttp\s+5\d\d\b", folded):
                mark_source_failure(host, "http_5xx_server_error", detail=detail)
                return item, payload, "http_5xx_server_error"
            if "tls_certificate_error" in folded or "certificate" in folded or "ssl" in folded:
                self._failed_domains.add(host)
                mark_source_failure(host, "tls_certificate_error", detail=detail)
                return item, payload, "tls_certificate_error"
            if "dns_error" in folded or "gaierror" in folded:
                self._failed_domains.add(host)
                mark_source_failure(host, "dns_error", detail=detail)
                return item, payload, "dns_error"
            if "timeout" in folded or "timed out" in folded:
                self._failed_domains.add(host)
                mark_source_failure(host, "connection_timeout", detail=detail)
                return item, payload, "connection_timeout"
            if "unsupported content type" in folded:
                return item, payload, "unsupported_content_type"
            if "connection_error" in folded or "network_error" in folded:
                self._failed_domains.add(host)
                mark_source_failure(host, "network_error", detail=detail)
                return item, payload, "network_error"
            return item, payload, f"fetch_error:{detail[:120]}"
        mark_source_success(host)
        return item, payload, None

    async def _fetch_candidates(
        self, candidates: list[dict[str, Any]],
    ) -> tuple[list[tuple[dict[str, Any], str]], int, int, list[str]]:
        """Fetch a candidate batch using the same SSRF, cooldown and source-health path."""
        if not candidates:
            return [], 0, 0, []
        semaphore = asyncio.Semaphore(self.settings.job_discovery_fetch_concurrency)
        results = await asyncio.gather(
            *(self._fetch_candidate(item, semaphore) for item in candidates),
            return_exceptions=True,
        )
        successful_pages: list[tuple[dict[str, Any], str]] = []
        fetched = failed = 0
        errors: list[str] = []
        for result in results:
            if isinstance(result, BaseException):
                failed += 1
                errors.append(f"Fetch worker failed: {type(result).__name__}.")
                continue
            item, payload, fetch_error = result
            try:
                host = (urlsplit(str(item.get("url") or "")).hostname or "").casefold()
            except ValueError:
                host = ""
            if fetch_error and is_persistable_source_failure(fetch_error):
                await self._record_source_health(
                    host,
                    failure_category=fetch_error.split(":", 1)[0],
                    detail=fetch_error,
                )
            elif payload and not payload.startswith("Web fetch failed:"):
                await self._record_source_health(host)
            if fetch_error:
                if fetch_error == "http_404_not_found":
                    await self._mark_existing_listing_unavailable(
                        str(item.get("url") or ""),
                        verification_status="expired_http_404",
                        evidence="The saved vacancy URL returned HTTP 404.",
                    )
                if fetch_error not in {
                    "domain_skipped_after_previous_failure", "domain_in_cooldown",
                    "duplicate_url_skipped", "domain_blocklisted", "ats_api_domain_blocklisted",
                }:
                    failed += 1
                    errors.append(f"{fetch_error}: {str(item.get('url') or '')[:250]}")
            if payload and not payload.startswith("Web fetch failed:"):
                fetched += 1
                successful_pages.append((item, payload))
        return successful_pages, fetched, failed, errors

    async def _mark_existing_listing_unavailable(
        self,
        raw_url: str,
        *,
        verification_status: str,
        evidence: str,
    ) -> bool:
        """Deactivate a saved vacancy only when its own URL gives explicit closure evidence."""
        try:
            canonical_url = canonicalize_url(raw_url)
        except (TypeError, ValueError):
            return False
        result = await self.session.execute(
            select(JobListing)
            .where(JobListing.canonical_url == canonical_url)
            .with_for_update()
        )
        listing = result.scalar_one_or_none()
        if listing is None:
            return False
        now = datetime.now(timezone.utc)
        listing.is_active = False
        listing.last_checked_at = now
        listing.verification_status = verification_status
        retained_evidence = dict(listing.extraction_evidence or {})
        retained_evidence["last_verification"] = {
            "status": verification_status,
            "checked_at": now.isoformat(),
            "evidence": (evidence or "")[:500],
        }
        listing.extraction_evidence = retained_evidence
        await self.session.flush()
        return True

    async def _record_funding_leads(
        self, results: list[dict[str, Any]], *, limit: int = 3,
    ) -> list[str]:
        """Retain public funding-announcement evidence and return company names to research."""
        companies: list[str] = []
        if limit <= 0:
            return companies
        now = datetime.now(timezone.utc)
        for item in results:
            raw_url = item.get("url")
            single = extract_funded_company(item)
            roundup = extract_roundup_companies(item) if not single else []
            if not isinstance(raw_url, str) or not (single or roundup):
                continue
            try:
                base_url = canonicalize_url(raw_url)
            except ValueError:
                continue
            for company in ([single] if single else roundup):
                source_url = base_url if single else f"{base_url}#{re.sub(r'[^a-z0-9]+', '-', company.casefold())}"
                if await self._record_one_funding_lead(
                    item, company, source_url, now=now, companies=companies,
                ) and len(companies) >= limit:
                    break
            if len(companies) >= limit:
                break
        if companies:
            await self.session.commit()
        return companies

    async def _record_one_funding_lead(
        self, item: dict[str, Any], company: str, source_url: str, *, now: datetime, companies: list[str],
    ) -> bool:
        """Persist one funding lead; returns True when the lead was kept."""
        # If the search provider supplies a date, reject funding articles older
        # than 90 days. Undated news remains a lead, never a verified vacancy.
        published = item.get("published_date")
        recency_status = "date_unverified"
        if isinstance(published, str) and published.strip():
            try:
                stamp = datetime.fromisoformat(published.replace("Z", "+00:00"))
                if stamp.tzinfo is None:
                    stamp = stamp.replace(tzinfo=timezone.utc)
                if stamp < now - timedelta(days=90):
                    return False
                recency_status = "within_90_days"
            except ValueError:
                pass
        existing_result = await self.session.execute(
            select(CompanySource).where(CompanySource.source_url == source_url)
        )
        source = existing_result.scalar_one_or_none()
        evidence = {
            "headline": str(item.get("title") or "")[:500],
            "snippet": str(item.get("snippet") or "")[:1500],
            "published_date": published if isinstance(published, str) else None,
            "recency_status": recency_status,
            "research_status": "funding_lead_not_vacancy",
        }
        if source is None:
            self.session.add(CompanySource(
                company_name=company, source_url=source_url,
                source_type="funding_announcement", evidence=evidence,
                relevance_score=0,
            ))
        else:
            source.company_name = company
            source.source_type = "funding_announcement"
            source.evidence = evidence
            source.last_verified_at = now
        if company.casefold() not in {value.casefold() for value in companies}:
            companies.append(company)
        return True

    async def _recent_funded_companies(self, *, days: int = 90, limit: int = 25) -> list[str]:
        """Companies from funding announcements seen in the last `days`, newest first."""
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        rows = (await self.session.execute(
            select(CompanySource.company_name)
            .where(CompanySource.source_type == "funding_announcement", CompanySource.last_verified_at >= cutoff)
            .order_by(CompanySource.last_verified_at.desc())
        )).scalars().all()
        return list(dict.fromkeys(name.strip() for name in rows if name and name.strip()))[:limit]

    async def _extract_candidate(
        self, item: dict[str, Any], payload: str, *, allow_llm: bool,
    ) -> tuple[dict[str, Any] | None, str]:
        deterministic = extract_job_fields(search_result=item, fetched_payload=payload)
        if deterministic is None:
            return None, "not_a_verified_vacancy"
        if not allow_llm or not self.settings.job_discovery_llm_enabled:
            return deterministic, "not_attempted"

        from app.job_assistant.extraction import parse_fetch_output
        parsed = parse_fetch_output(payload)
        if parsed is None:
            return deterministic, "invalid_fetch_envelope"

        outcome = await extract_with_local_ollama_detailed(
            provider=self._get_llm_provider(),
            model=self.settings.job_discovery_llm_model,
            source_text=parsed[2],
            search_title=str(item.get("title") or parsed[1]),
            timeout_seconds=self.settings.job_discovery_llm_timeout_seconds,
            context_tokens=self.settings.job_discovery_llm_context_tokens,
        )
        if outcome.fields is None:
            return deterministic, outcome.status
        extracted = extract_job_fields(
            search_result=item,
            fetched_payload=payload,
            llm_fields=outcome.fields,
        )
        return (extracted or deterministic), "success"

    async def _upsert_job(
        self, extracted: dict[str, Any], *, profile: CareerProfileData, profile_revision: int,
        discovery_run_id: uuid.UUID,
    ) -> tuple[str, str]:
        result = await self.session.execute(
            select(JobListing).where(or_(
                JobListing.canonical_url == extracted["canonical_url"],
                JobListing.identity_key == extracted["identity_key"],
            )).with_for_update()
        )
        record = result.scalar_one_or_none()
        now = datetime.now(timezone.utc)
        discovery_status = classify_discovery_status(
            is_new=record is None,
            was_active=record.is_active if record is not None else None,
        )
        outcome = "inserted"
        if record is None:
            record = JobListing(**extracted)
            self.session.add(record)
            await self.session.flush()
        else:
            outcome = "duplicate"
            record.last_seen_at = now
            record.last_checked_at = now
            record.is_active = True
            content_changed = record.content_hash != extracted["content_hash"]
            old_company = normalize_company_name(record.company)
            new_company = normalize_company_name(extracted.get("company"))
            suspicious_location = bool(
                record.location and re.search(
                    r"please review|job applicant|equal opportunity|medical coverage|benefits",
                    record.location,
                    flags=re.I,
                )
            )
            field_metadata_changed = any(
                extracted.get(key) is not None and getattr(record, key) != extracted[key]
                for key in ("title", "location", "employment_type", "work_arrangement")
            )
            metadata_changed = (
                old_company != record.company
                or (new_company is not None and new_company != old_company)
                or field_metadata_changed
                or (suspicious_location and not extracted.get("location"))
            )
            if content_changed or metadata_changed:
                for key in (
                    "title", "location", "employment_type", "work_arrangement",
                    "salary_text", "experience_required", "requisition_id", "posted_at",
                    "description", "required_skills", "extraction_evidence", "content_hash",
                    "extraction_confidence", "verification_status", "source_type",
                ):
                    value = extracted[key]
                    if content_changed or value is not None:
                        setattr(record, key, value)
                if new_company is not None:
                    record.company = new_company
                elif old_company is None:
                    # Remove legacy garbage values (e.g. benefits/disclaimer fragments).
                    record.company = None
                if suspicious_location and not extracted.get("location"):
                    record.location = None
                new_identity = extracted["identity_key"]
                if new_identity != record.identity_key:
                    identity_owner = await self.session.execute(
                        select(JobListing.id).where(
                            JobListing.identity_key == new_identity,
                            JobListing.id != record.id,
                        ).limit(1)
                    )
                    if identity_owner.scalar_one_or_none() is None:
                        record.identity_key = new_identity
                outcome = "updated"

        match_data = calculate_job_match(
            profile.model_dump(mode="json"),
            {"title": record.title, "location": record.location, "description": record.description,
             "required_skills": record.required_skills, "experience_required": record.experience_required,
             "company": record.company, "salary_text": record.salary_text,
             "work_arrangement": record.work_arrangement, "employment_type": record.employment_type},
            profile_revision=profile_revision,
        )
        match_result = await self.session.execute(select(JobMatch).where(
            JobMatch.job_id == record.id,
            JobMatch.profile_revision == profile_revision,
        ).with_for_update())
        match_record = match_result.scalar_one_or_none()
        if match_record is None:
            self.session.add(JobMatch(job_id=record.id, **match_data))
        else:
            for key, value in match_data.items():
                setattr(match_record, key, value)
        association = pg_insert(JobDiscoveryRunJob).values(
            run_id=discovery_run_id,
            job_id=record.id,
            discovery_status=discovery_status,
            seen_at=now,
        )
        association = association.on_conflict_do_update(
            index_elements=[JobDiscoveryRunJob.run_id, JobDiscoveryRunJob.job_id],
            set_={"seen_at": now},
        )
        await self.session.execute(association)
        await self.session.flush()
        return outcome, discovery_status

    async def _refresh_profile_matches(
        self, *, profile: CareerProfileData, profile_revision: int,
    ) -> int:
        """Re-score every saved listing after matching rules or the profile change."""
        listings_result = await self.session.execute(
            select(JobListing).where(JobListing.is_active.is_(True))
        )
        listings = list(listings_result.scalars().all())
        matches_result = await self.session.execute(
            select(JobMatch).where(JobMatch.profile_revision == profile_revision)
        )
        matches = {match.job_id: match for match in matches_result.scalars().all()}
        for listing in listings:
            match_data = calculate_job_match(
                profile.model_dump(mode="json"),
                {
                    "title": listing.title,
                    "location": listing.location,
                    "company": listing.company,
                    "description": listing.description,
                    "salary_text": listing.salary_text,
                    "work_arrangement": listing.work_arrangement,
                    "employment_type": listing.employment_type,
                    "required_skills": listing.required_skills or [],
                    "experience_required": listing.experience_required,
                },
                profile_revision=profile_revision,
            )
            existing = matches.get(listing.id)
            if existing is None:
                self.session.add(JobMatch(job_id=listing.id, **match_data))
            else:
                for key, value in match_data.items():
                    setattr(existing, key, value)
        await self.session.flush()
        return len(listings)

    async def _research_hr_contacts(
        self, *, profile_revision: int, errors: list[str],
    ) -> int:
        """Research only public recruiting information for strong/possible matches."""
        if not self.settings.job_discovery_hr_research_enabled or self.settings.job_discovery_hr_company_limit == 0:
            return 0
        rows = await self.session.execute(
            select(JobListing, JobMatch)
            .join(JobMatch, JobMatch.job_id == JobListing.id)
            .where(
                JobMatch.profile_revision == profile_revision,
                JobMatch.category.in_(["strong_match", "possible_match"]),
                JobListing.company.is_not(None),
            )
            .order_by(JobMatch.score.desc(), JobListing.discovered_at.desc())
            .limit(self.settings.job_discovery_hr_company_limit * 3)
        )
        companies: dict[str, tuple[str, int]] = {}
        for listing, match in rows.all():
            company = normalize_company_name(listing.company)
            if company:
                key = company.casefold()
                if key not in companies:
                    companies[key] = (company, match.score)
            if len(companies) >= self.settings.job_discovery_hr_company_limit:
                break

        researched = 0
        for company, score in companies.values():
            query = f'"{company}" (recruiter OR "talent acquisition" OR "people team" OR careers contact)'
            try:
                results = await self._search(query)
            except Exception as exc:
                errors.append(f"HR research failed for {company}: {type(exc).__name__}.")
                continue
            pages = 0
            for item in results:
                if pages >= self.settings.job_discovery_hr_pages_per_company:
                    break
                url = item.get("url")
                if not isinstance(url, str):
                    continue
                if "linkedin.com/in/" in url.casefold():
                    # Do not scrape individual profiles or gated personal pages.
                    continue
                try:
                    canonical_url = canonicalize_url(url)
                except ValueError:
                    continue
                if looks_like_search_or_category_url(canonical_url):
                    continue
                source_host = (urlsplit(canonical_url).hostname or "").casefold()
                if source_host in getattr(self, "_blocked_domains", set()):
                    continue
                result_text = " ".join(
                    str(item.get(key) or "") for key in ("title", "snippet")
                )
                company_pattern = rf"(?<![A-Za-z0-9]){re.escape(company)}(?![A-Za-z0-9])"
                if not re.search(company_pattern, result_text, flags=re.I):
                    continue
                if not re.search(
                    r"recruit|talent acquisition|people team|human resources|\bhr\b|careers|jobs contact",
                    result_text,
                    flags=re.I,
                ):
                    continue
                source = await self.session.execute(
                    select(CompanySource).where(CompanySource.source_url == canonical_url)
                )
                source_row = source.scalar_one_or_none()
                evidence_snippet = str(item.get("snippet") or "")[:1500]
                if source_row is None:
                    source_row = CompanySource(
                        company_name=company, source_url=canonical_url,
                        source_type="public_recruiting_source",
                        evidence={"search_title": str(item.get("title") or "")[:500], "snippet": evidence_snippet},
                        relevance_score=score,
                    )
                    self.session.add(source_row)
                else:
                    source_row.company_name = company
                    source_row.last_verified_at = datetime.now(timezone.utc)
                    source_row.relevance_score = max(source_row.relevance_score, score)
                pages += 1
                if self.settings.job_discovery_hr_pages_per_company <= 0:
                    continue
                _, fetch_tool = self._get_tools()
                try:
                    page = await asyncio.wait_for(fetch_tool.ainvoke({"url": url}), timeout=20)
                except Exception:
                    continue
                if isinstance(page, str) and page.startswith("Web fetch failed:"):
                    detail = page.partition(":")[2].strip()
                    denied_status = self._denial_status(detail)
                    if denied_status:
                        denied_host, denied_url = self._denial_host(detail, source_host)
                        await self._record_access_denial(denied_host, denied_status, denied_url or url, detail)
                    continue
                if not isinstance(page, str):
                    continue
                from app.job_assistant.extraction import parse_fetch_output
                parsed = parse_fetch_output(page)
                if parsed is None:
                    continue
                page_text = parsed[2][:8000]
                recruiter_lines = [line.strip() for line in page_text.splitlines()
                                   if re.search(r"recruit|talent|human resources|\bhr\b|people team|careers|jobs contact|contact", line, re.I)]
                recruiter_context = "\n".join(recruiter_lines)
                email_matches = [email for email in EMAIL_RE.findall(recruiter_context)
                                 if email.rsplit("@", 1)[-1].casefold() not in PERSONAL_EMAIL_DOMAINS]
                name_match = NAME_ROLE_RE.search(page_text)
                linkedin_match = re.search(r"https?://(?:www\.)?linkedin\.com/in/[A-Za-z0-9%_-]+", page_text)
                for email in list(dict.fromkeys(email_matches))[:5]:
                    existing = await self.session.execute(select(RecruiterContact).where(
                        RecruiterContact.company_name == company,
                        RecruiterContact.email == email,
                    ))
                    contact = existing.scalar_one_or_none()
                    evidence = next((line.strip() for line in page_text.splitlines() if email.casefold() in line.casefold()), email)
                    if contact is None:
                        self.session.add(RecruiterContact(
                            company_name=company,
                            full_name=name_match.group(1) if name_match else None,
                            job_title=name_match.group(2) if name_match else None,
                            email=email,
                            profile_url=linkedin_match.group(0) if linkedin_match else None,
                            source_url=parsed[0],
                            evidence_text=evidence[:1000],
                            confidence=85 if name_match else 65,
                        ))
                    else:
                        contact.last_verified_at = datetime.now(timezone.utc)
                        contact.source_url = parsed[0]
                        contact.evidence_text = evidence[:1000]
                if name_match and not email_matches:
                    existing = await self.session.execute(select(RecruiterContact).where(
                        RecruiterContact.company_name == company,
                        RecruiterContact.full_name == name_match.group(1),
                        RecruiterContact.source_url == parsed[0],
                    ))
                    if existing.scalar_one_or_none() is None:
                        evidence = name_match.group(0)
                        self.session.add(RecruiterContact(
                            company_name=company, full_name=name_match.group(1),
                            job_title=name_match.group(2), profile_url=linkedin_match.group(0) if linkedin_match else None,
                            source_url=parsed[0], evidence_text=evidence[:1000], confidence=60,
                        ))
            researched += 1
            await self.session.commit()
        return researched

    async def _feed_provider_is_due(self, provider: str) -> bool:
        state = await self.session.get(JobFeedSyncState, provider)
        if state is None or state.next_allowed_at is None:
            return True
        next_allowed = state.next_allowed_at
        if next_allowed.tzinfo is None:
            next_allowed = next_allowed.replace(tzinfo=timezone.utc)
        return next_allowed <= datetime.now(timezone.utc)

    async def _record_feed_provider_success(self, provider: str, interval_hours: int) -> None:
        now = datetime.now(timezone.utc)
        state = await self.session.get(JobFeedSyncState, provider)
        if state is None:
            state = JobFeedSyncState(provider=provider)
            self.session.add(state)
        state.last_success_at = now
        state.next_allowed_at = now + timedelta(hours=interval_hours)
        state.last_error = None
        await self.session.flush()

    async def run(
        self, *, max_candidates: int = 150, max_jobs: int | None = None,
        trigger: str = "manual",
    ) -> JobDiscoveryRun:
        # max_jobs remains as a compatibility alias for older clients/tasks.
        if max_jobs is not None:
            max_candidates = max_jobs
        if not 1 <= max_candidates <= 200:
            raise ValueError("max_candidates must be between 1 and 200.")

        self._failed_domains.clear()
        self._domain_locks.clear()
        self._attempted_urls.clear()
        self._blocked_domains.clear()
        self._blocklist_lock = asyncio.Lock()
        self._persisted_cooldowns.clear()
        run = JobDiscoveryRun(trigger=trigger, status="running", queries=[])
        self.session.add(run)
        await self.session.commit()
        await self.session.refresh(run)
        run_id = run.id

        searched_count = fetched_count = inserted_count = updated_count = 0
        duplicate_count = rejected_count = candidate_count = fetch_failed_count = 0
        llm_processed_count = hr_researched_count = rediscovered_count = 0
        llm_attempted_count = 0
        llm_circuit_breaker = ConsecutiveTimeoutCircuitBreaker(
            self.settings.job_discovery_llm_timeout_circuit_breaker_threshold
        )
        llm_failures: dict[str, int] = {}
        errors: list[str] = []
        try:
            profile_row = await self.session.get(CareerProfile, PROFILE_ID)
            if profile_row is None or profile_row.revision < 1:
                raise CareerProfileRequiredError("Save your verified career profile before running job discovery.")
            profile = CareerProfileData.model_validate(profile_row.profile_data)
            await self._load_blocked_domains()
            await self._load_persisted_cooldowns()
            if not (profile.preferences.preferred_titles or profile.professional_headline or profile.skills):
                raise CareerProfileRequiredError("Add preferred job titles, a professional headline or skills before searching.")

            queries = self._build_queries(profile)[:self.settings.job_discovery_max_search_queries]
            run.queries = queries
            await self.session.commit()
            if not queries:
                raise CareerProfileRequiredError("Add at least one preferred role or professional skill before searching.")

            # Funding headlines are researched separately from vacancy results. A
            # funding article never enters job_listings; it only creates a company lead.
            funding_query_candidates = [
                query for query in queries
                if any(term in query.casefold() for term in ("raised funding", "startup funding", "venture funding"))
            ]
            funding_queries = funding_query_candidates if self.settings.job_discovery_funding_research_enabled else []
            vacancy_queries = [query for query in queries if query not in funding_query_candidates]
            candidates, search_errors, searched_count = await self._search_many(vacancy_queries)
            errors.extend(search_errors)
            funding_results, funding_errors, funding_searched = await self._search_many(funding_queries, categories="news")
            errors.extend(funding_errors)
            searched_count += funding_searched

            funded_companies = await self._record_funding_leads(funding_results, limit=self.settings.job_discovery_funding_company_limit)
            lead_role = (profile.preferences.preferred_titles or [profile.professional_headline or "software engineer"])[0]
            followup_queries = [
                f'"{company}" (careers OR jobs OR hiring) ("{lead_role}" OR engineer)'
                for company in funded_companies[:self.settings.job_discovery_funding_company_limit]
            ]
            followup_queries = followup_queries[:max(0, self.settings.job_discovery_max_search_queries - len(queries))]
            funded_job_results: list[dict[str, Any]] = []
            if followup_queries:
                run.queries = queries + followup_queries
                await self.session.commit()
                funded_job_results, funded_errors, funded_searched = await self._search_many(followup_queries)
                errors.extend(funded_errors)
                searched_count += funded_searched

            provider_intervals = {
                "Jobicy": self.settings.job_discovery_jobicy_poll_interval_hours,
                "Remotive": self.settings.job_discovery_remotive_poll_interval_hours,
            }
            provider_flags = {
                "Jobicy": self.settings.job_discovery_jobicy_enabled,
                "Remotive": self.settings.job_discovery_remotive_enabled,
            }
            due_providers = set()
            if self.settings.job_discovery_public_feeds_enabled:
                for provider, is_enabled in provider_flags.items():
                    if is_enabled and await self._feed_provider_is_due(provider):
                        due_providers.add(provider)
            feed_candidates, feed_errors, provider_status = await fetch_public_job_feeds(
                profile,
                enabled=self.settings.job_discovery_public_feeds_enabled,
                blocked_domains=self._blocked_domains,
                on_access_denied=self._record_access_denial,
                provider_enabled=due_providers,
                provider_limits={
                    "Jobicy": self.settings.job_discovery_jobicy_max_jobs,
                    "Remotive": self.settings.job_discovery_remotive_max_jobs,
                },
                return_provider_status=True,
            )
            errors.extend(feed_errors)
            for provider, succeeded in provider_status.items():
                if succeeded and provider in due_providers:
                    await self._record_feed_provider_success(
                        provider, provider_intervals[provider],
                    )
            await self.session.commit()

            ats_candidates: list[dict[str, Any]] = []
            if self.settings.job_discovery_ats_boards_enabled and self.settings.job_discovery_ats_max_candidates > 0:
                try:
                    known_rows = (await self.session.execute(select(JobListing.canonical_url))).scalars().all()
                    known_boards = {b for b in (board_from_url(u) for u in known_rows) if b}
                    funded = list(dict.fromkeys([*funded_companies, *await self._recent_funded_companies()]))
                    known_boards |= await probe_company_boards(funded, blocked_domains=self._blocked_domains)
                    ats_candidates, ats_errors, boards_scanned = await fetch_ats_board_candidates(
                        preferred_titles=list(profile.preferences.preferred_titles or [profile.professional_headline or "software engineer"]),
                        preferred_locations=list(profile.preferences.preferred_locations or []),
                        extra_boards=known_boards,
                        known_urls=set(known_rows),
                        blocked_domains=self._blocked_domains,
                        max_candidates=self.settings.job_discovery_ats_max_candidates,
                    )
                    errors.extend(ats_errors[:5])
                    searched_count += boards_scanned
                except Exception:
                    logger.exception("ATS board sweep failed")
                    errors.append("ATS board sweep failed; see server logs.")
            # Fetch a small number of supported aggregator listing pages first, expand
            # them into individual vacancy URLs, then send only detail pages to extraction.
            ordered_candidates = funded_job_results + feed_candidates + ats_candidates + candidates
            unique_candidates: dict[str, dict[str, Any]] = {}
            for item in ordered_candidates:
                raw_url = item.get("url")
                if not isinstance(raw_url, str):
                    continue
                try:
                    canonical_url = canonicalize_url(raw_url)
                except ValueError:
                    continue
                unique_candidates.setdefault(canonical_url, item)

            all_candidates = list(unique_candidates.values())
            listing_seeds = [
                item for item in all_candidates
                if is_job_board_listing_url(str(item.get("url") or ""))
            ][:8]
            direct_candidates = [
                item for item in all_candidates
                if not is_job_board_listing_url(str(item.get("url") or ""))
            ]

            listing_pages, listing_fetched, listing_failed, listing_errors = await self._fetch_candidates(
                listing_seeds,
            )
            errors.extend(listing_errors)
            expanded_candidates = build_job_board_candidates_from_listing_pages(
                listing_pages,
                max_candidates=max_candidates,
            )

            ordered_job_candidates = funded_job_results + feed_candidates + ats_candidates + expanded_candidates + direct_candidates
            unique_job_candidates: dict[str, dict[str, Any]] = {}
            for item in ordered_job_candidates:
                raw_url = item.get("url")
                if not isinstance(raw_url, str):
                    continue
                try:
                    canonical_url = canonicalize_url(raw_url)
                except ValueError:
                    continue
                unique_job_candidates.setdefault(canonical_url, item)
            candidates = list(unique_job_candidates.values())[:max_candidates]
            candidate_count = len(candidates)

            successful_pages, detail_fetched, detail_failed, detail_errors = await self._fetch_candidates(
                candidates,
            )
            # fetched_count includes listing pages as well as individual vacancy pages;
            # candidate_count deliberately counts individual vacancy URLs only.
            fetched_count = listing_fetched + detail_fetched
            fetch_failed_count = listing_failed + detail_failed
            errors.extend(detail_errors)

            llm_budget = (
                self.settings.job_discovery_llm_max_pages
                if self.settings.job_discovery_llm_enabled else 0
            )
            for item, payload in successful_pages:
                allow_llm = llm_attempted_count < llm_budget and not llm_circuit_breaker.is_open
                try:
                    extracted, llm_status = await self._extract_candidate(
                        item, payload, allow_llm=allow_llm,
                    )
                    if allow_llm and llm_status not in {
                        "not_a_verified_vacancy", "invalid_fetch_envelope",
                    }:
                        llm_attempted_count += 1
                        if llm_status == "success":
                            llm_processed_count += 1
                        else:
                            llm_failures[llm_status] = llm_failures.get(llm_status, 0) + 1
                        llm_circuit_breaker.record(llm_status)
                except Exception as exc:
                    logger.exception("Job extraction failed")
                    if allow_llm:
                        llm_attempted_count += 1
                        llm_failures["unexpected_error"] = llm_failures.get("unexpected_error", 0) + 1
                        llm_circuit_breaker.record("unexpected_error")
                    extracted = None
                if extracted is None:
                    expired_marker = detect_expired_marker(payload)
                    if expired_marker:
                        await self._mark_existing_listing_unavailable(
                            str(item.get("url") or ""),
                            verification_status="expired_page_marker",
                            evidence=expired_marker,
                        )
                    rejected_count += 1
                    continue
                excluded = {item.casefold().strip() for item in profile.preferences.excluded_companies}
                if extracted.get("company") and extracted["company"].casefold().strip() in excluded:
                    rejected_count += 1
                    continue
                try:
                    outcome, discovery_status = await self._upsert_job(
                        extracted,
                        profile=profile,
                        profile_revision=profile_row.revision,
                        discovery_run_id=run_id,
                    )
                    await self.session.commit()
                    if discovery_status == "rediscovered":
                        rediscovered_count += 1
                    if outcome == "inserted":
                        inserted_count += 1
                    elif outcome == "updated":
                        updated_count += 1
                    else:
                        duplicate_count += 1
                except IntegrityError:
                    await self.session.rollback()
                    duplicate = await self.session.execute(select(JobListing.id).where(or_(
                        JobListing.canonical_url == extracted["canonical_url"],
                        JobListing.identity_key == extracted["identity_key"],
                    )).limit(1))
                    if duplicate.scalar_one_or_none() is not None:
                        duplicate_count += 1
                        await self.session.commit()
                    else:
                        errors.append("A job could not be saved because of a database conflict.")
                        await self.session.rollback()
                except Exception:
                    await self.session.rollback()
                    logger.exception("Failed to persist a discovered job.")
                    errors.append("A discovered job could not be saved; see server logs.")

            await self._refresh_profile_matches(
                profile=profile,
                profile_revision=profile_row.revision,
            )

            if llm_circuit_breaker.is_open:
                errors.append(
                    "Local Ollama extraction circuit breaker: opened after "
                    f"{llm_circuit_breaker.threshold} consecutive timeouts; "
                    "remaining LLM attempts skipped for this run."
                )

            if llm_attempted_count and llm_failures:
                failure_summary = ", ".join(
                    f"{status}={count}" for status, count in sorted(llm_failures.items())
                )
                errors.append(
                    f"Local Ollama extraction: attempted={llm_attempted_count}, "
                    f"succeeded={llm_processed_count}, failed={sum(llm_failures.values())}; "
                    f"failure_types={failure_summary}; model={self.settings.job_discovery_llm_model}."
                )
            elif (
                successful_pages
                and not llm_attempted_count
                and self.settings.job_discovery_llm_enabled
                and self.settings.job_discovery_llm_max_pages > 0
            ):
                errors.append(
                    "Local Ollama extraction was enabled, but no fetched page passed vacancy validation for the LLM stage."
                )
            elif self.settings.job_discovery_llm_enabled and self.settings.job_discovery_llm_max_pages == 0:
                errors.append("Local Ollama extraction is enabled but its per-run page budget is zero.")

            try:
                hr_researched_count = await self._research_hr_contacts(
                    profile_revision=profile_row.revision, errors=errors,
                )
            except Exception:
                await self.session.rollback()
                logger.exception("Public HR contact research failed")
                errors.append("Public HR contact research failed; job discovery results were retained.")

            run = await self.session.get(JobDiscoveryRun, run_id)
            run.searched_count = searched_count
            run.fetched_count = fetched_count
            run.inserted_count = inserted_count
            run.updated_count = updated_count
            run.duplicate_count = duplicate_count
            run.rejected_count = rejected_count
            run.candidate_count = candidate_count
            run.fetch_failed_count = fetch_failed_count
            run.llm_processed_count = llm_processed_count
            run.hr_researched_count = hr_researched_count
            run.rediscovered_count = rediscovered_count
            run.errors = errors[:100]
            saved = inserted_count + updated_count + duplicate_count
            # Optional enrichment stages (LLM-assisted extraction and recruiter
            # research) may fail without making vacancy discovery incomplete:
            # deterministic extraction remains the fallback and HR research is
            # supplementary. Keep their details in run.errors for visibility.
            optional_warning_prefixes = (
                "Local Ollama extraction:",
                "Local Ollama extraction circuit breaker:",
                "Local Ollama extraction was enabled,",
                "HR research failed for ",
                "Public HR contact research failed",
            )
            has_core_errors = any(
                not str(error).startswith(optional_warning_prefixes)
                for error in errors
            )
            run.status = "partial" if has_core_errors and saved else ("failed" if has_core_errors and not saved else "completed")
            run.finished_at = datetime.now(timezone.utc)
            await self.session.commit()
            await self.session.refresh(run)
            return run

        except CareerProfileRequiredError as exc:
            await self.session.rollback()
            run = await self.session.get(JobDiscoveryRun, run_id)
            run.status = "failed"
            run.errors = [str(exc)]
            run.finished_at = datetime.now(timezone.utc)
            await self.session.commit()
            await self.session.refresh(run)
            return run
        except Exception:
            await self.session.rollback()
            run = await self.session.get(JobDiscoveryRun, run_id)
            if run is not None:
                run.status = "failed"
                run.errors = ["Discovery failed unexpectedly. Check server logs for details."]
                run.finished_at = datetime.now(timezone.utc)
                await self.session.commit()
                await self.session.refresh(run)
            logger.exception("Job discovery run failed.")
            if run is None:
                raise
            return run
