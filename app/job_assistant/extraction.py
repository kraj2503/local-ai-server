from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlsplit

from app.job_assistant.normalization import canonicalize_url, make_identity_key, sha256_text
from app.job_assistant.ats import identify_ats, identify_source_type, looks_like_search_or_category_url
from app.job_assistant.job_board_parsers import parse_job_board_metadata

# A deliberately bounded taxonomy. A skill is recorded only when its literal
# name/alias appears in the retrieved job text; no LLM-inferred skills are stored.
SKILL_TERMS = [
    "Python", "Java", "JavaScript", "TypeScript", "C", "C++", "C#", "Go", "Rust",
    "SQL", "PostgreSQL", "MySQL", "MongoDB", "Redis", "Elasticsearch",
    "FastAPI", "Django", "Flask", "Spring Boot", "Node.js", "React", "Angular", "Vue",
    "HTML", "CSS", "REST API", "GraphQL", "Microservices", "Linux", "Git",
    "Docker", "Kubernetes", "Terraform", "Ansible", "AWS", "Azure", "GCP",
    "CI/CD", "Jenkins", "GitHub Actions", "Apache Kafka", "RabbitMQ",
    "Machine Learning", "Deep Learning", "Natural Language Processing", "NLP",
    "Computer Vision", "PyTorch", "TensorFlow", "scikit-learn", "Pandas", "NumPy",
    "Generative AI", "Large Language Models", "LLM", "RAG", "LangChain", "LangGraph",
    "MCP", "Ollama", "OpenAI", "Prompt Engineering", "Agentic AI", "AI Agents",
    "Data Science", "Data Engineering", "ETL", "Spark", "Airflow", "Power BI", "Tableau",
    "Selenium", "Playwright", "Pytest", "Unit Testing", "Agile", "Scrum",
]

EXPIRED_MARKERS = (
    "this job is no longer available",
    "this position is no longer available",
    "job posting has expired",
    "applications are closed",
    "position has been filled",
    "this role has been filled",
)


def detect_expired_marker(text: str) -> str | None:
    """Return an explicit vacancy-closure phrase found in fetched page text."""
    if not isinstance(text, str) or not text.strip():
        return None
    normalized = " ".join(text.casefold().split())
    for marker in EXPIRED_MARKERS:
        if marker in normalized:
            return marker
    return None


JOB_SIGNALS = (
    "job description", "responsibilities", "requirements", "qualifications",
    "apply now", "apply for this", "job id", "requisition", "employment type",
    "what you will do", "what we're looking for", "what we are looking for",
    "experience required", "years of experience", "role overview", "about the role",
)


def parse_fetch_output(payload: str) -> tuple[str, str, str] | None:
    """Parse the stable text envelope returned by the existing web_fetch tool."""
    if not payload or payload.startswith("Web fetch failed:"):
        return None
    lines = payload.splitlines()
    source_url = ""
    title = ""
    for line in lines[:8]:
        if line.startswith("Source URL:"):
            source_url = line.partition(":")[2].strip()
        elif line.startswith("Title:"):
            title = line.partition(":")[2].strip()
    if not source_url:
        return None
    body_start = payload.find("\n\n")
    text = payload[body_start + 2 :].strip() if body_start >= 0 else ""
    return source_url, title, text


def _capture(patterns: tuple[str, ...], text: str, limit: int = 300) -> str | None:
    for pattern in patterns:
        match = re.search(pattern, text, flags=re.IGNORECASE)
        if match:
            value = re.split(r"[|\n]{1,2}", match.group(1).strip())[0].strip(" .|-")
            if value:
                return value[:limit]
    return None


def normalize_company_name(value: str | None) -> str | None:
    if not isinstance(value, str):
        return None
    candidate = " ".join(value.split()).strip(" \t|,.;:-")
    candidate = re.sub(r"\s+(?:[-|–—]\s*)?(?:jobs?|careers?)$", "", candidate, flags=re.I)
    if not 2 <= len(candidate) <= 90:
        return None
    words = candidate.casefold().split()
    if len(words) > 8:
        return None
    if re.search(
        r"\b(?:employer-paid|paid medical|medical coverage|dental and vision|"
        r"vision coverage|for you and a dependent|benefits package|please review|"
        r"job applicant|equal opportunity|privacy policy|terms of|health savings|"
        r"flexible spending)\b",
        candidate,
        flags=re.I,
    ):
        return None
    if re.match(r"^(?:we|you)\b", candidate, flags=re.I):
        return None
    if re.search(r"[!?]", candidate):
        return None
    if candidate.casefold() in {
        "company", "employer", "organization", "careers", "jobs",
        "job openings", "open positions", "talent acquisition",
        "remote", "hybrid", "on-site", "onsite", "india", "pune",
        "bengaluru", "bangalore", "mumbai", "hyderabad", "delhi",
        "chennai", "kolkata", "singapore", "toronto", "new york",
        "san francisco", "dallas", "sydney", "london",
    }:
        return None
    return candidate


