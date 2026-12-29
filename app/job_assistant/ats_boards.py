"""Sweep public Greenhouse / Lever / Ashby job-board listing APIs.

These documented public JSON endpoints list every open role of a company in one
request, so they find relevant vacancies without search-engine luck or page scraping.
Only title/location are used to shortlist; the existing verified ATS posting fetch then
retrieves each shortlisted vacancy in full. API hosts are fixed constants.
"""

from __future__ import annotations

import asyncio
import re
from typing import Any
from urllib.parse import urlsplit

import httpx

from app.job_assistant.ats import identify_ats
from app.job_assistant.normalization import canonicalize_url
from app.job_assistant.role_match import seniority_rank, title_matches_preferences

BOARD_TIMEOUT = httpx.Timeout(15.0, connect=6.0)
MAX_BOARD_BYTES = 30 * 1024 * 1024
SLUG = re.compile(r"[A-Za-z0-9_-]{2,100}")

# Verified to exist on 2026-12-29. Missing/renamed boards simply return 404 and are skipped.
SEED_BOARDS: tuple[tuple[str, str], ...] = tuple(
    [("greenhouse", s) for s in (
        "anthropic databricks stripe cloudflare airbnb figma datadog mongodb coinbase gitlab "
        "elastic twilio okta pagerduty samsara scaleai discord reddit robinhood instacart dropbox "
        "asana vercel brex gusto flexport duolingo lyft pinterest toast twitch waymo zscaler sofi "
        "mixpanel fivetran squarespace"
    ).split()]
    + [("lever", s) for s in "palantir cred meesho zeta nium mindtickle jumpcloud".split()]
    # Indian employers (verified live 2026-12-29)
    + [("greenhouse", s) for s in (
        "groww slice inmobi glance porter zenoti observeai sigmoid turing pubmatic druva yugabyte sumologic"
    ).split()]
    + [("lever", s) for s in "paytm pocketfm fi".split()]
    + [("ashby", s) for s in "navi scaler thoughtworks atlan bounce".split()]
    + [("smartrecruiters", s) for s in "swiggy freshworks mindtickle whatfix unacademy".split()]
    + [("ashby", s) for s in (
        "openai notion ramp linear cohere supabase perplexity sarvam elevenlabs harvey replit "
        "pinecone langchain modal anyscale sierra decagon writer cognition"
    ).split()]
)

INDIA_HINTS = (
    "india", "pune", "bengaluru", "bangalore", "hyderabad", "mumbai", "delhi", "gurgaon",
    "gurugram", "noida", "chennai", "kolkata", "ahmedabad",
)
REMOTE_HINTS = ("remote", "anywhere", "worldwide", "global", "work from home", "distributed")


def board_from_url(url: str) -> tuple[str, str] | None:
    """Extract (provider, board slug) from a Greenhouse/Lever/Ashby job URL."""
    try:
        provider = identify_ats(url)
        parts = [p for p in urlsplit(url).path.split("/") if p]
    except ValueError:
        return None
    if provider in {"greenhouse", "lever", "ashby"} and parts and SLUG.fullmatch(parts[0]):
        return provider, parts[0]
    if (urlsplit(url).hostname or "").casefold() == "jobs.smartrecruiters.com" and parts and SLUG.fullmatch(parts[0]):
        return "smartrecruiters", parts[0]
    return None


FOREIGN_ONLY = re.compile(
    r"\b(united states|usa|u\.s\.|us only|us-based|canada|united kingdom|uk|london|germany|"
    r"emea|europe|latam|latin america|australia|singapore|japan|brazil|mexico|ireland|france|"
    r"netherlands|spain|poland|israel|toronto|new york|san francisco|seattle|austin|boston)\b"
)


