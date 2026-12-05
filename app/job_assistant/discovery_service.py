from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.db.models.career_profile import CareerProfile
from app.db.models.job_listing import JobDiscoveryRun, JobListing, JobMatch
from app.db.models.job_research import CompanySource, RecruiterContact
from app.job_assistant.ats import fetch_public_ats_posting, looks_like_search_or_category_url
from app.job_assistant.extraction import extract_job_fields, normalize_company_name
from app.job_assistant.llm_extraction import extract_with_local_ollama_detailed
from app.job_assistant.matching import calculate_job_match
from app.job_assistant.normalization import canonicalize_url
from app.job_assistant.query_planner import build_job_search_queries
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

    async def _search(self, query: str) -> list[dict[str, Any]]:
        search_tool, _ = self._get_tools()
        response = await search_tool.ainvoke({
            "query": query,
            "categories": "general",
            "max_results": min(10, self.settings.job_discovery_results_per_query),
        })
        try:
            payload = json.loads(response) if isinstance(response, str) else response
        except (TypeError, ValueError) as exc:
            raise RuntimeError("SearXNG returned an invalid search response.") from exc
        results = payload.get("results", []) if isinstance(payload, dict) else []
        return [item for item in results if isinstance(item, dict)]

    async def _search_many(self, queries: list[str]) -> tuple[list[dict[str, Any]], list[str], int]:
        semaphore = asyncio.Semaphore(self.settings.job_discovery_search_concurrency)

        async def one(query: str):
            async with semaphore:
                try:
                    return query, await self._search(query), None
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
                combined.setdefault(normalized_url, item)
        return list(combined.values()), errors, raw_result_count

    async def _fetch_candidate(
        self, item: dict[str, Any], semaphore: asyncio.Semaphore,
    ) -> tuple[dict[str, Any], str | None, str | None]:
        _, fetch_tool = self._get_tools()
        url = item.get("url")
        if not isinstance(url, str) or not url.startswith(("http://", "https://")):
            return item, None, "invalid_url"
        async with semaphore:
            try:
                payload = await asyncio.wait_for(fetch_public_ats_posting(url), timeout=15)
                if payload is None:
                    payload = await asyncio.wait_for(fetch_tool.ainvoke({"url": url}), timeout=25)
            except asyncio.TimeoutError:
                return item, None, "timeout"
            except Exception as exc:
                logger.info("Job source fetch failed for %s: %s", url, type(exc).__name__)
                return item, None, f"network_error:{type(exc).__name__}"
        if not isinstance(payload, str):
            return item, None, "invalid_fetch_response"
        if payload.startswith("Web fetch failed:"):
            detail = payload.partition(":")[2].strip()
            if detail.startswith("HTTP 403"):
                return item, payload, "http_403_access_restricted"
            if detail.startswith("HTTP 404"):
                return item, payload, "http_404_not_found"
            if detail.startswith("HTTP 429"):
                return item, payload, "http_429_rate_limited"
            if "timed out" in detail.casefold():
                return item, payload, "timeout"
            if "unsupported content type" in detail.casefold():
                return item, payload, "unsupported_content_type"
            return item, payload, f"fetch_error:{detail[:120]}"
        return item, payload, None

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
    ) -> str:
        result = await self.session.execute(
            select(JobListing).where(or_(
                JobListing.canonical_url == extracted["canonical_url"],
                JobListing.identity_key == extracted["identity_key"],
            )).with_for_update()
        )
        record = result.scalar_one_or_none()
        now = datetime.now(timezone.utc)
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
             "required_skills": record.required_skills, "experience_required": record.experience_required},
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
        await self.session.flush()
        return outcome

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
                    "description": listing.description,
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
                if not isinstance(page, str) or page.startswith("Web fetch failed:"):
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

    async def run(
        self, *, max_candidates: int = 100, max_jobs: int | None = None,
        trigger: str = "manual",
    ) -> JobDiscoveryRun:
        # max_jobs remains as a compatibility alias for older clients/tasks.
        if max_jobs is not None:
            max_candidates = max_jobs
        if not 1 <= max_candidates <= 100:
            raise ValueError("max_candidates must be between 1 and 100.")

        run = JobDiscoveryRun(trigger=trigger, status="running", queries=[])
        self.session.add(run)
        await self.session.commit()
        await self.session.refresh(run)
        run_id = run.id

        searched_count = fetched_count = inserted_count = updated_count = 0
        duplicate_count = rejected_count = candidate_count = fetch_failed_count = 0
        llm_processed_count = hr_researched_count = 0
        llm_attempted_count = 0
        llm_failures: dict[str, int] = {}
        errors: list[str] = []
        try:
            profile_row = await self.session.get(CareerProfile, PROFILE_ID)
            if profile_row is None or profile_row.revision < 1:
                raise CareerProfileRequiredError("Save your verified career profile before running job discovery.")
            profile = CareerProfileData.model_validate(profile_row.profile_data)
            if not (profile.preferences.preferred_titles or profile.professional_headline or profile.skills):
                raise CareerProfileRequiredError("Add preferred job titles, a professional headline or skills before searching.")

            queries = self._build_queries(profile)
            run.queries = queries
            await self.session.commit()
            if not queries:
                raise CareerProfileRequiredError("Add at least one preferred role or professional skill before searching.")

            candidates, search_errors, searched_count = await self._search_many(queries)
            errors.extend(search_errors)
            candidates = candidates[:max_candidates]
            candidate_count = len(candidates)

            fetch_semaphore = asyncio.Semaphore(self.settings.job_discovery_fetch_concurrency)
            fetch_results = await asyncio.gather(
                *(self._fetch_candidate(item, fetch_semaphore) for item in candidates),
                return_exceptions=True,
            )
            successful_pages: list[tuple[dict[str, Any], str]] = []
            for result in fetch_results:
                if isinstance(result, BaseException):
                    fetch_failed_count += 1
                    errors.append(f"Fetch worker failed: {type(result).__name__}.")
                    continue
                item, payload, fetch_error = result
                if fetch_error:
                    fetch_failed_count += 1
                    errors.append(f"{fetch_error}: {str(item.get('url') or '')[:250]}")
                if payload and not payload.startswith("Web fetch failed:"):
                    fetched_count += 1
                    successful_pages.append((item, payload))

            llm_budget = (
                self.settings.job_discovery_llm_max_pages
                if self.settings.job_discovery_llm_enabled else 0
            )
            for item, payload in successful_pages:
                allow_llm = llm_attempted_count < llm_budget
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
                except Exception as exc:
                    logger.exception("Job extraction failed")
                    if allow_llm:
                        llm_attempted_count += 1
                        llm_failures["unexpected_error"] = llm_failures.get("unexpected_error", 0) + 1
                    extracted = None
                if extracted is None:
                    rejected_count += 1
                    continue
                excluded = {item.casefold().strip() for item in profile.preferences.excluded_companies}
                if extracted.get("company") and extracted["company"].casefold().strip() in excluded:
                    rejected_count += 1
                    continue
                try:
                    outcome = await self._upsert_job(
                        extracted, profile=profile, profile_revision=profile_row.revision,
                    )
                    await self.session.commit()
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
            run.errors = errors[:100]
            saved = inserted_count + updated_count + duplicate_count
            run.status = "partial" if errors and saved else ("failed" if errors and not saved else "completed")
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
