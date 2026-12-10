from __future__ import annotations

import json
import re
from typing import Any, Iterable
from urllib.parse import urljoin, urlsplit, urlunsplit

from bs4 import BeautifulSoup


MAX_DETAIL_LINKS_PER_PAGE = 40
PROVIDERS = {
    "remote_rocketship": {
        "name": "RemoteRocketship",
        "hosts": {"remoterocketship.com", "www.remoterocketship.com"},
        "detail": re.compile(r"^/publicjobs/company/[^/]+/jobs/[^/]+/?$", re.I),
        "listing": re.compile(r"^/country/[^/]+/jobs/[^/]+/?$", re.I),
    },
    "dailyremote": {
        "name": "DailyRemote",
        "hosts": {"dailyremote.com", "www.dailyremote.com"},
        "detail": re.compile(r"^/remote-job/[^/]+-\d+/?$", re.I),
        "listing": re.compile(r"^/remote-[a-z0-9-]+-jobs/?$", re.I),
    },
    "hirify": {
        "name": "Hirify",
        "hosts": {"hirify.me", "www.hirify.me"},
        "detail": re.compile(r"^/jobs/\d+-[^/]+/?$", re.I),
        "listing": re.compile(r"^/en/[^/]+-remote-jobs/?$", re.I),
    },
}


def _provider_for_host(host: str) -> str | None:
    host = (host or "").casefold().rstrip(".")
    for provider, config in PROVIDERS.items():
        if host in config["hosts"]:
            return provider
    return None


