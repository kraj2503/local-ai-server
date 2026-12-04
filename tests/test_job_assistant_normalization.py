import pytest

from app.job_assistant.normalization import (
    canonicalize_url,
    make_identity_key,
    normalize_text,
)


def test_canonicalize_url_removes_tracking_and_fragment_but_keeps_job_id():
    actual = canonicalize_url(
        "HTTPS://WWW.Example.com/jobs/123/?utm_source=mail&jobId=123&fbclid=abc#apply"
    )
    assert actual == "https://example.com/jobs/123?jobId=123"


def test_canonicalize_url_rejects_non_http_and_embedded_credentials():
    with pytest.raises(ValueError):
        canonicalize_url("javascript:alert(1)")
    with pytest.raises(ValueError):
        canonicalize_url("https://user:pass@example.com/jobs/1")


def test_identity_key_deduplicates_same_employer_role_and_location_across_sources():
    first = make_identity_key(
        canonical_url="https://board.example/job/1",
        title="Senior AI Engineer",
        company="Example Labs",
        location="Pune, India",
    )
    second = make_identity_key(
        canonical_url="https://careers.example.com/openings/88",
        title="Senior AI Engineer",
        company=" example labs ",
        location="Pune India",
    )
    assert first == second


def test_normalize_text_is_case_and_punctuation_insensitive():
    assert normalize_text("  LangGraph, PYTHON! ") == "langgraph python"
