from __future__ import annotations

import re
from typing import Any

from app.job_assistant.normalization import normalize_text

SKILL_ALIASES = {
    "llm": "large language models",
    "large language model": "large language models",
    "large language models": "large language models",
    "nlp": "natural language processing",
    "natural language processing": "natural language processing",
    "ml": "machine learning",
    "machine learning": "machine learning",
    "aws": "amazon web services",
    "amazon web services": "amazon web services",
    "gcp": "google cloud platform",
    "google cloud": "google cloud platform",
    "google cloud platform": "google cloud platform",
    "nodejs": "node.js",
    "reactjs": "react",
}

STOP_WORDS = {
    "and", "or", "the", "for", "with", "from", "to", "of", "in", "on",
    "at", "a", "an", "engineer", "developer", "specialist", "senior", "junior",
    "lead", "staff", "principal", "associate", "manager", "architect",
}


def _normalize_skill(value: str) -> str:
    normalized = normalize_text(value)
    return SKILL_ALIASES.get(normalized, normalized)


def _profile_skill_names(profile: dict[str, Any]) -> set[str]:
    skills = set(profile.get("skills") or [])
    for section in ("work_experience", "internships"):
        for item in profile.get(section) or []:
            skills.update(item.get("technologies") or [])
    for item in profile.get("projects") or []:
        skills.update(item.get("technologies") or [])
    return {_normalize_skill(item) for item in skills if isinstance(item, str) and item.strip()}


def _tokens(value: str | None) -> set[str]:
    from app.job_assistant.role_match import normalize_role_text

    return {
        token for token in normalize_role_text(value).split()
        if len(token) > 1 and token not in STOP_WORDS
    }


def _contains_preference(preferences: list[str], value: str | None) -> bool:
    haystack = normalize_text(value)
    return any(normalize_text(item) in haystack for item in preferences if normalize_text(item))


def _salary_floor(salary_text: str | None) -> int | None:
    """Return a conservative annual salary floor, or None when units are unclear.

    Supports explicit annual INR/INR-lakh and USD ranges. Unknown or hourly/monthly
    values are deliberately left unparsed rather than guessed.
    """
    if not salary_text:
        return None
    text = normalize_text(salary_text)
    if any(term in text for term in ("per hour", "/hr", "hourly", "per month", "/month", "monthly")):
        return None
    numbers = re.findall(r"\d+(?:,\d{3})*(?:\.\d+)?", text)
    if not numbers:
        return None
    values = [float(item.replace(",", "")) for item in numbers]
    if any(term in text for term in ("lpa", "lakhs", "lakh", "lac", "inr")) or "₹" in salary_text:
        multiplier = 100000 if any(term in text for term in ("lpa", "lakhs", "lakh", "lac")) else 1
    elif "usd" in text or "$" in salary_text:
        multiplier = 1
    else:
        return None
    annual_values = [value * multiplier for value in values]
    return int(min(annual_values)) if annual_values else None


