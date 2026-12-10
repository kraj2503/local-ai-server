import json

from app.job_assistant.extraction import extract_job_fields
from app.job_assistant.job_board_parsers import (
    analyze_job_board_page,
    build_job_board_candidates_from_listing_pages,
    classify_job_board_url,
    format_job_board_detail_text,
    is_job_board_listing_url,
    parse_job_board_metadata,
)


def test_classifies_supported_listing_and_detail_urls_only():
    assert classify_job_board_url(
        "https://www.remoterocketship.com/country/worldwide/jobs/artificial-intelligence-engineer/"
    ) == ("remote_rocketship", "listing")
    assert classify_job_board_url(
        "https://dailyremote.com/remote-job/ai-engineer-6041809"
    ) == ("dailyremote", "detail")
    assert classify_job_board_url(
        "https://hirify.me/jobs/1591571-voice-ai-automation-engineer"
    ) == ("hirify", "detail")
    assert classify_job_board_url("https://example.com/jobs/123") is None
    assert classify_job_board_url("http:///go/v1/not-a-valid-host") is None
    assert not is_job_board_listing_url("https://dailyremote.com/remote-job/ai-engineer-6041809")


def test_listing_parser_extracts_only_same_provider_detail_urls_and_deduplicates():
    html = b"""
    <html><head><title>Remote AI Engineer Jobs</title></head><body>
      <nav><a href='/jobs/'>All jobs</a></nav>
      <main>
        <article><a href='/remote-job/ai-engineer-6041809?ref=search'>AI Engineer</a><p>Python and ML role</p></article>
        <article><a href='https://dailyremote.com/remote-job/applied-ai-engineer-6042079'>Applied AI Engineer</a></article>
        <article><a href='/remote-job/ai-engineer-6041809#details'>Duplicate</a></article>
        <article><a href='https://evil.example/remote-job/stolen-123'>External link</a></article>
        <article><a href='/remote-job/not-a-numeric-id'>Not a detail page</a></article>
      </main>
    </body></html>
    """
    metadata = analyze_job_board_page(html, "https://dailyremote.com/remote-ai-engineer-jobs")
    assert metadata["page_type"] == "listing"
    assert [item["url"] for item in metadata["job_links"]] == [
        "https://dailyremote.com/remote-job/ai-engineer-6041809",
        "https://dailyremote.com/remote-job/applied-ai-engineer-6042079",
    ]
    assert metadata["job_links"][0]["title"] == "AI Engineer"


def test_detail_parser_uses_json_ld_and_emits_explicit_fields():
    html = b"""
    <html><head>
      <title>AI Engineer at Acme AI | Hirify</title>
      <script type='application/ld+json'>
      {"@context":"https://schema.org","@type":"JobPosting",
       "title":"Senior AI Engineer",
       "hiringOrganization":{"@type":"Organization","name":"Acme AI"},
       "employmentType":"FULL_TIME",
       "jobLocation":{"address":{"addressLocality":"Pune","addressRegion":"Maharashtra","addressCountry":"IN"}},
       "baseSalary":{"currency":"INR","value":{"minValue":2000000,"maxValue":3000000,"unitText":"YEAR"}},
       "datePosted":"2026-12-01",
       "description":"<p>Responsibilities include building AI systems.</p><p>Requirements: Python and LangChain.</p>"}
      </script>
    </head><body><main><p>Job details</p></main></body></html>
    """
    metadata = analyze_job_board_page(
        html, "https://hirify.me/jobs/1591571-voice-ai-automation-engineer"
    )
    assert metadata["page_type"] == "detail"
    assert metadata["title"] == "Senior AI Engineer"
    assert metadata["company"] == "Acme AI"
    assert metadata["location"] == "Pune, Maharashtra, IN"
    assert metadata["employment_type"] == "FULL_TIME"
    assert "INR" in metadata["salary_text"]
    assert "Responsibilities" in metadata["_structured_description"]
    rendered = format_job_board_detail_text(metadata)
    assert "Company: Acme AI" in rendered
    assert "Job Description" in rendered


def test_fallback_title_parsing_does_not_invent_dailyremote_hidden_company():
    daily = analyze_job_board_page(
        b"<html><head><title>ML/AI Engineer (Voice Agents) at [Hidden Company]</title></head></html>",
        "https://dailyremote.com/remote-job/ml-ai-engineer-voice-agents-6042346",
    )
    assert daily["title"] == "ML/AI Engineer (Voice Agents)"
    assert daily["company"] is None

    rocket = analyze_job_board_page(
        b"<html><head><title>Machine Learning Scientist at Persist Bio - Worldwide Remote</title></head></html>",
        "https://www.remoterocketship.com/publicjobs/company/persist-bio-ai/jobs/machine-learning-scientist-worldwide-remote/",
    )
    assert rocket["title"] == "Machine Learning Scientist"
    assert rocket["company"] == "Persist Bio"


def test_listing_metadata_becomes_job_candidates():
    metadata = {
        "provider": "hirify",
        "provider_name": "Hirify",
        "page_type": "listing",
        "job_links": [
            {"url": "https://hirify.me/jobs/1591571-voice-ai-automation-engineer", "title": "Voice AI Automation Engineer", "snippet": "Build voice agents"}
        ],
    }
    payload = (
        "Source URL: https://hirify.me/en/ai-engineering-worldwide-remote-jobs\n"
        "Content type: HTML\nTitle: Remote AI Engineer jobs worldwide - Hirify\n"
        "Job board metadata: " + json.dumps(metadata) + "\n\nListing body"
    )
    assert parse_job_board_metadata(payload)["provider"] == "hirify"
    candidates = build_job_board_candidates_from_listing_pages(
        [({"url": "https://hirify.me/en/ai-engineering-worldwide-remote-jobs"}, payload)],
        max_candidates=10,
    )
    assert len(candidates) == 1
    assert candidates[0]["source_name"] == "Hirify"
    assert candidates[0]["source_type"] == "job_board"


def test_detail_metadata_is_used_by_deterministic_extraction():
    metadata = {
        "provider": "remote_rocketship",
        "provider_name": "RemoteRocketship",
        "page_type": "detail",
        "title": "AI Engineer",
        "company": "Acme AI",
        "location": "Pune, India",
        "employment_type": "FULL_TIME",
        "posted_at": "2026-12-01T10:00:00Z",
    }
    body = (
        "Company: Acme AI\nLocation: Pune, India\nEmployment Type: Full-time\n"
        "Job Description\nAbout the role\n"
        + ("Responsibilities include building production AI systems. Requirements include Python and FastAPI. " * 5)
    )
    payload = (
        "Source URL: https://www.remoterocketship.com/publicjobs/company/acme/jobs/ai-engineer/\n"
        "Content type: HTML\nTitle: AI Engineer at Acme AI - Worldwide Remote\n"
        "Job board metadata: " + json.dumps(metadata) + "\n\n" + body
    )
    fields = extract_job_fields(
        search_result={"title": "AI Engineer jobs worldwide", "url": "https://www.remoterocketship.com/publicjobs/company/acme/jobs/ai-engineer/"},
        fetched_payload=payload,
    )
    assert fields is not None
    assert fields["title"] == "AI Engineer at Acme AI - Worldwide Remote" or fields["title"] == "AI Engineer"
    assert fields["company"] == "Acme AI"
    assert fields["source_name"] == "RemoteRocketship"
    assert fields["source_type"] == "job_board"
