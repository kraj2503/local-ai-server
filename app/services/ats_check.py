"""Deterministic JD keyword extraction, evidence checks and PDF parse checks for resumes.

No LLM and no invention: a JD keyword is only ever *surfaced* on a resume when the
verified career profile already contains evidence for it (same skill, exact synonym).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable

from app.job_assistant.matching import SKILL_ALIASES, STOP_WORDS
from app.job_assistant.normalization import normalize_text

_TITLE_NOISE = STOP_WORDS | {"engineer", "developer", "remote", "hybrid", "onsite", "full", "time", "part", "contract"}
# Role/filler words that are not skills; they would only create bogus "gaps".
_GENERIC = {
    "api", "apis", "integration", "integrations", "stack", "platform", "software", "system", "systems",
    "development", "engineering", "experience", "skills", "full", "senior", "junior", "lead",
    "application", "applications", "team", "product", "services", "service",
}
_LIGATURES = "\ufb00\ufb01\ufb02\ufb03\ufb04"


@dataclass(frozen=True)
class Keyword:
    label: str            # wording used by the job description
    canonical: str        # alias-normalised form
    forms: tuple[str, ...]  # every exact synonym (normalised) that proves the same skill
    weight: int           # 3 required skill, 2 title, 1 description


def canonical_form(term: str) -> str:
    normalized = normalize_text(term)
    return SKILL_ALIASES.get(normalized, normalized)


def synonym_forms(term: str) -> tuple[str, ...]:
    canonical = canonical_form(term)
    forms = {canonical, normalize_text(term)}
    forms.update(alias for alias, target in SKILL_ALIASES.items() if target == canonical)
    return tuple(sorted(f for f in forms if f))


def term_pattern(form: str) -> re.Pattern[str]:
    return re.compile(r"(?<![a-z0-9+#])" + re.escape(form) + r"(?![a-z0-9+#])")


def contains_form(normalized_text: str, forms: Iterable[str]) -> bool:
    return any(term_pattern(form).search(normalized_text) for form in forms)


def extract_job_keywords(job: dict[str, Any], extra_vocabulary: Iterable[str] = ()) -> list[Keyword]:
    """Required skills (3) > title terms (2) > known-vocabulary terms in the description (1)."""
    found: dict[str, Keyword] = {}

    def add(label: str, weight: int) -> None:
        label = str(label or "").strip()
        canonical = canonical_form(label)
        if len(canonical) < 2 or canonical in _GENERIC or (canonical in _TITLE_NOISE and weight < 3):
            return
        existing = found.get(canonical)
        if existing is None or existing.weight < weight:
            found[canonical] = Keyword(label, canonical, synonym_forms(label), weight)

    for skill in job.get("required_skills") or []:
        add(skill, 3)
    for token in normalize_text(str(job.get("title") or "")).split():
        if len(token) > 2 and token not in _TITLE_NOISE:
            add(token, 2)
    description = normalize_text(str(job.get("description") or ""))
    vocabulary = {canonical_form(term) for term in SKILL_ALIASES} | {
        canonical_form(term) for term in extra_vocabulary if str(term).strip()
    }
    for term in sorted(vocabulary):
        if len(term) > 1 and term_pattern(term).search(description):
            add(term, 1)
            continue
        # A JD may use any synonym of a vocabulary skill (e.g. "AWS" for Amazon Web Services).
        for form in synonym_forms(term):
            if form != term and len(form) > 1 and term_pattern(form).search(description):
                add(form, 1)
                break
    return sorted(found.values(), key=lambda k: (-k.weight, k.canonical))


def _iter_profile_text(profile: dict[str, Any]) -> Iterable[str]:
    yield str(profile.get("professional_headline") or "")
    yield str(profile.get("professional_summary") or "")
    for variant in (profile.get("summary_variants") or []) + (profile.get("headline_variants") or []):
        if isinstance(variant, dict):
            yield str(variant.get("text") or "")
    yield from (str(x) for x in (profile.get("skills") or []))
    for section in ("work_experience", "internships", "projects"):
        for entry in profile.get(section) or []:
            if not isinstance(entry, dict):
                continue
            for key in ("title", "name", "role", "summary", "description"):
                yield str(entry.get(key) or "")
            for key in ("achievements", "outcomes", "technologies"):
                yield from (str(x) for x in (entry.get(key) or []))
    for entry in profile.get("certifications") or []:
        if isinstance(entry, dict):
            yield str(entry.get("name") or "")


def profile_evidence(profile: dict[str, Any]) -> str:
    """Normalised corpus of everything the profile genuinely claims."""
    return normalize_text("\n".join(_iter_profile_text(profile)))


def profile_vocabulary(profile: dict[str, Any]) -> list[str]:
    terms = [str(x) for x in (profile.get("skills") or [])]
    for section in ("work_experience", "internships", "projects"):
        for entry in profile.get(section) or []:
            if isinstance(entry, dict):
                terms.extend(str(x) for x in (entry.get("technologies") or []))
    return terms


class KeywordScorer:
    """Weighted keyword relevance used to rank verbatim profile text for one job."""

    def __init__(self, profile: dict[str, Any], job: dict[str, Any], boost: Iterable[str] = ()):
        self.evidence = profile_evidence(profile)
        self.keywords = extract_job_keywords(job, profile_vocabulary(profile))
        self.backed = [k for k in self.keywords if contains_form(self.evidence, k.forms)]
        self.boost = set(boost)
        self._job_tokens = {
            t for t in normalize_text(" ".join(str(job.get(k) or "") for k in ("title", "description"))
                                      + " " + " ".join(str(x) for x in job.get("required_skills") or [])).split()
            if len(t) > 2 and t not in STOP_WORDS
        }

    def score(self, text: str) -> int:
        normalized = normalize_text(text)
        total = 0
        for keyword in self.backed:
            if contains_form(normalized, keyword.forms):
                total += keyword.weight * (5 if keyword.canonical in self.boost else 1)
        overlap = len(set(normalized.split()) & self._job_tokens)
        return total * 1000 + overlap

    def alias_surface(self, skill: str) -> str:
        """Render ``AWS (Amazon Web Services)`` when the JD uses a synonym of a profile skill."""
        normalized = normalize_text(skill)
        for keyword in self.keywords:
            # Only required skills keep the JD's own capitalisation, so only they are surfaced.
            if keyword.weight >= 3 and normalized in keyword.forms and normalize_text(keyword.label) not in normalized:
                return f"{skill} ({keyword.label})"
        return skill


@dataclass
class Coverage:
    covered: list[str] = field(default_factory=list)
    missing_backed: list[str] = field(default_factory=list)
    missing_unbacked: list[str] = field(default_factory=list)
    pct: float | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "covered": self.covered, "missing_backed": self.missing_backed,
            "missing_unbacked": self.missing_unbacked, "pct": self.pct,
        }


def coverage(resume_text: str, keywords: list[Keyword], profile: dict[str, Any]) -> Coverage:
    """Share (weighted) of JD keywords present in the resume; gaps split by profile evidence."""
    text = normalize_text(resume_text)
    evidence = profile_evidence(profile)
    result = Coverage()
    covered_weight = total_weight = 0
    for keyword in keywords:
        total_weight += keyword.weight
        if contains_form(text, keyword.forms):
            result.covered.append(keyword.label)
            covered_weight += keyword.weight
        elif contains_form(evidence, keyword.forms):
            result.missing_backed.append(keyword.label)
        else:
            result.missing_unbacked.append(keyword.label)
    if total_weight:
        result.pct = round(100.0 * covered_weight / total_weight, 1)
    return result


def parse_check(
    text: str,
    *,
    name: str,
    email: str = "",
    phone: str = "",
    headings: list[str],
    entries: list[tuple[str, str, str]] | None = None,
    expects_bullets: bool = False,
) -> dict[str, Any]:
    """Re-read extracted PDF/DOCX text the way a parser would and report what is recoverable.

    ``entries`` is (title, company_and_location, dates) per experience/education entry.
    Hard failures (name, email, headings) go to ``failures``; the rest are ``warnings``.
    """
    failures: list[str] = []
    warnings: list[str] = []
    flat = " ".join(text.split())
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    head = " ".join(lines[:3]).casefold()
    if name.casefold() not in head:
        failures.append("candidate name is not in the first three lines")
    if email and not re.search(re.escape(email), text, re.IGNORECASE):
        failures.append("email address not recoverable")
    if phone:
        digits = re.sub(r"\D", "", phone)
        if digits and digits not in re.sub(r"\D", "", text):
            warnings.append("phone number not recoverable")
    position = -1
    for heading in headings:
        match = re.search(r"(?im)^\s*" + re.escape(heading) + r"\s*$", text)
        if not match:
            failures.append(f"section heading '{heading}' not found as its own line")
            continue
        if match.start() < position:
            failures.append(f"section heading '{heading}' is out of order")
        position = max(position, match.start())
    for title, where, dates in entries or []:
        t, w, d = " ".join(title.split()), " ".join(where.split()), " ".join(dates.split())
        ti = flat.find(t)
        wi = flat.find(w, max(ti, 0)) if w else 0
        if ti < 0 or (w and wi < 0) or (d and d not in flat):
            warnings.append(f"entry '{t[:40]}' not fully recoverable")
        elif w and not 0 <= wi - ti <= len(t) + 8:
            warnings.append(f"entry '{t[:40]}' title and company are not adjacent")
    if "(cid:" in text:
        warnings.append("font glyphs extracted as (cid:N)")
    if any(ch in text for ch in _LIGATURES):
        warnings.append("ligature glyphs present in extracted text")
    if expects_bullets and "\u2022" not in text and not re.search(r"(?m)^\s*-\s", text):
        warnings.append("bullet characters not extracted as '•' or '-'")
    return {"passed": not failures, "failures": failures, "warnings": warnings}
