from __future__ import annotations

import re
import socket
import ssl
from urllib.parse import parse_qsl, urlsplit

class ATSFetchError(RuntimeError):
    def __init__(self, category: str, detail: str = "", *, status_code: int | None = None):
        super().__init__(detail or category)
        self.category = category
        self.detail = detail
        self.status_code = status_code


def ats_api_hostname(url: str) -> str | None:
    """Return the fixed public API host used by a supported ATS adapter."""
    provider = identify_ats(url)
    return {
        "greenhouse": "boards-api.greenhouse.io",
        "lever": "api.lever.co",
        "ashby": "api.ashbyhq.com",
    }.get(provider)


ATS_HOSTS = {
    "boards.greenhouse.io": "greenhouse",
    "job-boards.greenhouse.io": "greenhouse",
    "jobs.lever.co": "lever",
    "jobs.ashbyhq.com": "ashby",
    "jobs.workable.com": "workable",
    "myworkdayjobs.com": "workday",
}


def identify_ats(url: str) -> str | None:
    """Identify known public ATS-hosted vacancy pages without guessing board IDs."""
    host = (urlsplit(url).hostname or "").lower().removeprefix("www.")
    for domain, provider in ATS_HOSTS.items():
        if host == domain or host.endswith("." + domain):
            return provider
    if host.endswith("myworkdayjobs.com"):
        return "workday"
    return None


JOB_BOARD_HOSTS = {
    "indeed.com", "in.indeed.com", "simplyhired.co.in", "simplyhired.com",
    "instahyre.com", "naukri.com", "wellfound.com", "linkedin.com",
    "foundit.in", "glassdoor.co.in", "glassdoor.com",
    "remoterocketship.com", "dailyremote.com", "hirify.me",
}


def identify_source_type(url: str) -> str:
    provider = identify_ats(url)
    if provider:
        return f"ats_{provider}"
    host = (urlsplit(url).hostname or "").lower().removeprefix("www.")
    if any(host == domain or host.endswith("." + domain) for domain in JOB_BOARD_HOSTS):
        return "job_board"
    return "career_site"


def looks_like_search_or_category_url(url: str) -> bool:
    parsed = urlsplit(url)
    path = parsed.path.casefold().strip("/")
    segments = [part for part in path.split("/") if part]
    search_terms = {
        "search", "jobs", "job-search", "jobsearch", "careers", "career",
        "openings", "opportunities", "results", "browse", "find-jobs",
    }
    if not segments:
        return True
    if segments and segments[-1] in search_terms:
        return True
    if any(term in segments for term in ("search", "results", "browse")):
        return True
    if parsed.query and any(
        key.casefold() in {"q", "query", "keywords", "location", "l", "page"}
        for key, _ in parse_qsl(parsed.query)
    ):
        return True
    return False


def _clean_html(value: str) -> str:
    from bs4 import BeautifulSoup
    return BeautifulSoup(value or "", "html.parser").get_text("\n", strip=True)


def _company_metadata(*objects: dict) -> str | None:
    for obj in objects:
        if not isinstance(obj, dict):
            continue
        for key in ("company_name", "companyName", "company", "organizationName", "organization"):
            value = obj.get(key)
            if isinstance(value, dict):
                value = value.get("name") or value.get("displayName")
            if isinstance(value, str) and 2 <= len(value.strip()) <= 120:
                return " ".join(value.split())
    return None


