from app.job_assistant.sources import (
    _himalayas_listing_url,
    _normalize_feed_job,
    _normalize_jobicy_job,
    _normalize_remotive_job,
    _profile_relevant,
    extract_funded_company,
)


def test_funding_headline_extracts_company_without_treating_it_as_a_vacancy():
    assert extract_funded_company({
        "title": "Acme AI raises $42 million Series B to expand its platform",
        "url": "https://news.example/acme-funding",
    }) == "Acme AI"
    assert extract_funded_company({"title": "Startup funding trends in India"}) is None


def test_himalayas_listing_url_uses_original_listing_url_or_documented_company_job_path():
    assert _himalayas_listing_url({"url": "https://himalayas.app/companies/acme/jobs/ai-engineer"}) == "https://himalayas.app/companies/acme/jobs/ai-engineer"
    assert _himalayas_listing_url({"companySlug": "acme-ai", "slug": "ml-engineer"}) == "https://himalayas.app/companies/acme-ai/jobs/ml-engineer"
    assert _himalayas_listing_url({}) is None


def test_feed_normalizer_preserves_original_apply_url_and_attribution_metadata():
    item = _normalize_feed_job(
        source_name="Himalayas",
        source_url="https://himalayas.app/companies/acme/jobs/ai-engineer",
        title="AI Engineer",
        company="Acme AI",
        description=("Responsibilities: build AI systems. Requirements: Python, FastAPI. " * 8),
        application_url="https://jobs.acme.example/apply/123",
        location="Remote — India eligible",
        salary="INR 3000000–4500000 (annual)",
        arrangement="Remote",
    )
    assert item is not None
    assert item["url"] == "https://himalayas.app/companies/acme/jobs/ai-engineer"
    assert item["application_url"] == "https://jobs.acme.example/apply/123"
    assert item["source_name"] == "Himalayas"
    assert "Content type: Job feed" in item["_prefetched_payload"]


def test_feed_normalizer_rejects_missing_company_or_non_http_apply_links():
    assert _normalize_feed_job(
        source_name="Remote OK", source_url="https://remoteok.com/jobs/1",
        title="Backend Engineer", company="", description="x " * 200,
    ) is None
    item = _normalize_feed_job(
        source_name="Remote OK", source_url="https://remoteok.com/jobs/1",
        title="Backend Engineer", company="Acme", description="Responsibilities and requirements. " * 20,
        application_url="javascript:alert(1)",
    )
    assert item is not None
    assert item["application_url"] == item["url"]
    assert _normalize_feed_job(
        source_name="Remote OK", source_url="https://remoteok.com/jobs/2",
        title="Backend Engineer", company="Acme", description="Responsibilities and requirements. " * 20,
        application_url="http://127.0.0.1/admin",
    )["application_url"] == "https://remoteok.com/jobs/2"


def test_domain_failure_classes_are_classified_in_discovery_and_skip_remaining_host():
    import asyncio
    import pytest
    pytest.importorskip("pgvector")
    import app.job_assistant.discovery_service as discovery_module
    from app.job_assistant.discovery_service import JobDiscoveryService

    class FakeFetchTool:
        def __init__(self):
            self.calls = []

        async def ainvoke(self, args):
            self.calls.append(args["url"])
            return "Web fetch failed: TLS_CERTIFICATE_ERROR (ClientConnectorCertificateError)."

    async def no_ats(url):
        return None

    async def scenario():
        service = JobDiscoveryService.__new__(JobDiscoveryService)
        service.search_tool = object()
        service.fetch_tool = FakeFetchTool()
        service._failed_domains = set()
        service._domain_locks = {}
        service._attempted_urls = set()
        monkeypatch = pytest.MonkeyPatch()
        monkeypatch.setattr(discovery_module, "fetch_public_ats_posting", no_ats)
        semaphore = asyncio.Semaphore(2)
        first = await service._fetch_candidate({"url": "https://jobs.example.com/a"}, semaphore)
        second = await service._fetch_candidate({"url": "https://jobs.example.com/b"}, semaphore)
        monkeypatch.undo()
        assert first[2] == "tls_certificate_error"
        assert second[2] == "domain_skipped_after_previous_failure"
        assert service.fetch_tool.calls == ["https://jobs.example.com/a"]

    asyncio.run(scenario())


def test_source_health_cooldowns_honor_retry_after_and_keep_404_url_specific():
    from datetime import datetime, timezone
    from app.job_assistant.source_health import (
        cooldown_remaining,
        mark_source_failure,
        reset_source_health_for_tests,
    )

    reset_source_health_for_tests()
    now = datetime(2026, 12, 5, tzinfo=timezone.utc)
    assert mark_source_failure("jobs.example", "http_404_not_found", now=now) == 0
    assert cooldown_remaining("jobs.example", now=now) == 0
    seconds = mark_source_failure(
        "jobs.example", "http_429_rate_limited", detail="HTTP 429. Retry-After: 120.", now=now,
    )
    assert seconds == 120
    assert cooldown_remaining("jobs.example", now=now) == 120
    reset_source_health_for_tests()
    tls_seconds = mark_source_failure("careers.example", "tls_certificate_error", now=now)
    assert tls_seconds == 3600
    assert cooldown_remaining("careers.example", now=now) == 3600
    reset_source_health_for_tests()