def classify_job_board_url(url: str) -> tuple[str, str] | None:
    """Return (provider, 'listing'|'detail') for the explicitly supported URL patterns."""
    if not isinstance(url, str):
        return None
    try:
        parsed = urlsplit(url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            return None
        if parsed.username or parsed.password or parsed.port not in (None, 80, 443):
            return None
        provider = _provider_for_host(parsed.hostname)
        if provider is None:
            return None
        config = PROVIDERS[provider]
        path = parsed.path or "/"
        if config["detail"].fullmatch(path):
            return provider, "detail"
        if config["listing"].fullmatch(path):
            return provider, "listing"
    except ValueError:
        return None
    return None


def is_job_board_listing_url(url: str) -> bool:
    classification = classify_job_board_url(url)
    return bool(classification and classification[1] == "listing")


def _safe_detail_url(candidate: str, page_url: str, provider: str) -> str | None:
    if not isinstance(candidate, str) or not candidate.strip():
        return None
    absolute = urljoin(page_url, candidate.strip())
    try:
        parsed = urlsplit(absolute)
        if parsed.scheme != "https" or not parsed.hostname:
            return None
        if parsed.username or parsed.password or parsed.port not in (None, 443):
            return None
        if _provider_for_host(parsed.hostname) != provider:
            return None
        config = PROVIDERS[provider]
        if not config["detail"].fullmatch(parsed.path or "/"):
            return None
        # Search/tracking parameters and fragments do not identify a vacancy.
        return urlunsplit(("https", parsed.netloc.casefold(), parsed.path, "", ""))
    except ValueError:
        return None


def _plain(value: Any, limit: int = 24000) -> str:
    if not isinstance(value, str) or not value.strip():
        return ""
    soup = BeautifulSoup(value, "html.parser")
    for node in soup(["script", "style", "noscript", "svg"]):
        node.decompose()
    return " ".join(soup.get_text(" ", strip=True).split())[:limit]


def _non_placeholder_company(value: Any) -> str | None:
    if isinstance(value, dict):
        value = value.get("name") or value.get("legalName")
    if not isinstance(value, str):
        return None
    value = " ".join(value.split()).strip(" |,.;:-")
    if not 2 <= len(value) <= 120:
        return None
    if re.search(r"\b(hidden company|confidential employer|undisclosed company|anonymous employer|stealth startup)\b", value, re.I):
        return None
    return value


def _walk_job_postings(value: Any) -> Iterable[dict[str, Any]]:
    if isinstance(value, list):
        for item in value:
            yield from _walk_job_postings(item)
    elif isinstance(value, dict):
        raw_type = value.get("@type")
        types = raw_type if isinstance(raw_type, list) else [raw_type]
        if any(str(item).casefold() == "jobposting" for item in types if item):
            yield value
        for key, child in value.items():
            if key not in {"@context", "description"}:
                yield from _walk_job_postings(child)


def _first_job_posting(soup: BeautifulSoup) -> dict[str, Any]:
    for script in soup.find_all("script", attrs={"type": re.compile(r"ld\+json", re.I)}):
        raw = script.string or script.get_text()
        if not raw or len(raw) > 2_000_000:
            continue
        try:
            decoded = json.loads(raw)
        except (TypeError, ValueError):
            continue
        posting = next(iter(_walk_job_postings(decoded)), None)
        if posting:
            return posting
    return {}


def _location_text(value: Any) -> str | None:
    if isinstance(value, list):
        pieces = [_location_text(item) for item in value]
        joined = "; ".join(item for item in pieces if item)
        return joined[:300] or None
    if isinstance(value, str):
        return " ".join(value.split())[:300] or None
    if not isinstance(value, dict):
        return None
    if isinstance(value.get("name"), str) and value["name"].strip():
        return " ".join(value["name"].split())[:300]
    address = value.get("address")
    if isinstance(address, dict):
        bits = [address.get(key) for key in ("addressLocality", "addressRegion", "postalCode", "addressCountry")]
        joined = ", ".join(str(bit).strip() for bit in bits if bit)
        return joined[:300] or None
    return None


def _salary_text(value: Any) -> str | None:
    if not isinstance(value, dict):
        return None
    currency = value.get("currency")
    amount = value.get("value")
    if isinstance(amount, dict):
        minimum = amount.get("minValue")
        maximum = amount.get("maxValue")
        unit = amount.get("unitText")
        if minimum is not None and maximum is not None:
            rendered = f"{minimum}–{maximum}"
        else:
            rendered = str(minimum if minimum is not None else maximum) if minimum is not None or maximum is not None else ""
    else:
        rendered = str(amount) if amount is not None else ""
        unit = None
    parts = [str(item) for item in (currency, rendered, unit) if item]
    return " ".join(parts)[:300] or None


def _fallback_title_company(provider: str, document_title: str) -> tuple[str, str | None]:
    title = " ".join((document_title or "").split()).strip()
    company = None
    if provider == "remote_rocketship":
        title = re.sub(r"\s*[-–—|]\s*Worldwide Remote\s*$", "", title, flags=re.I)
        match = re.match(r"^(.*?)\s+at\s+(.+)$", title, flags=re.I)
        if match:
            title, company = match.group(1).strip(), _non_placeholder_company(match.group(2))
    elif provider == "dailyremote":
        title = re.sub(r"\s*\|\s*DailyRemote\s*$", "", title, flags=re.I)
        match = re.match(r"^(.*?)\s+at\s+\[(?:Hidden Company|Confidential Company)\]$", title, flags=re.I)
        if match:
            title = match.group(1).strip()
        else:
            match = re.match(r"^(.*?)\s+at\s+(.+)$", title, flags=re.I)
            if match:
                title, company = match.group(1).strip(), _non_placeholder_company(match.group(2))
    elif provider == "hirify":
        title = re.sub(r"\s*\|\s*Hirify\s*$", "", title, flags=re.I)
        match = re.match(r"^(.*?)\s+в\s+(.+)$", title, flags=re.I)
        if match:
            title, company = match.group(1).strip(), _non_placeholder_company(match.group(2))
    return title[:500], company


def analyze_job_board_page(html: bytes | str, page_url: str) -> dict[str, Any] | None:
    """Extract bounded listing links or evidence-backed metadata from a supported board page."""
    classification = classify_job_board_url(page_url)
    if classification is None:
        return None
    provider, page_type = classification
    soup = BeautifulSoup(html, "html.parser")
    document_title = soup.title.get_text(" ", strip=True) if soup.title else ""
    title, fallback_company = _fallback_title_company(provider, document_title)
    metadata: dict[str, Any] = {
        "provider": provider,
        "provider_name": PROVIDERS[provider]["name"],
        "page_type": page_type,
        "title": title or None,
    }

    if page_type == "listing":
        links: list[dict[str, str]] = []
        seen: set[str] = set()
        for anchor in soup.find_all("a", href=True):
            detail_url = _safe_detail_url(str(anchor.get("href") or ""), page_url, provider)
            if not detail_url or detail_url in seen:
                continue
            seen.add(detail_url)
            link_title = " ".join((anchor.get_text(" ", strip=True) or anchor.get("aria-label") or anchor.get("title") or "").split())
            if not link_title:
                link_title = re.sub(r"[-_]+", " ", urlsplit(detail_url).path.rstrip("/").split("/")[-1]).title()
            parent = anchor.find_parent(["article", "li", "div"])
            snippet = " ".join(parent.get_text(" ", strip=True).split())[:500] if parent else ""
            links.append({"url": detail_url, "title": link_title[:300], "snippet": snippet})
            if len(links) >= MAX_DETAIL_LINKS_PER_PAGE:
                break
        metadata["job_links"] = links
        return metadata

    posting = _first_job_posting(soup)
    hiring_org = posting.get("hiringOrganization") if posting else None
    company = _non_placeholder_company(hiring_org) or fallback_company
    job_title = posting.get("title") if posting else None
    if not isinstance(job_title, str) or not job_title.strip():
        job_title = title
    description = _plain(posting.get("description"), 24000) if posting else ""
    employment = posting.get("employmentType") if posting else None
    if isinstance(employment, list):
        employment = ", ".join(str(item) for item in employment if item)
    if not isinstance(employment, str):
        employment = None
    location = _location_text(posting.get("jobLocation")) if posting else None
    salary = _salary_text(posting.get("baseSalary")) if posting else None
    work_arrangement = None
    if posting and str(posting.get("jobLocationType") or "").casefold() in {"telecommute", "remote"}:
        work_arrangement = "Remote"
    application_url = None
    if posting:
        for key in ("applicationUrl", "directApplyUrl", "url"):
            candidate = posting.get(key)
            if isinstance(candidate, str) and candidate.startswith(("https://", "http://")):
                application_url = candidate[:2000]
                break
    metadata.update({
        "title": str(job_title).strip()[:500] if job_title else None,
        "company": company,
        "location": location,
        "employment_type": employment,
        "salary_text": salary,
        "work_arrangement": work_arrangement,
        "posted_at": posting.get("datePosted") if posting and isinstance(posting.get("datePosted"), str) else None,
        "valid_through": posting.get("validThrough") if posting and isinstance(posting.get("validThrough"), str) else None,
        "application_url": application_url,
        "_structured_description": description,
    })
    return metadata


def parse_job_board_metadata(payload: str) -> dict[str, Any] | None:
    if not isinstance(payload, str):
        return None
    for line in payload.splitlines()[:12]:
        if line.startswith("Job board metadata: "):
            try:
                decoded = json.loads(line.partition(": ")[2])
            except (TypeError, ValueError):
                return None
            return decoded if isinstance(decoded, dict) else None
    return None


def format_job_board_detail_text(metadata: dict[str, Any]) -> str:
    if not isinstance(metadata, dict) or metadata.get("page_type") != "detail":
        return ""
    lines: list[str] = []
    labels = (
        ("company", "Company"),
        ("location", "Location"),
        ("employment_type", "Employment Type"),
        ("salary_text", "Salary"),
        ("work_arrangement", "Work arrangement"),
        ("posted_at", "Posted"),
        ("valid_through", "Valid through"),
    )
    for key, label in labels:
        value = metadata.get(key)
        if isinstance(value, str) and value.strip():
            lines.append(f"{label}: {value.strip()[:500]}")
    description = metadata.get("_structured_description")
    if isinstance(description, str) and description.strip():
        lines.extend(["Job Description", description[:24000]])
    return "\n".join(lines)


def build_job_board_candidates_from_listing_pages(
    pages: list[tuple[dict[str, Any], str]],
    *,
    max_candidates: int,
) -> list[dict[str, Any]]:
    """Turn fetched supported listing pages into unique, same-provider detail-page candidates."""
    candidates: dict[str, dict[str, Any]] = {}
    for _item, payload in pages:
        metadata = parse_job_board_metadata(payload)
        if not metadata or metadata.get("page_type") != "listing":
            continue
        provider = metadata.get("provider")
        if provider not in PROVIDERS:
            continue
        provider_name = PROVIDERS[provider]["name"]
        for link in metadata.get("job_links", [])[:MAX_DETAIL_LINKS_PER_PAGE]:
            if not isinstance(link, dict):
                continue
            url = _safe_detail_url(str(link.get("url") or ""), str(_item.get("url") or ""), provider)
            if not url or url in candidates:
                continue
            title = " ".join(str(link.get("title") or "").split())[:300]
            snippet = " ".join(str(link.get("snippet") or "").split())[:1200]
            candidates[url] = {
                "url": url,
                "title": title or provider_name + " job listing",
                "snippet": snippet,
                "source_name": provider_name,
                "source_type": "job_board",
            }
            if len(candidates) >= max(0, max_candidates):
                return list(candidates.values())
    return list(candidates.values())
