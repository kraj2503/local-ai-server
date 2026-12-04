from app.job_assistant.extraction import (
    extract_company,
    extract_job_fields,
    extract_required_skills,
    parse_fetch_output,
)


SAMPLE_TEXT = """Company: Example Labs
Location: Pune, India
Employment Type: Full-time
Experience Required: 2-4 years

About the role
We are looking for an AI Engineer to build production systems. Responsibilities include designing APIs, working with Python and FastAPI, and deploying services. Requirements include strong Python skills, PostgreSQL, Docker and experience with LLM applications. Apply now using the company careers portal.
"""


def test_parse_fetch_output_reads_existing_web_fetch_envelope():
    payload = (
        "Source URL: https://jobs.example.com/role/1\n"
        "Content type: HTML\nTitle: AI Engineer\n\n"
        + SAMPLE_TEXT
    )
    result = parse_fetch_output(payload)
    assert result is not None
    assert result[0] == "https://jobs.example.com/role/1"
    assert result[1] == "AI Engineer"
    assert "Responsibilities" in result[2]


def test_extraction_keeps_only_explicitly_identified_fields_and_skills():
    fields = extract_job_fields(
        search_result={
            "title": "AI Engineer at Example Labs",
            "url": "https://jobs.example.com/role/1?utm_source=google",
            "snippet": "AI Engineer opening in Pune",
            "published_date": "2026-12-01T10:00:00Z",
        },
        fetched_payload=(
            "Source URL: https://jobs.example.com/role/1\n"
            "Content type: HTML\nTitle: AI Engineer\n\n"
            + SAMPLE_TEXT
        ),
    )
    assert fields is not None
    assert fields["title"] == "AI Engineer at Example Labs"
    assert fields["company"] == "Example Labs"
    assert fields["location"] == "Pune, India"
    assert "Python" in fields["required_skills"]
    assert fields["canonical_url"] == "https://jobs.example.com/role/1"
    assert fields["posted_at"].year == 2026


def test_extraction_rejects_fetch_errors_and_non_job_pages():
    assert parse_fetch_output("Web fetch failed: HTTP 404.") is None
    fields = extract_job_fields(
        search_result={"title": "AI news", "url": "https://example.com/news"},
        fetched_payload=(
            "Source URL: https://example.com/news\nContent type: HTML\n"
            "Title: AI news\n\nA general article with no vacancy information. " * 20
        ),
    )
    assert fields is None


def test_company_and_skill_extraction_are_literal_only():
    assert extract_company("Role at Example Corp", "Some description") == "Example Corp"
    assert set(extract_required_skills("We use Python, SQL and Docker.")) == {
        "Python", "SQL", "Docker"
    }


def test_extraction_rejects_explicitly_expired_vacancies():
    fields = extract_job_fields(
        search_result={
            "title": "AI Engineer at Example Labs",
            "url": "https://jobs.example.com/role/1",
            "snippet": "AI Engineer opening",
        },
        fetched_payload=(
            "Source URL: https://jobs.example.com/role/1\n"
            "Content type: HTML\nTitle: AI Engineer\n\n"
            + SAMPLE_TEXT
            + " This job is no longer available."
        ),
    )
    assert fields is None
