from app.job_assistant.extraction import (
    detect_expired_marker,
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


def test_company_extraction_uses_only_explicit_labels_or_clear_title_suffixes():
    assert extract_company("Role at Example Corp", "Some description") == "Example Corp"
    assert extract_company("Software Engineer, Build Performance @ Render - Jobs", "") == "Render"
    assert extract_company(
        "Software Engineer",
        "Employer: Example Labs\nWe offer competitive benefits.",
    ) == "Example Labs"
    assert extract_company(
        "Software Engineer",
        "We offer employer-paid medical coverage and dental benefits.",
    ) is None


def test_required_skills_must_be_supported_by_an_explicit_requirements_section():
    assert extract_required_skills("We use Python, SQL and Docker.") == []
    assert set(extract_required_skills(
        "Requirements include Python, SQL and Docker. Responsibilities include building APIs."
    )) == {"Python", "SQL", "Docker"}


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


def test_extraction_rejects_generic_job_search_landing_pages_even_when_they_contain_job_copy():
    payload = (
        "Source URL: https://simplyhired.co.in/search?l=pune&q=ai+engineer\n"
        "Content type: HTML\nTitle: AI Engineer Jobs in Pune\n\n"
        + SAMPLE_TEXT * 4
    )
    assert extract_job_fields(
        search_result={"title": "AI Engineer Jobs in Pune", "url": "https://simplyhired.co.in/search"},
        fetched_payload=payload,
    ) is None


def test_extraction_requires_an_identifiable_employer():
    payload = (
        "Source URL: https://jobs.example.com/role/1\nContent type: HTML\nTitle: AI Engineer\n\n"
        + SAMPLE_TEXT.replace("Company: Example Labs\n", "")
    )
    assert extract_job_fields(
        search_result={"title": "AI Engineer", "url": "https://jobs.example.com/role/1"},
        fetched_payload=payload,
    ) is None


def test_ats_api_verified_vacancy_can_be_saved_without_guessing_employer_name():
    payload = (
        "Source URL: https://boards.greenhouse.io/example/jobs/12345\n"
        "Content type: ATS JSON\nTitle: AI Engineer\n\n"
        "ATS API verified: greenhouse\nLocation: Pune, India\nJob Description\n"
        "Responsibilities: Build production AI systems. "
        "Requirements: Python, FastAPI, PostgreSQL. " * 8
    )
    fields = extract_job_fields(
        search_result={"title": "Example jobs", "url": "https://boards.greenhouse.io/example/jobs/12345"},
        fetched_payload=payload,
    )
    assert fields is not None
    assert fields["title"] == "AI Engineer"
    assert fields["company"] is None
    assert fields["verification_status"] == "ats_api_verified"
    assert fields["source_type"] == "ats_greenhouse"



def test_extraction_rejects_job_aggregator_category_title_even_if_page_contains_job_copy():
    payload = (
        "Source URL: https://simplyhired.co.in/jobs/pune-ai-engineer\n"
        "Content type: HTML\nTitle: Pune, Maharashtra AI Engineer Jobs - 2,733 Open Jobs Today\n\n"
        + SAMPLE_TEXT * 4
    )
    assert extract_job_fields(
        search_result={
            "title": "Pune, Maharashtra AI Engineer Jobs - 2,733 Open Jobs Today",
            "url": "https://simplyhired.co.in/jobs/pune-ai-engineer",
        },
        fetched_payload=payload,
    ) is None


def test_unlabelled_disclaimer_text_is_not_used_as_location():
    payload = (
        "Source URL: https://jobs.example.com/role/2\n"
        "Content type: HTML\nTitle: AI Engineer\n\n"
        "Responsibilities: Build reliable AI systems. " * 10
        + "Requirements: Python and FastAPI.\n"
        + "Please review our Job Applicant · Remote-US-WA"
    )
    fields = extract_job_fields(
        search_result={"title": "AI Engineer at Example Labs", "url": "https://jobs.example.com/role/2"},
        fetched_payload=payload,
    )
    assert fields is not None
    assert fields["location"] is None


def test_structured_job_feed_is_accepted_with_attribution_and_original_apply_url():
    listing_url = "https://himalayas.app/companies/example-labs/jobs/ai-engineer"
    application_url = "https://jobs.example-labs.com/apply/123"
    description = (
        "Source URL: " + listing_url + "\n"
        "Content type: Job feed\n"
        "Title: AI Engineer\n\n"
        "Source attribution: Original job-board listing\n"
        "Company: Example Labs\n"
        "Location: Remote — India eligible\n"
        "Salary: INR 3000000–4500000 (annual)\n"
        "Work arrangement: Remote\n"
        "Job Description\n\n"
        + ("Build production AI systems using Python and FastAPI. " * 8)
    )
    fields = extract_job_fields(
        search_result={
            "title": "AI Engineer", "url": listing_url,
            "application_url": application_url,
            "source_name": "Himalayas", "source_type": "remote_job_board",
            "_provider_id": "example-guid", "_attribution": "Himalayas",
        },
        fetched_payload=description,
    )
    assert fields is not None
    assert fields["company"] == "Example Labs"
    assert fields["canonical_url"] == listing_url
    assert fields["application_url"] == application_url
    assert fields["source_name"] == "Himalayas"
    assert fields["source_type"] == "remote_job_board"
    assert fields["verification_status"] == "feed_verified"
    assert fields["extraction_evidence"]["source_attribution"] == "Himalayas"


def test_expiry_detection_returns_only_explicit_closure_phrases():
    assert detect_expired_marker("This JOB is no longer available.") == "this job is no longer available"
    assert detect_expired_marker("Applications are closed for this role.") == "applications are closed"


def test_expiry_detection_ignores_general_discussion_of_old_job_postings():
    text = (
        "Our careers blog explains how employers manage old job postings. "
        "Some positions may have been filled in previous hiring cycles."
    )
    assert detect_expired_marker(text) is None


def test_listing_page_titles_are_rejected():
    from app.job_assistant.extraction import looks_like_listing_page_title as junk

    for title, company in [
        ("Remote Software Developer Jobs - Crossover", "Remote Software Developer"),
        ("Best Remote Software Engineer Jobs 2026 | Built In", None),
        ("Remote AI Engineer Jobs (Work From Anywhere) — TrulyRemote Dev", None),
        ("full stack web developer Remote Jobs | Remotive.com", None),
        ("Remote Fullstack Developer jobs worldwide - work from anywhere | Hirify", None),
        ("Javascript developer, reactjs, node.js, redux jobs | Dice.com", None),
        ("Remote Software Engineer Jobs | Top Companies Hiring Now - Contra", None),
        ("Remote Freelance AI Developer Jobs [Dec 2026] | Toptal®", None),
        ("AI Engineer - Jobs at Alstom", None),
        ("Pune, Maharashtra Ai engineer Jobs - 2733 Open Jobs Today", None),
    ]:
        assert junk(title), title


def test_real_vacancy_titles_are_kept():
    from app.job_assistant.extraction import looks_like_listing_page_title as junk

    for title, company in [
        ("Principal AI Engineer (NLP & GenAI) - Careers - Vertical Magazine", "Vertical Magazine"),
        ("AI Analyst - Careers - Array Ventures", "Array Ventures"),
        ("Senior Software Engineer", "Acme"),
        ("Software Engineer - Acme Corp", "Acme Corp"),
        ("Backend Developer (Python) | Stripe", "Stripe"),
        ("Jobs Platform Engineer - Acme", "Acme"),
    ]:
        assert not junk(title), title