def location_acceptable(location: str, preferred_locations: list[str]) -> bool:
    """Keep India, preferred cities, unspecified, and remote roles not tied to another country."""
    text = " ".join((location or "").casefold().split())
    if not text:
        return True
    if any(hint in text for hint in INDIA_HINTS):
        return True
    if any(p.casefold().strip() and p.casefold().strip() in text for p in preferred_locations):
        return True
    if any(hint in text for hint in REMOTE_HINTS):
        # "Remote", "Remote - Anywhere" are open; "Remote - California" is tied to a place.
        leftover = re.sub(
            r"\b(remote|hybrid|distributed|anywhere|worldwide|global|work from home|friendly|flexible|or|and|in|the)\b",
            " ", text,
        )
        return not re.search(r"[a-z]{2,}", leftover) and not FOREIGN_ONLY.search(text)
    return False


def _board_endpoint(provider: str, slug: str) -> str:
    return {
        "greenhouse": f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs",
        "lever": f"https://api.lever.co/v0/postings/{slug}?mode=json",
        "ashby": f"https://api.ashbyhq.com/posting-api/job-board/{slug}",
        "smartrecruiters": f"https://api.smartrecruiters.com/v1/companies/{slug}/postings?limit=100&country=in",
    }[provider]


def parse_board_jobs(provider: str, slug: str, data: Any) -> list[dict[str, str]]:
    """Normalise a board listing response to [{title, location, url}]."""
    out: list[dict[str, str]] = []
    if provider == "greenhouse":
        for job in (data.get("jobs") if isinstance(data, dict) else None) or []:
            if isinstance(job, dict) and job.get("id") and job.get("title"):
                loc = job.get("location")
                out.append({
                    "title": str(job["title"]),
                    "location": str(loc.get("name") if isinstance(loc, dict) else loc or ""),
                    "url": f"https://boards.greenhouse.io/{slug}/jobs/{job['id']}",
                })
    elif provider == "lever":
        for job in data if isinstance(data, list) else []:
            if isinstance(job, dict) and job.get("id") and job.get("text"):
                cats = job.get("categories") if isinstance(job.get("categories"), dict) else {}
                location = str(cats.get("location") or "")
                if str(job.get("workplaceType") or "").casefold() == "remote":
                    location = f"{location} Remote".strip()
                out.append({
                    "title": str(job["text"]), "location": location,
                    "url": f"https://jobs.lever.co/{slug}/{job['id']}",
                })
    elif provider == "ashby":
        for job in (data.get("jobs") if isinstance(data, dict) else None) or []:
            if isinstance(job, dict) and job.get("id") and job.get("title") and job.get("isListed", True):
                location = str(job.get("location") or "")
                if job.get("isRemote"):
                    location = f"{location} Remote".strip()
                out.append({
                    "title": str(job["title"]), "location": location,
                    "url": f"https://jobs.ashbyhq.com/{slug}/{job['id']}",
                })
    elif provider == "smartrecruiters":
        for job in (data.get("content") if isinstance(data, dict) else None) or []:
            if isinstance(job, dict) and job.get("id") and job.get("name"):
                loc = job.get("location") if isinstance(job.get("location"), dict) else {}
                location = ", ".join(str(loc.get(k)) for k in ("city", "country") if loc.get(k))
                if loc.get("remote"):
                    location = f"{location} Remote".strip()
                out.append({
                    "title": str(job["name"]), "location": location,
                    "url": f"https://jobs.smartrecruiters.com/{slug}/{job['id']}",
                })
    return out


def _slug_variants(company: str) -> list[str]:
    name = re.sub(r"\b(?:pvt|private|ltd|limited|inc|llc|technologies|technology|labs|india)\b\.?", " ", company, flags=re.I)
    words = re.findall(r"[a-z0-9]+", name.casefold())
    variants = ["".join(words), "-".join(words)]
    return [v for v in dict.fromkeys(variants) if SLUG.fullmatch(v) and len(v) >= 4]


