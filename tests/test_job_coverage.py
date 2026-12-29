from app.job_assistant.ats_boards import board_from_url, location_acceptable, parse_board_jobs
from app.job_assistant.query_planner import build_job_search_queries
from app.job_assistant.role_match import seniority_rank, title_matches_preferences
from app.schemas.career_profile import CareerProfileData

PREFERRED = ["Ai engineer", "software engineer", "fullstack developer"]


def test_role_variants_match_preferred_titles():
    for title in ["Full Stack Developer", "Senior Full-Stack Engineer", "Machine Learning Engineer",
                  "GenAI Engineer", "Software Development Engineer II", "Backend Software Engineer",
                  "Python Developer", "AI/ML Engineer", "SDE 2"]:
        assert title_matches_preferences(title, PREFERRED), title


def test_unrelated_or_too_senior_titles_do_not_match():
    for title in ["Sales Engineer", "Hardware Engineer", "Marketing Manager", "Solutions Architect",
                  "Staff Software Engineer", "Principal AI Engineer", "Applied AI Architect",
                  "IT Systems Engineer", "Regional Vice President"]:
        assert not title_matches_preferences(title, PREFERRED), title
    assert seniority_rank("Senior Software Engineer") == 1
    assert seniority_rank("Software Engineer") == 0


def test_location_filter_keeps_india_and_open_remote_only():
    prefs = ["pune", "Bengaluru", "remote india"]
    for loc in ["Bengaluru, India", "Pune, Maharashtra", "Remote - India", "Remote", "Remote, Global", "", "Hyderabad, IND"]:
        assert location_acceptable(loc, prefs), loc
    for loc in ["San Francisco, CA", "Remote - California", "Remote, United States", "London, UK", "Remote - EMEA"]:
        assert not location_acceptable(loc, prefs), loc


def test_board_parsers_build_stable_urls():
    gh = parse_board_jobs("greenhouse", "acme", {"jobs": [{"id": 7, "title": "SWE", "location": {"name": "Pune"}}]})
    assert gh == [{"title": "SWE", "location": "Pune", "url": "https://boards.greenhouse.io/acme/jobs/7"}]
    lv = parse_board_jobs("lever", "acme", [{"id": "abc-123", "text": "SWE", "categories": {"location": "Pune"}, "workplaceType": "remote"}])
    assert lv[0]["url"] == "https://jobs.lever.co/acme/abc-123" and "Remote" in lv[0]["location"]
    ash = parse_board_jobs("ashby", "acme", {"jobs": [{"id": "x1", "title": "SWE", "isRemote": True, "location": ""}]})
    assert ash[0]["url"] == "https://jobs.ashbyhq.com/acme/x1" and ash[0]["location"] == "Remote"
    assert parse_board_jobs("greenhouse", "acme", "garbage") == []


def test_board_from_url():
    assert board_from_url("https://boards.greenhouse.io/stripe/jobs/123") == ("greenhouse", "stripe")
    assert board_from_url("https://jobs.lever.co/palantir/abcd") == ("lever", "palantir")
    assert board_from_url("https://example.com/stripe/jobs/1") is None


def test_query_plan_covers_every_title_and_india_sources():
    profile = CareerProfileData.model_validate({
        "professional_headline": "Software Developer",
        "preferences": {"preferred_titles": PREFERRED, "preferred_locations": ["pune", "Bengaluru"]},
    })
    queries = build_job_search_queries(profile)
    assert len(queries) <= 40 and len(set(queries)) == len(queries)
    joined = "\n".join(queries)
    for title in PREFERRED:
        assert f'"{title}" jobs pune hiring now' in queries and f'"{title}" jobs Bengaluru hiring now' in queries
    assert "site:instahyre.com" in joined and "site:hirist.tech" in joined and "Entrackr" in joined


def test_smartrecruiters_and_roundup_parsing():
    from app.job_assistant.ats_boards import _slug_variants
    from app.job_assistant.sources import extract_roundup_companies

    sr = parse_board_jobs("smartrecruiters", "swiggy", {"content": [
        {"id": "743", "name": "Software Engineer", "location": {"city": "Bengaluru", "country": "in"}}]})
    assert sr == [{"title": "Software Engineer", "location": "Bengaluru, in", "url": "https://jobs.smartrecruiters.com/swiggy/743"}]
    assert board_from_url("https://jobs.smartrecruiters.com/swiggy/743-software-engineer") == ("smartrecruiters", "swiggy")
    assert _slug_variants("Acme Technologies Pvt Ltd") == ["acme"] or "acme" in _slug_variants("Acme Technologies Pvt Ltd")
    assert extract_roundup_companies({"title": "From Boldfit To Origin — Indian Startups Raised Over $236 Mn This Week"}) == ["Boldfit", "Origin"]
    assert extract_roundup_companies({"title": "Stripe raises $1B"}) == []