async def fetch_public_ats_posting(url: str) -> str | None:
    """Fetch a single public Greenhouse, Lever or Ashby posting via its documented public API.

    API hostnames are fixed allowlisted constants. Board and posting identifiers are
    extracted from the matching ATS URL; arbitrary hosts or caller-supplied API URLs
    are never requested. Any adapter failure returns None so the normal SSRF-safe
    webpage fetch can be used as a fallback.
    """
    import httpx

    parsed = urlsplit(url)
    provider = identify_ats(url)
    parts = [part for part in parsed.path.split("/") if part]
    if provider not in {"greenhouse", "lever", "ashby"}:
        return None

    try:
        if provider == "greenhouse":
            if len(parts) < 3 or parts[1].casefold() != "jobs" or not re.fullmatch(r"[A-Za-z0-9_-]{2,100}", parts[0]):
                return None
            board, job_id = parts[0], parts[2]
            if not job_id.isdigit():
                return None
            endpoint = f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{job_id}"
        elif provider == "lever":
            if len(parts) < 2 or not re.fullmatch(r"[A-Za-z0-9_-]{2,100}", parts[0]):
                return None
            site, posting_id = parts[0], parts[1]
            if not re.fullmatch(r"[A-Fa-f0-9-]{8,100}", posting_id):
                return None
            endpoint = f"https://api.lever.co/v0/postings/{site}/{posting_id}"
        else:
            if len(parts) < 2 or not re.fullmatch(r"[A-Za-z0-9_-]{2,100}", parts[0]):
                return None
            board, posting_id = parts[0], parts[1]
            if not re.fullmatch(r"[A-Fa-f0-9-]{8,100}", posting_id):
                return None
            endpoint = f"https://api.ashbyhq.com/posting-api/job-board/{board}"

        async with httpx.AsyncClient(timeout=12.0, trust_env=False, follow_redirects=False) as client:
            try:
                response = await client.get(endpoint, headers={"Accept": "application/json", "User-Agent": "HomeAIResearch/1.0"})
                response.raise_for_status()
            except httpx.HTTPStatusError as exc:
                status = exc.response.status_code
                if status == 404:
                    return None
                if status in {401, 403}:
                    category = "http_401_auth_required" if status == 401 else "http_403_access_restricted"
                    raise ATSFetchError(category, f"HTTP {status}", status_code=status) from exc
                if status == 429:
                    retry_after = exc.response.headers.get("Retry-After", "")
                    detail = f"HTTP {status}. Retry-After: {retry_after}." if retry_after else f"HTTP {status}"
                    raise ATSFetchError("http_429_rate_limited", detail) from exc
                if status >= 500:
                    raise ATSFetchError("http_5xx_server_error", f"HTTP {status}") from exc
                return None
            except httpx.TimeoutException as exc:
                raise ATSFetchError("connection_timeout", type(exc).__name__) from exc
            except httpx.ConnectError as exc:
                cause = exc.__cause__
                if isinstance(cause, ssl.SSLError):
                    category = "tls_certificate_error"
                elif isinstance(cause, socket.gaierror):
                    category = "dns_error"
                else:
                    category = "network_error"
                raise ATSFetchError(category, type(exc).__name__) from exc
            except httpx.RequestError as exc:
                raise ATSFetchError("network_error", type(exc).__name__) from exc
            if len(response.content) > 12 * 1024 * 1024:
                return None
            data = response.json()

        board_metadata = data if provider == "ashby" and isinstance(data, dict) else {}
        if provider == "ashby":
            jobs = data.get("jobs", []) if isinstance(data, dict) else []
            data = next((job for job in jobs if str(job.get("id") or job.get("jobId") or "") == posting_id), None)
            if not isinstance(data, dict):
                return None

        if not isinstance(data, dict):
            return None
        title = str(data.get("title") or data.get("text") or "").strip()
        if not title:
            return None

        company = _company_metadata(data, board_metadata)
        if not company and provider == "ashby":
            company = board.replace("-", " ").replace("_", " ").title()
        location = None
        employment = None
        remote = None
        description = ""
        if provider == "greenhouse":
            loc = data.get("location") or {}
            location = loc.get("name") if isinstance(loc, dict) else str(loc or "")
            description = _clean_html(str(data.get("content") or ""))
            employment = data.get("employment_type")
        elif provider == "lever":
            categories = data.get("categories") or {}
            location = categories.get("location") if isinstance(categories, dict) else None
            employment = categories.get("commitment") if isinstance(categories, dict) else None
            description = str(data.get("descriptionPlain") or "")
            if not description:
                description = _clean_html(str(data.get("description") or ""))
            for section in data.get("lists") or []:
                if isinstance(section, dict):
                    description += "\n" + str(section.get("text") or "") + "\n" + _clean_html(str(section.get("content") or ""))
        else:
            location = data.get("location") or data.get("locationName")
            employment = data.get("employmentType")
            remote = "Remote" if data.get("isRemote") else None
            description = str(data.get("descriptionPlain") or "")
            if not description:
                description = _clean_html(str(data.get("descriptionHtml") or data.get("description") or ""))

        sections = [f"ATS API verified: {provider}"]
        if company:
            sections.append(f"Company: {company}")
        if location:
            sections.append(f"Location: {location}")
        if employment:
            sections.append(f"Employment Type: {employment}")
        if remote:
            sections.append(f"Work arrangement: {remote}")
        sections.extend(["Job Description", description])
        if data.get("hostedUrl") or data.get("absolute_url") or data.get("jobUrl"):
            sections.append(f"Apply URL: {data.get('hostedUrl') or data.get('absolute_url') or data.get('jobUrl')}")
        body = "\n".join(sections)[:30_000]
        if len(description.strip()) < 150:
            return None
        return f"Source URL: {url}\nContent type: ATS JSON\nTitle: {title}\n\n{body}"
    except ATSFetchError:
        raise
    except Exception:
        return None
