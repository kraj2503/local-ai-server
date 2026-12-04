from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlsplit

from app.job_assistant.normalization import canonicalize_url, make_identity_key, sha256_text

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


def extract_company(title: str, text: str) -> str | None:
    company = _capture(
        (
            r"(?:company|employer|organization)\s*[:\-]\s*([^\n|]{2,120})",
            r"(?:careers|jobs)\s+(?:at|with)\s+([A-Z][A-Za-z0-9&.,'() -]{2,90})",
        ),
        text,
    )
    if company:
        return company
    match = re.search(r"\s+(?:at|@)\s+([A-Z][A-Za-z0-9&.,'() -]{2,90})$", title)
    if match:
        return match.group(1).strip(" -")[:120]
    match = re.search(r"^([A-Z][A-Za-z0-9&.,'() -]{2,90})\s+(?:is hiring|careers|jobs)\b", title, re.I)
    return match.group(1).strip(" -")[:120] if match else None


def extract_required_skills(text: str) -> list[str]:
    normalized = f" {text.casefold()} "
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
) -> dict[str, Any] | None:
    parsed = parse_fetch_output(fetched_payload)
    if parsed is None:
        return None
    fetched_url, fetched_title, description = parsed
    title = str(search_result.get("title") or fetched_title or "").strip()
    if not title or not description or len(description) < 250:
        return None

    combined = f"{title}\n{search_result.get('snippet', '')}\n{description}"
    lower = combined.casefold()
    if any(marker in lower for marker in EXPIRED_MARKERS):
        return None
    signal_count = sum(1 for signal in JOB_SIGNALS if signal in lower)
    # Search snippets often contain the word "jobs" for category pages. Require
    # multiple body-level vacancy indicators to reduce false-positive records.
    if signal_count < 2:
        return None

    try:
        canonical_url = canonicalize_url(fetched_url)
    except ValueError:
        return None

    parsed_url = urlsplit(canonical_url)
    company = extract_company(title, description)
    location = _capture(
        (
            r"(?:job location|location|work location|office location)\s*[:\-]\s*([^\n|]{2,100})",
        ),
        description,
    )
    employment_type = _capture(
        (r"(?:employment type|job type|employment)\s*[:\-]\s*(full[ -]?time|part[ -]?time|contract|internship|temporary|permanent)",),
        description,
        100,
    )
    work_arrangement = None
    for candidate in ("Remote", "Hybrid", "On-site", "Onsite"):
        if re.search(rf"\b{re.escape(candidate)}\b", combined, re.I):
            work_arrangement = "On-site" if candidate.lower() == "onsite" else candidate
            break
    salary = _capture(
        (r"(?:salary|compensation|pay range|CTC)\s*[:\-]\s*([^\n|]{2,100})",),
        description,
        300,
    )
    experience = _capture(
        (r"(?:experience required|experience)\s*[:\-]?\s*(\d{1,2}\s*(?:-|to)\s*\d{1,2}\s*years?\+?|\d{1,2}\+?\s*years?)",),
        description,
        300,
    )
    requisition_id = _capture(
        (r"(?:requisition|req|job)\s*(?:id|number|#|no\.?)[\s:#-]*([A-Za-z0-9-]{3,40})",),
        description,
        150,
    )
    posted_raw = search_result.get("published_date")
    posted_at = None
    if isinstance(posted_raw, str) and posted_raw.strip():
        try:
            posted_at = datetime.fromisoformat(posted_raw.replace("Z", "+00:00"))
            if posted_at.tzinfo is None:
                posted_at = posted_at.replace(tzinfo=timezone.utc)
        except ValueError:
            posted_at = None

    skills = extract_required_skills(description)
    identity_key = make_identity_key(
        canonical_url=canonical_url,
        title=title,
        company=company,
        location=location,
        requisition_id=requisition_id,
    )
    return {
        "canonical_url": canonical_url,
        "application_url": canonical_url,
        "identity_key": identity_key,
        "source_domain": (parsed_url.hostname or "unknown")[:255],
        "source_name": None,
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
        },
        "content_hash": sha256_text(description),
    }
