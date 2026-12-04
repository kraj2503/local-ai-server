from app.job_assistant.matching import calculate_job_match


def test_job_match_returns_transparent_skill_evidence_and_missing_skills():
    profile = {
        "professional_headline": "AI Engineer",
        "skills": ["Python", "LangGraph", "FastAPI"],
        "work_experience": [],
        "internships": [],
        "projects": [],
        "preferences": {
            "preferred_titles": ["AI Engineer", "ML Engineer"],
            "preferred_locations": ["Pune, India"],
            "experience_level": None,
        },
    }
    job = {
        "title": "AI Engineer",
        "location": "Pune, India",
        "description": "Build AI systems with Python and LangGraph.",
        "required_skills": ["Python", "LangGraph", "Docker"],
        "experience_required": None,
    }

    result = calculate_job_match(profile, job, profile_revision=4)

    assert result["profile_revision"] == 4
    assert result["matched_skills"] == ["LangGraph", "Python"]
    assert result["missing_skills"] == ["Docker"]
    assert 0 <= result["score"] <= 100
    assert result["category"] in {"strong_match", "possible_match", "poor_match"}
    assert result["scoring_evidence"]["method"] == "deterministic_keyword_overlap_v1"
    assert any("preferred location" in reason.lower() for reason in result["reasons"])


def test_job_match_does_not_invent_fit_when_profile_has_no_matching_fields():
    profile = {
        "professional_headline": None,
        "skills": [],
        "work_experience": [],
        "internships": [],
        "projects": [],
        "preferences": {"preferred_titles": [], "preferred_locations": []},
    }
    job = {
        "title": "Backend Engineer",
        "location": "Bengaluru",
        "description": "Python and PostgreSQL required.",
        "required_skills": ["Python", "PostgreSQL"],
    }
    result = calculate_job_match(profile, job, profile_revision=0)
    assert result["score"] == 0
    assert result["matched_skills"] == []
    assert result["missing_skills"] == ["PostgreSQL", "Python"]
