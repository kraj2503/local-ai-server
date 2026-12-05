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


def _normalize_skill(value: str) -> str:
    normalized = normalize_text(value)
    return SKILL_ALIASES.get(normalized, normalized)


STOP_WORDS = {
    "and", "or", "the", "for", "with", "from", "to", "of", "in", "on",
    "at", "a", "an", "engineer", "developer", "specialist", "senior", "junior",
    "lead", "staff", "principal", "associate", "manager", "architect",
}


def _profile_skill_names(profile: dict[str, Any]) -> set[str]:
    skills = set(profile.get("skills") or [])
    for section in ("work_experience", "internships"):
        for item in profile.get(section) or []:
            skills.update(item.get("technologies") or [])
    for item in profile.get("projects") or []:
        skills.update(item.get("technologies") or [])
    return {_normalize_skill(item) for item in skills if isinstance(item, str) and item.strip()}


def _tokens(value: str | None) -> set[str]:
    return {
        token for token in normalize_text(value).split()
        if len(token) > 1 and token not in STOP_WORDS
    }


def calculate_job_match(
    profile: dict[str, Any],
    job: dict[str, Any],
    *,
    profile_revision: int,
) -> dict[str, Any]:
    """Deterministic, explainable matching; never invents profile facts."""
    preferences = profile.get("preferences") or {}
    candidate_skills = _profile_skill_names(profile)
    required_skills = {
        _normalize_skill(item): item
        for item in (job.get("required_skills") or [])
        if isinstance(item, str) and item.strip()
    }
    matched_normalized = sorted(set(required_skills) & candidate_skills)
    matched_skills = [required_skills[item] for item in matched_normalized]
    missing_skills = [
        required_skills[item]
        for item in sorted(set(required_skills) - candidate_skills)
    ]

    weights: dict[str, int] = {}
    component_scores: dict[str, float] = {}
    reasons: list[str] = []

    if required_skills:
        weights["skills"] = 60
        component_scores["skills"] = len(matched_skills) / len(required_skills)
        if matched_skills:
            reasons.append(f"Matches {len(matched_skills)} of {len(required_skills)} identified job skills.")
        else:
            reasons.append("No identified job skills were found in the verified profile.")

    preferred_titles = preferences.get("preferred_titles") or []
    if not preferred_titles and profile.get("professional_headline"):
        preferred_titles = [profile["professional_headline"]]
    title = str(job.get("title") or "")
    if preferred_titles:
        title_tokens = _tokens(title)
        best_ratio = 0.0
        best_title = None
        for preferred in preferred_titles:
            candidate_tokens = _tokens(str(preferred))
            if not candidate_tokens:
                continue
            ratio = len(candidate_tokens & title_tokens) / len(candidate_tokens)
            if ratio > best_ratio:
                best_ratio = ratio
                best_title = str(preferred)
        weights["title"] = 25
        component_scores["title"] = best_ratio
        if best_ratio >= 0.5:
            reasons.append(f"Job title overlaps with preferred role '{best_title}'.")
        else:
            reasons.append("Job title has limited keyword overlap with preferred roles.")

    preferred_locations = preferences.get("preferred_locations") or []
    if preferred_locations:
        weights["location"] = 10
        job_location_text = normalize_text(
            " ".join(
                str(value or "")
                for value in (job.get("location"), job.get("description"))
            )
        )
        location_match = any(
            normalize_text(location) and normalize_text(location) in job_location_text
            for location in preferred_locations
        )
        component_scores["location"] = 1.0 if location_match else 0.0
        reasons.append(
            "Job location matches a preferred location."
            if location_match
            else "No preferred location was explicitly identified in the listing."
        )

    experience_preference = normalize_text(preferences.get("experience_level"))
    experience_text = normalize_text(job.get("experience_required"))
    if experience_preference:
        weights["experience"] = 5
        preference_tokens = _tokens(experience_preference)
        actual_tokens = _tokens(experience_text)
        ratio = (
            len(preference_tokens & actual_tokens) / len(preference_tokens)
            if preference_tokens and actual_tokens
            else 0.0
        )
        component_scores["experience"] = ratio
        if ratio:
            reasons.append("Experience requirement has keyword overlap with your preference.")
        else:
            reasons.append("Experience requirement could not be confirmed as aligned.")

    if not weights:
        raw_score = 0
        reasons.append("Add preferred job titles or skills to enable meaningful matching.")
    else:
        denominator = sum(weights.values())
        raw_score = round(
            sum(weights[key] * component_scores.get(key, 0.0) for key in weights)
            / denominator
            * 100
        )

    # A title-only match is not evidence of technical fit. Likewise, one or two
    # extracted requirements are too little evidence to justify a strong match.
    # Keep the numeric score useful, but cap it and make the limitation explicit.
    skill_evidence_count = len(required_skills)
    score_cap = None
    if skill_evidence_count == 0:
        score_cap = 49
        reasons.insert(
            0, "Match confidence is limited: no required skills were identified in the vacancy."
        )
    elif skill_evidence_count < 3:
        score_cap = 74
        reasons.insert(
            0, f"Match confidence is limited: only {skill_evidence_count} required skill(s) were identified."
        )

    score = min(raw_score, score_cap) if score_cap is not None else raw_score
    evidence_level = (
        "low" if skill_evidence_count == 0
        else "limited" if skill_evidence_count < 3
        else "adequate"
    )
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
            "method": "deterministic_keyword_overlap_v2",
        },
    }
