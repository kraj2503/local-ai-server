from app.job_assistant.query_planner import build_job_search_queries
from app.schemas.career_profile import CareerProfileData


def test_query_plan_is_profile_led_bounded_and_includes_ats_startups_funding_and_compensation():
    profile = CareerProfileData.model_validate({
        "professional_headline": "AI Engineer",
        "skills": ["Python", "LangGraph", "FastAPI", "PostgreSQL", "Docker", "RAG"],
        "preferences": {
            "preferred_titles": ["AI Engineer", "ML Engineer", "Backend Engineer"],
            "preferred_locations": ["Pune", "Remote"],
            "industries": ["SaaS", "FinTech"],
        },
    })
    queries = build_job_search_queries(profile)
    assert 15 <= len(queries) <= 17
    assert any('"AI Engineer" jobs Pune' in query for query in queries)
    assert any("site:boards.greenhouse.io" in query for query in queries)
    assert any("startup" in query for query in queries)
    assert any("funding" in query or "raised" in query for query in queries)
    assert any("salary" in query or "compensation" in query for query in queries)
    assert len(queries) == len(set(queries))
