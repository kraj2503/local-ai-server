from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.db.models.career_profile import CareerProfile
from app.db.models.job_listing import JobDiscoveryRun, JobListing, JobMatch
from app.job_assistant.extraction import extract_job_fields
from app.job_assistant.matching import calculate_job_match
from app.job_assistant.normalization import canonicalize_url
from app.schemas.career_profile import CareerProfileData

logger = logging.getLogger(__name__)
PROFILE_ID = 1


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
    ):
        self.session = session
        self.settings = settings or get_settings()
        self.search_tool = search_tool
        self.fetch_tool = fetch_tool

    def _build_queries(self, profile: CareerProfileData) -> list[str]:
        preferences = profile.preferences
        titles = preferences.preferred_titles[:5]
        if not titles and profile.professional_headline:
            titles = [profile.professional_headline]
        if not titles:
            titles = profile.skills[:3]
        locations = preferences.preferred_locations[:2]
        if not locations and profile.personal.current_location:
            locations = [profile.personal.current_location]
        if not locations:
            locations = ["India"]

        queries: list[str] = []
        for index, title in enumerate(titles[:5]):
            location = locations[index % len(locations)]
            query = f'"{title}" jobs {location} careers'
            if query not in queries:
                queries.append(query[:500])
        return queries

    def _get_tools(self):
        # Construct the existing project tools lazily. This preserves startup
        # behavior and reuses their current timeouts, SSRF protections and parsing.
        if self.search_tool is None:
            from app.tools.web_search import build_web_search_tool

            self.search_tool = build_web_search_tool(self.settings.searxng_base_url)
        if self.fetch_tool is None:
            from app.tools.web_fetch import build_web_fetch_tool

            self.fetch_tool = build_web_fetch_tool()
        return self.search_tool, self.fetch_tool

    async def _search(self, query: str) -> list[dict[str, Any]]:
        search_tool, _ = self._get_tools()
        response = await search_tool.ainvoke(
            {
                "query": query,
                "categories": "general",
                "max_results": min(10, self.settings.job_discovery_results_per_query),
            }
        )
        try:
            payload = json.loads(response) if isinstance(response, str) else response
        except (TypeError, ValueError) as exc:
            raise RuntimeError("SearXNG returned an invalid search response.") from exc
        results = payload.get("results", []) if isinstance(payload, dict) else []
        return [item for item in results if isinstance(item, dict)]

    async def _fetch_candidate(
        self,
        item: dict[str, Any],
        semaphore: asyncio.Semaphore,
    ) -> tuple[dict[str, Any], str | None, str | None]:
        _, fetch_tool = self._get_tools()
        url = item.get("url")
        if not isinstance(url, str) or not url.startswith(("http://", "https://")):
            return item, None, "Search result had no valid HTTP URL."
        async with semaphore:
            try:
                payload = await asyncio.wait_for(
                    fetch_tool.ainvoke({"url": url}), timeout=25
                )
            except asyncio.TimeoutError:
                return item, None, f"Fetch timed out: {url[:300]}"
            except Exception as exc:
                logger.info("Job source fetch failed for %s: %s", url, type(exc).__name__)
                return item, None, f"Fetch failed for {url[:300]} ({type(exc).__name__})."
        if not isinstance(payload, str) or payload.startswith("Web fetch failed:"):
            return item, payload if isinstance(payload, str) else None, f"Could not retrieve source: {url[:300]}"
        return item, payload, None

    async def _upsert_job(
        self,
        extracted: dict[str, Any],
        *,
        profile: CareerProfileData,
        profile_revision: int,
    ) -> str:
        result = await self.session.execute(
            select(JobListing).where(
                or_(
                    JobListing.canonical_url == extracted["canonical_url"],
                    JobListing.identity_key == extracted["identity_key"],
                )
            ).with_for_update()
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
            if record.content_hash != extracted["content_hash"]:
                # Keep the original discovery timestamp but refresh the current
                # description and evidence if the page has materially changed.
                for key in (
                    "title", "company", "location", "employment_type",
                    "work_arrangement", "salary_text", "experience_required",
                    "requisition_id", "posted_at", "description", "required_skills",
                    "extraction_evidence", "content_hash",
                ):
                    setattr(record, key, extracted[key])
                outcome = "updated"

        match_data = calculate_job_match(
            profile.model_dump(mode="json"),
            {
                "title": record.title,
                "location": record.location,
                "description": record.description,
                "required_skills": record.required_skills,
                "experience_required": record.experience_required,
            },
            profile_revision=profile_revision,
        )
        match_result = await self.session.execute(
            select(JobMatch).where(
                JobMatch.job_id == record.id,
                JobMatch.profile_revision == profile_revision,
            ).with_for_update()
        )
        match_record = match_result.scalar_one_or_none()
        if match_record is None:
            match_record = JobMatch(job_id=record.id, **match_data)
            self.session.add(match_record)
        else:
            for key, value in match_data.items():
                setattr(match_record, key, value)
        await self.session.flush()
        return outcome

    async def run(self, *, max_jobs: int = 12, trigger: str = "manual") -> JobDiscoveryRun:
        if not 1 <= max_jobs <= 30:
            raise ValueError("max_jobs must be between 1 and 30.")

        run = JobDiscoveryRun(trigger=trigger, status="running", queries=[])
        self.session.add(run)
        await self.session.commit()
        await self.session.refresh(run)
        run_id = run.id

        searched_count = 0
        fetched_count = 0
        inserted_count = 0
        updated_count = 0
        duplicate_count = 0
        rejected_count = 0
        errors: list[str] = []
        try:
            profile_row = await self.session.get(CareerProfile, PROFILE_ID)
            if profile_row is None or profile_row.revision < 1:
                raise CareerProfileRequiredError(
                    "Save your verified career profile before running job discovery."
                )
            profile = CareerProfileData.model_validate(profile_row.profile_data)
            if not (
                profile.preferences.preferred_titles
                or profile.professional_headline
                or profile.skills
            ):
                raise CareerProfileRequiredError(
                    "Add preferred job titles, a professional headline or skills before searching."
                )

            queries = self._build_queries(profile)
            run.queries = queries
            await self.session.commit()
            if not queries:
                raise CareerProfileRequiredError(
                    "Add at least one preferred role or professional skill to your profile."
                )

            search_results: dict[str, dict[str, Any]] = {}
            for query in queries:
                try:
                    results = await self._search(query)
                    searched_count += len(results)
                    for item in results:
                        raw_url = item.get("url")
                        if not isinstance(raw_url, str):
                            continue
                        try:
                            normalized_url = canonicalize_url(raw_url)
                        except ValueError:
                            continue
                        search_results.setdefault(normalized_url, item)
                except Exception as exc:
                    errors.append(f"Search failed for query '{query}': {type(exc).__name__}.")

            candidates = list(search_results.values())[:max_jobs]
            semaphore = asyncio.Semaphore(4)
            fetch_results = await asyncio.gather(
                *(self._fetch_candidate(item, semaphore) for item in candidates),
                return_exceptions=True,
            )
            for candidate_result in fetch_results:
                if isinstance(candidate_result, BaseException):
                    errors.append(f"Fetch worker failed ({type(candidate_result).__name__}).")
                    continue
                item, payload, fetch_error = candidate_result
                if fetch_error:
                    errors.append(fetch_error)
                if not payload or payload.startswith("Web fetch failed:"):
                    continue
                fetched_count += 1
                extracted = extract_job_fields(
                    search_result=item,
                    fetched_payload=payload,
                )
                if extracted is None:
                    rejected_count += 1
                    continue
                try:
                    outcome = await self._upsert_job(
                        extracted,
                        profile=profile,
                        profile_revision=profile_row.revision,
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
                    # A concurrent discovery may have inserted the same identity.
                    duplicate = await self.session.execute(
                        select(JobListing.id).where(
                            or_(
                                JobListing.canonical_url == extracted["canonical_url"],
                                JobListing.identity_key == extracted["identity_key"],
                            )
                        ).limit(1)
                    )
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

            run = await self.session.get(JobDiscoveryRun, run_id)
            run.searched_count = searched_count
            run.fetched_count = fetched_count
            run.inserted_count = inserted_count
            run.updated_count = updated_count
            run.duplicate_count = duplicate_count
            run.rejected_count = rejected_count
            run.errors = errors[:100]
            run.status = "partial" if errors and (inserted_count or updated_count or duplicate_count) else (
                "failed" if errors and not (inserted_count or updated_count or duplicate_count) else "completed"
            )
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