def _clean_location_candidate(value: str | None) -> str | None:
    if not isinstance(value, str):
        return None
    candidate = " ".join(value.split()).strip(" \t|,;:-")
    if not 2 <= len(candidate) <= 100:
        return None
    if re.search(
        r"please review|job applicant|equal opportunity|privacy policy|"
        r"medical coverage|benefits|terms of service",
        candidate,
        flags=re.I,
    ):
        return None
    return candidate


def extract_company(title: str, text: str) -> str | None:
    """Extract an employer only from an explicit label or a clear title suffix.

    Labels are anchored to a complete line so phrases such as
    "employer-paid medical coverage" can never be interpreted as a company.
    """
    company = _capture(
        (
            r"(?im)^\s*(?:company(?:\s+name)?|employer|organization(?:\s+name)?)"
            r"\s*:\s*([^\n|]{2,120})",
        ),
        text,
    )
    cleaned = normalize_company_name(company)
    if cleaned:
        return cleaned

    clean_title = re.sub(
        r"\s*(?:[-|–—]\s*)?(?:jobs?|careers?)\s*$",
        "",
        (title or "").strip(),
        flags=re.I,
    )
    patterns = (
        r"\s+(?:at|@)\s+([A-Z][A-Za-z0-9&.,'() -]{1,88})$",
        r"^([A-Z][A-Za-z0-9&.,'() -]{1,88})\s+(?:is hiring|careers|jobs)\b",
    )
    for pattern in patterns:
        match = re.search(pattern, clean_title, flags=re.I)
        if match:
            cleaned = normalize_company_name(match.group(1))
            if cleaned:
                return cleaned
    return None


def looks_like_job_category_page(title: str, description: str) -> bool:
    """Reject search/category pages even when they contain copied vacancy text."""
    title = " ".join((title or "").split())
    body_head = (description or "")[:5000].casefold()
    title_patterns = (
        r"\b[\d,]+\s+open jobs?\b",
        r"\bsearch results?\b",
        r"\bjobs?\s+in\s+[^|]{2,100}$",
        r"\bjob openings?\s+in\b",
        r"\bbrowse jobs?\b",
        r"\bfind jobs?\b",
        r"\bjobs? near me\b",
        r"\b\d+\s+jobs? found\b",
    )
    if any(re.search(pattern, title, flags=re.I) for pattern in title_patterns):
        return True
    category_markers = (
        "search results for jobs",
        "browse jobs by",
        "jobs by location",
        "jobs by category",
        "open jobs today",
        "view all job openings",
        "related job searches",
    )
    return any(marker in body_head for marker in category_markers)


_TITLE_SEPARATORS = re.compile(r"\s+[-\u2013\u2014|:]\s+|\s*\|\s*")


def looks_like_listing_page_title(title: str) -> bool:
    """Deterministic, conservative check for aggregator/search pages saved as vacancies.

    Rejects titles such as "Remote Software Developer Jobs - Crossover" or
    "Best Remote Software Engineer Jobs 2026 | Built In". A single posting whose title
    merely carries a trailing "- Careers - Company" suffix is NOT rejected.
    """
    title = " ".join((title or "").split())
    if not title:
        return False
    segments = [part.strip() for part in _TITLE_SEPARATORS.split(title) if part.strip()]
    head = segments[0] if segments else title
    # Plural "jobs"/"openings" inside the role part, e.g. "AI Engineer Jobs (Work From Anywhere)".
    if re.search(r"(?<=\S\s)(?:jobs|openings)\b", head, re.I):
        return True
    # "Jobs at Acme" suffix, "Top Companies Hiring Now", "123 jobs", "N open jobs".
    if any(re.match(r"jobs at\b", part, re.I) for part in segments[1:]):
        return True
    if re.search(r"\b(?:top companies hiring|companies hiring now)\b", title, re.I):
        return True
    if re.search(r"\b[\d,]+\+?\s+(?:open\s+)?(?:jobs|openings|positions)\b", title, re.I):
        return True
    return False