async def probe_company_boards(
    companies: list[str], *, blocked_domains: set[str] | None = None, concurrency: int = 10,
) -> set[tuple[str, str]]:
    """Find public ATS boards for companies (e.g. recently funded ones) by exact slug match."""
    blocked = blocked_domains or set()
    semaphore = asyncio.Semaphore(concurrency)
    found: set[tuple[str, str]] = set()
    async with httpx.AsyncClient(timeout=BOARD_TIMEOUT, trust_env=False, follow_redirects=False) as client:
        async def one(provider: str, slug: str) -> None:
            endpoint = _board_endpoint(provider, slug)
            if (urlsplit(endpoint).hostname or "") in blocked:
                return
            async with semaphore:
                try:
                    response = await client.get(endpoint, headers={"Accept": "application/json", "User-Agent": "HomeAIResearch/1.0"})
                    if response.status_code != 200 or len(response.content) > MAX_BOARD_BYTES:
                        return
                    if parse_board_jobs(provider, slug, response.json()):
                        found.add((provider, slug))
                except (httpx.HTTPError, ValueError):
                    return
        await asyncio.gather(*(
            one(provider, slug)
            for company in companies for slug in _slug_variants(company)
            for provider in ("greenhouse", "lever", "ashby", "smartrecruiters")
        ))
    return found


async def fetch_ats_board_candidates(
    *,
    preferred_titles: list[str],
    preferred_locations: list[str],
    extra_boards: set[tuple[str, str]] | None = None,
    known_urls: set[str] | None = None,
    blocked_domains: set[str] | None = None,
    max_candidates: int = 60,
    concurrency: int = 8,
) -> tuple[list[dict[str, Any]], list[str], int]:
    """Return (candidates, errors, boards_scanned). Unseen vacancies come first."""
    boards = list(dict.fromkeys([*SEED_BOARDS, *sorted(extra_boards or set())]))
    blocked = blocked_domains or set()
    known = known_urls or set()
    semaphore = asyncio.Semaphore(concurrency)
    errors: list[str] = []
    scanned = 0

    async with httpx.AsyncClient(timeout=BOARD_TIMEOUT, trust_env=False, follow_redirects=False) as client:
        async def one(provider: str, slug: str) -> list[dict[str, str]]:
            nonlocal scanned
            endpoint = _board_endpoint(provider, slug)
            if (urlsplit(endpoint).hostname or "") in blocked:
                return []
            async with semaphore:
                try:
                    response = await client.get(endpoint, headers={
                        "Accept": "application/json", "User-Agent": "HomeAIResearch/1.0",
                    })
                except httpx.HTTPError as exc:
                    errors.append(f"{provider}/{slug} board unavailable: {type(exc).__name__}.")
                    return []
            if response.status_code == 404:
                return []
            if response.status_code != 200 or len(response.content) > MAX_BOARD_BYTES:
                errors.append(f"{provider}/{slug} board unavailable: HTTP {response.status_code}.")
                return []
            try:
                data = response.json()
            except ValueError:
                return []
            scanned += 1
            return parse_board_jobs(provider, slug, data)

        results = await asyncio.gather(*(one(p, s) for p, s in boards))

    matches: list[dict[str, Any]] = []
    for (provider, slug), jobs in zip(boards, results):
        for job in jobs:
            if not title_matches_preferences(job["title"], preferred_titles):
                continue
            if not location_acceptable(job["location"], preferred_locations):
                continue
            matches.append({
                "url": job["url"],
                "title": job["title"],
                "snippet": f"{job['title']} — {job['location']}".strip(" —"),
                "source_name": f"{provider.title()} board: {slug}",
            })

    def seen(item: dict[str, Any]) -> bool:
        try:
            return canonicalize_url(item["url"]) in known
        except ValueError:
            return False

    matches.sort(key=lambda item: (seen(item), seniority_rank(item['title'])))  # unseen, junior first
    return matches[:max_candidates], errors, scanned