def calculate_job_match(
    profile: dict[str, Any],
    job: dict[str, Any],
    *,
    profile_revision: int,
) -> dict[str, Any]:
    """Deterministic, explainable matching; only verified profile/listing data is used."""
    preferences = profile.get("preferences") or {}
    candidate_skills = _profile_skill_names(profile)
    required_skills = {
        _normalize_skill(item): item
        for item in (job.get("required_skills") or [])
        if isinstance(item, str) and item.strip()
    }
    matched_normalized = sorted(set(required_skills) & candidate_skills)
    matched_skills = [required_skills[item] for item in matched_normalized]
    missing_skills = [required_skills[item] for item in sorted(set(required_skills) - candidate_skills)]

    weights: dict[str, int] = {}
    component_scores: dict[str, float] = {}
    reasons: list[str] = []
    hard_filter_failures: list[str] = []

    excluded_companies = preferences.get("excluded_companies") or []
    company = str(job.get("company") or "")
    if company and any(normalize_text(company) == normalize_text(item) for item in excluded_companies):
        hard_filter_failures.append("Company is on your excluded-company list.")

    preferred_arrangements = preferences.get("work_arrangements") or []
    arrangement = str(job.get("work_arrangement") or "")
    if preferred_arrangements and arrangement:
        preferred = {_normalize_skill(item) for item in preferred_arrangements}
        actual = _normalize_skill(arrangement)
        aliases = {"remote": "remote", "work from home": "remote", "wfh": "remote",
                   "hybrid": "hybrid", "on site": "onsite", "on-site": "onsite",
                   "onsite": "onsite", "office": "onsite"}
        preferred_normalized = {aliases.get(item, item) for item in preferred}
        actual_normalized = aliases.get(actual, actual)
        arrangement_match = actual_normalized in preferred_normalized
        weights["work_arrangement"] = 10
        component_scores["work_arrangement"] = 1.0 if arrangement_match else 0.0
        if not arrangement_match:
            hard_filter_failures.append(f"Work arrangement '{arrangement}' does not match your preferred arrangements.")
        else:
            reasons.append("Work arrangement matches your preference.")
    elif preferred_arrangements:
        reasons.append("Work arrangement is not stated; no mismatch was assumed.")

    minimum_salary = preferences.get("minimum_salary")
    salary_currency = str(preferences.get("salary_currency") or "INR").upper()
    salary_floor = _salary_floor(job.get("salary_text"))
    salary_currency_known = bool(job.get("salary_text") and (
        salary_currency == "INR" and any(x in str(job.get("salary_text")).casefold() for x in ("inr", "₹", "lpa", "lakh", "lac"))
        or salary_currency == "USD" and ("usd" in str(job.get("salary_text")).casefold() or "$" in str(job.get("salary_text")))
    ))
    if minimum_salary is not None:
        if salary_floor is not None and salary_currency_known:
            salary_match = salary_floor >= int(minimum_salary)
            weights["salary"] = 10
            component_scores["salary"] = 1.0 if salary_match else 0.0
            if not salary_match:
                hard_filter_failures.append("Published salary floor is below your minimum salary.")
            else:
                reasons.append("Published salary range meets your minimum salary.")
        else:
            reasons.append("Salary could not be compared reliably with your minimum; no penalty was applied.")

    if required_skills:
        weights["skills"] = 50
        component_scores["skills"] = len(matched_skills) / len(required_skills)
        reasons.append(
            f"Matches {len(matched_skills)} of {len(required_skills)} identified job skills."
            if matched_skills else "No identified job skills were found in the verified profile."
        )

    preferred_titles = preferences.get("preferred_titles") or []
    if not preferred_titles and profile.get("professional_headline"):
        preferred_titles = [profile["professional_headline"]]
    title = str(job.get("title") or "")
    if preferred_titles:
        title_tokens = _tokens(title)
        best_ratio = 0.0
        best_title = None
        for preferred_title in preferred_titles:
            candidate_tokens = _tokens(str(preferred_title))
            if not candidate_tokens:
                continue
            ratio = len(candidate_tokens & title_tokens) / len(candidate_tokens)
            if ratio > best_ratio:
                best_ratio, best_title = ratio, str(preferred_title)
        weights["title"] = 20
        component_scores["title"] = best_ratio
        reasons.append(
            f"Job title overlaps with preferred role '{best_title}'."
            if best_ratio >= 0.5 else "Job title has limited keyword overlap with preferred roles."
        )

    preferred_locations = preferences.get("preferred_locations") or []
    if preferred_locations:
        job_location_text = " ".join(str(value or "") for value in (job.get("location"), job.get("description")))
        location_match = _contains_preference(preferred_locations, job_location_text)
        weights["location"] = 10
        component_scores["location"] = 1.0 if location_match else 0.0
        reasons.append("Job location matches a preferred location." if location_match else
                       "No preferred location was explicitly identified in the listing.")

    industries = preferences.get("industries") or []
    if industries:
        industry_text = " ".join(str(value or "") for value in (
            job.get("industry"), job.get("title"), job.get("company"), job.get("description")
        ))
        industry_match = _contains_preference(industries, industry_text)
        weights["industry"] = 5
        component_scores["industry"] = 1.0 if industry_match else 0.0
        reasons.append("Listing contains a preferred industry keyword." if industry_match else
                       "Preferred industry was not explicitly identifiable in the listing.")

    experience_preference = normalize_text(preferences.get("experience_level"))
    experience_text = normalize_text(job.get("experience_required"))
    if experience_preference:
        preference_tokens = _tokens(experience_preference)
        actual_tokens = _tokens(experience_text)
        ratio = len(preference_tokens & actual_tokens) / len(preference_tokens) if preference_tokens and actual_tokens else 0.0
        weights["experience"] = 5
        component_scores["experience"] = ratio
        reasons.append("Experience requirement has keyword overlap with your preference." if ratio else
                       "Experience requirement could not be confirmed as aligned.")

    if not weights:
        raw_score = 0
        reasons.append("Add preferred job titles or skills to enable meaningful matching.")
    else:
        total_weight = sum(weights.values())
        raw_score = round(sum(weights[key] * component_scores.get(key, 0.0) for key in weights) / total_weight * 100)

    skill_evidence_count = len(required_skills)
    score_cap = 49 if skill_evidence_count == 0 else 74 if skill_evidence_count < 3 else None
    if score_cap is not None:
        reasons.insert(0, "Match confidence is limited: no required skills were identified in the vacancy." if skill_evidence_count == 0 else
                       f"Match confidence is limited: only {skill_evidence_count} required skill(s) were identified.")

    score = 0 if hard_filter_failures else min(raw_score, score_cap) if score_cap is not None else raw_score
    if hard_filter_failures:
        reasons[0:0] = hard_filter_failures
    evidence_level = "low" if skill_evidence_count == 0 else "limited" if skill_evidence_count < 3 else "adequate"
    category = "strong_match" if score >= 75 else "possible_match" if score >= 50 else "poor_match"
    return {
        "profile_revision": profile_revision,
        "score": score,
        "category": category,
        "matched_skills": matched_skills,
        "missing_skills": missing_skills,
        "reasons": reasons,
        "scoring_evidence": {
            "weights": weights,
            "component_scores": component_scores,
            "identified_required_skill_count": skill_evidence_count,
            "verified_profile_skill_count": len(candidate_skills),
            "raw_score_before_evidence_cap": raw_score,
            "score_cap_applied": score_cap,
            "evidence_level": evidence_level,
            "hard_filter_failures": hard_filter_failures,
            "method": "deterministic_profile_aware_v3",
        },
    }