def extract_required_skills(text: str) -> list[str]:
    """Prefer explicit requirements/qualifications text over incidental mentions."""
    requirement_match = re.search(
        r"(?:requirements?|qualifications?|required skills|must[- ]have|what we(?:'|’)re looking for)\s*[:\-]?",
        text,
        flags=re.IGNORECASE,
    )
    if not requirement_match:
        return []
    search_text = text[requirement_match.start():]
    if requirement_match:
        next_section = re.search(
            r"\n\s*(?:responsibilities|what you will do|benefits|about us|about the company|preferred qualifications)\s*[:\n]",
            search_text[1:],
            flags=re.IGNORECASE,
        )
        if next_section:
            search_text = search_text[: next_section.start() + 1]
    normalized = f" {search_text.casefold()} "
    matches: list[str] = []
    for skill in SKILL_TERMS:
        needle = skill.casefold()
        if re.search(r"(?<![a-z0-9])" + re.escape(needle) + r"(?![a-z0-9])", normalized):
            matches.append(skill)
    return matches


def extract_job_fields(
    *,
    search_result: dict[str, Any],
    fetched_payload: str,
    llm_fields: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    parsed = parse_fetch_output(fetched_payload)
    if parsed is None:
        return None
    fetched_url, fetched_title, description = parsed
    ats_api_verified = any(line.startswith("ATS API verified:") for line in fetched_payload.splitlines()[:8])
    feed_verified = any(line.startswith("Content type: Job feed") for line in fetched_payload.splitlines()[:8])
    board_metadata = parse_job_board_metadata(fetched_payload)
    board_detail_verified = bool(board_metadata and board_metadata.get("page_type") == "detail")
    title = str((fetched_title if ats_api_verified or board_detail_verified else search_result.get("title")) or fetched_title or "").strip()
    if not title or not description or len(description) < (160 if feed_verified else 250):
        return None
    if looks_like_job_category_page(title, description) or looks_like_listing_page_title(title):
        return None

    try:
        preliminary_url = canonicalize_url(fetched_url)
    except ValueError:
        return None
    if looks_like_search_or_category_url(preliminary_url):
        return None

    combined = f"{title}\n{search_result.get('snippet', '')}\n{description}"
    lower = description.casefold()
    if detect_expired_marker(description):
        return None
    signal_count = sum(1 for signal in JOB_SIGNALS if signal in lower)
    # Search snippets often contain the word "jobs" for category pages. Require
    # multiple body-level vacancy indicators to reduce false-positive records.
    if signal_count < 2 and not feed_verified:
        return None

    canonical_url = preliminary_url
    parsed_url = urlsplit(canonical_url)
    search_title = str(search_result.get("title") or "").strip()
    company = extract_company(title, description) or extract_company(search_title, description)
    if llm_fields:
        # The LLM adapter validates every accepted field against verbatim source evidence.
        for key in (
            "title", "company", "location", "employment_type", "work_arrangement",
            "salary_text", "experience_required", "requisition_id",
        ):
            value = llm_fields.get(key)
            if isinstance(value, str) and value.strip():
                if key == "company" and not company:
                    company = normalize_company_name(value)
                elif key == "title" and len(value.strip()) <= 180:
                    title = value.strip()
    if (not company and not (ats_api_verified or feed_verified)) or len(title) > 180 or re.search(
        r"\b(?:jobs? in|job openings|search results|open positions|careers at)\b",
        title, re.I,
    ):
        return None
    if looks_like_listing_page_title(title):
        return None

    location = _capture(
        (
            r"(?im)^\s*(?:job location|location|work location|office location)\s*:\s*([^\n|]{2,100})",
        ),
        description,
    )
    location = _clean_location_candidate(location)
    if llm_fields and isinstance(llm_fields.get("location"), str):
        location = _clean_location_candidate(llm_fields["location"])
    employment_type = _capture(
        (r"(?im)^\s*(?:employment type|job type|employment)\s*:\s*(full[ -]?time|part[ -]?time|contract|internship|temporary|permanent)",),
        description,
        100,
    )
    if llm_fields and isinstance(llm_fields.get("employment_type"), str):
        employment_type = llm_fields["employment_type"][:100]
    work_arrangement = None
    for candidate in ("Remote", "Hybrid", "On-site", "Onsite"):
        if re.search(rf"\b{re.escape(candidate)}\b", combined, re.I):
            work_arrangement = "On-site" if candidate.lower() == "onsite" else candidate
            break
    if llm_fields and isinstance(llm_fields.get("work_arrangement"), str):
        work_arrangement = llm_fields["work_arrangement"][:100]
    salary = _capture(
        (r"(?im)^\s*(?:salary|compensation|pay range|CTC)\s*:\s*([^\n|]{2,100})",),
        description,
        300,
    )
    if llm_fields and isinstance(llm_fields.get("salary_text"), str):
        salary = llm_fields["salary_text"][:300]
    experience = _capture(
        (r"(?im)^\s*(?:experience required|experience)\s*:\s*(\d{1,2}\s*(?:-|to)\s*\d{1,2}\s*years?\+?|\d{1,2}\+?\s*years?)",),
        description,
        300,
    )
    if llm_fields and isinstance(llm_fields.get("experience_required"), str):
        experience = llm_fields["experience_required"][:300]
    requisition_id = _capture(
        (r"(?im)^\s*(?:requisition|req|job)\s*(?:id|number|#|no\.?)[\s:#-]*([A-Za-z0-9-]{3,40})",),
        description,
        150,
    )
    if llm_fields and isinstance(llm_fields.get("requisition_id"), str):
        requisition_id = llm_fields["requisition_id"][:150]
    posted_raw = search_result.get("published_date") or (board_metadata or {}).get("posted_at")
    posted_at = None
    if isinstance(posted_raw, str) and posted_raw.strip():
        try:
            posted_at = datetime.fromisoformat(posted_raw.replace("Z", "+00:00"))
            if posted_at.tzinfo is None:
                posted_at = posted_at.replace(tzinfo=timezone.utc)
        except ValueError:
            posted_at = None

    skills = extract_required_skills(description)
    if llm_fields and isinstance(llm_fields.get("required_skills"), list):
        skills = list(dict.fromkeys(
            item.strip()[:100] for item in llm_fields["required_skills"]
            if isinstance(item, str) and item.strip()
        ))[:40]
    identity_key = make_identity_key(
        canonical_url=canonical_url,
        title=title,
        company=company,
        location=location,
        requisition_id=requisition_id,
    )
    application_url = canonical_url
    candidate_apply_url = search_result.get("application_url") or (board_metadata or {}).get("application_url")
    if isinstance(candidate_apply_url, str):
        try:
            validated_apply_url = canonicalize_url(candidate_apply_url)
            if urlsplit(validated_apply_url).scheme in {"http", "https"}:
                application_url = candidate_apply_url[:2000]
        except ValueError:
            pass
    source_name = search_result.get("source_name") or (board_metadata or {}).get("provider_name")
    source_type = search_result.get("source_type") or ("job_board" if board_detail_verified else identify_source_type(canonical_url))
    return {
        "canonical_url": canonical_url,
        "application_url": application_url,
        "identity_key": identity_key,
        "source_domain": (parsed_url.hostname or "unknown")[:255],
        "source_name": str(source_name or identify_ats(canonical_url) or parsed_url.hostname)[:255],
        "title": title[:500],
        "company": company,
        "location": location,
        "employment_type": employment_type,
        "work_arrangement": work_arrangement,
        "salary_text": salary,
        "experience_required": experience,
        "requisition_id": requisition_id,
        "posted_at": posted_at,
        "description": description[:30000],
        "required_skills": skills,
        "extraction_evidence": {
            "search_title": str(search_result.get("title") or "")[:500],
            "search_snippet": str(search_result.get("snippet") or "")[:1500],
            "published_date_raw": posted_raw if isinstance(posted_raw, str) else None,
            "signals_found": signal_count,
            "ats_provider": identify_ats(canonical_url),
            "feed_source": str(source_name or "")[:100] or None,
            "feed_provider_id": str(search_result.get("_provider_id") or "")[:200] or None,
            "source_attribution": str(search_result.get("_attribution") or "")[:100] or None,
            "llm_confidence": (llm_fields or {}).get("llm_confidence"),
            "llm_evidence_validated": bool((llm_fields or {}).get("llm_evidence_validated")),
        },
        "content_hash": sha256_text(description),
        "extraction_confidence": round(min(0.99, 0.45 + min(signal_count, 6) * 0.06 + (0.12 if company else 0) + (0.08 if (llm_fields or {}).get("llm_evidence_validated") else 0) + (0.08 if feed_verified else 0)), 2),
        "verification_status": "ats_api_verified" if ats_api_verified else ("feed_verified" if feed_verified else "verified"),
        "source_type": str(source_type or identify_source_type(canonical_url))[:40],
    }
