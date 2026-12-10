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
    assert 15 <= len(queries) <= 40
    assert any('"AI Engineer" jobs Pune' in query for query in queries)
    assert any("site:boards.greenhouse.io" in query for query in queries)
    assert any("site:myworkdayjobs.com" in query for query in queries)
    assert any("Anthropic" in query and "OpenAI" in query for query in queries)
    assert any("startup" in query for query in queries)
    assert any("funding" in query or "raised" in query for query in queries)
    assert any("salary" in query or "compensation" in query for query in queries)
    assert len(queries) == len(set(queries))



def test_query_plan_includes_worldwide_roles_without_treating_preferred_location_as_a_filter():
    profile = CareerProfileData.model_validate({
        "professional_headline": "AI Engineer",
        "skills": ["Python", "LangGraph", "FastAPI"],
        "preferences": {
            "preferred_titles": ["AI Engineer", "ML Engineer"],
            "preferred_locations": ["Pune"],
        },
    })
    queries = build_job_search_queries(profile)
    assert any("worldwide" in query.casefold() for query in queries)
    assert any("remote" in query.casefold() and "work from anywhere" in query.casefold() for query in queries)
    assert any("Pune" in query for query in queries)
    assert not any("jobs India" in query or "hiring India" in query for query in queries)