def test_public_feed_filter_keeps_role_or_skill_relevant_jobs_only():
    assert _profile_relevant(
        {"title": "Applied AI Engineer", "snippet": "Build agentic systems with Python and LangGraph"},
        ["AI Engineer"], ["Python", "LangGraph"],
    )
    assert not _profile_relevant(
        {"title": "Customer Support Associate", "snippet": "Handle customer tickets and billing"},
        ["AI Engineer"], ["Python", "LangGraph"],
    )



def test_feed_fetch_skips_exact_blocklisted_provider_host():
    import asyncio
    import pytest
    from app.job_assistant.sources import FeedDomainBlocked, _get

    class FakeClient:
        async def get(self, *args, **kwargs):
            raise AssertionError("A blocklisted feed endpoint must not be requested.")

    async def scenario():
        with pytest.raises(FeedDomainBlocked):
            await _get(
                FakeClient(),
                "https://remoteok.com/api",
                blocked_domains={"remoteok.com"},
            )

    asyncio.run(scenario())


def test_access_denial_status_parser_only_matches_explicit_http_401_or_403():
    import pytest
    pytest.importorskip("pgvector")
    from app.job_assistant.discovery_service import JobDiscoveryService

    assert JobDiscoveryService._denial_status("HTTP 401.") == 401
    assert JobDiscoveryService._denial_status("request failed: HTTP 403 forbidden") == 403
    assert JobDiscoveryService._denial_status("HTTP 429 rate limited") is None
    assert JobDiscoveryService._denial_status("HTTP 500 server error") is None


def test_blocklist_upsert_is_exact_host_and_persistent_conflict_safe():
    import asyncio
    import pytest
    pytest.importorskip("pgvector")
    from app.job_assistant.discovery_service import JobDiscoveryService

    class FakeSession:
        def __init__(self):
            self.statements = []
            self.commits = 0

        async def execute(self, statement):
            self.statements.append(statement)

        async def commit(self):
            self.commits += 1

    async def scenario():
        service = JobDiscoveryService.__new__(JobDiscoveryService)
        service.session = FakeSession()
        service._blocked_domains = set()
        service._failed_domains = set()
        service._blocklist_lock = asyncio.Lock()

        await service._record_access_denial(
            "Jobs.Example.com.", 403,
            "https://jobs.example.com/opening/1",
            "HTTP 403 forbidden",
        )
        statement = service.session.statements[0]
        sql = str(statement.compile(dialect=__import__("sqlalchemy").dialects.postgresql.dialect()))
        assert "ON CONFLICT" in sql
        assert "occurrence_count" in sql
        assert service._blocked_domains == {"jobs.example.com"}
        assert "example.com" not in service._blocked_domains
        assert service.session.commits == 1

    asyncio.run(scenario())


def test_jobicy_normalizer_preserves_listing_and_application_urls():
    item = _normalize_jobicy_job({
        "id": 123, "jobTitle": "AI Engineer", "companyName": "Acme AI",
        "jobDescription": "Build and deploy production AI systems. " * 12,
        "url": "https://jobicy.com/jobs/123-ai-engineer",
        "applyUrl": "https://careers.acme.example/apply/123",
        "jobGeo": "Worldwide", "jobType": "Full-time",
        "salaryMin": 100000, "salaryMax": 150000,
        "salaryCurrency": "USD", "salaryPeriod": "yearly",
        "pubDate": "2026-12-01T10:00:00Z",
    })
    assert item is not None
    assert item["source_name"] == "Jobicy"
    assert item["url"] == "https://jobicy.com/jobs/123-ai-engineer"
    assert item["application_url"] == "https://careers.acme.example/apply/123"
    assert item["_provider_id"] == "123"


def test_remotive_normalizer_preserves_listing_and_attribution():
    item = _normalize_remotive_job({
        "id": 456, "title": "Backend Engineer", "company_name": "Example Systems",
        "description": "Build and maintain distributed backend services. " * 12,
        "url": "https://remotive.com/remote-jobs/software-dev/backend-engineer-456",
        "candidate_required_location": "Worldwide", "salary": "$100k–$140k",
        "job_type": "full_time", "publication_date": "2026-12-01T10:00:00",
    })
    assert item is not None
    assert item["source_name"] == "Remotive"
    assert item["url"].startswith("https://remotive.com/")
    assert item["application_url"] == item["url"]
    assert item["_provider_id"] == "456"


def test_new_provider_normalizers_reject_invalid_urls():
    assert _normalize_jobicy_job({
        "jobTitle": "AI Engineer", "companyName": "Acme",
        "jobDescription": "Build AI systems. " * 20,
        "url": "javascript:alert(1)",
    }) is None
    assert _normalize_remotive_job({
        "title": "Backend Engineer", "company_name": "Acme",
        "description": "Build backend systems. " * 20,
        "url": "http://127.0.0.1/admin",
    }) is None
