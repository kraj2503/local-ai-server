import pytest

from app.job_assistant.ats import identify_ats, identify_source_type, looks_like_search_or_category_url


def test_identifies_known_public_ats_job_pages():
    assert identify_ats("https://boards.greenhouse.io/acme/jobs/123") == "greenhouse"
    assert identify_ats("https://jobs.lever.co/acme/abc-123") == "lever"
    assert identify_ats("https://jobs.ashbyhq.com/acme/abc-123") == "ashby"
    assert identify_ats("https://careers.example.com/jobs/123") is None
    assert identify_source_type("https://in.indeed.com/viewjob?jk=123") == "job_board"
    assert identify_source_type("https://careers.example.com/jobs/123") == "career_site"


def test_rejects_search_and_category_urls_not_individual_job_pages():
    assert looks_like_search_or_category_url("https://example.com/search?q=engineer")
    assert looks_like_search_or_category_url("https://example.com/jobs")
    assert not looks_like_search_or_category_url("https://example.com/jobs/12345")


@pytest.mark.anyio
async def test_greenhouse_adapter_uses_fixed_public_api_host_and_returns_source_evidence(monkeypatch):
    import httpx
    from app.job_assistant.ats import fetch_public_ats_posting

    requested = []

    class FakeResponse:
        content = b"{}"

        def raise_for_status(self):
            return None

        def json(self):
            return {
                "title": "AI Engineer",
                "companyName": "Example Labs",
                "location": {"name": "Pune, India"},
                "content": "<h2>Responsibilities</h2>" + ("Build AI systems with Python. " * 10)
                + "<h2>Requirements</h2>" + ("Python and FastAPI required. " * 10),
            }

    class FakeClient:
        def __init__(self, **kwargs):
            assert kwargs["trust_env"] is False
            assert kwargs["follow_redirects"] is False

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, **kwargs):
            requested.append(url)
            return FakeResponse()

    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    result = await fetch_public_ats_posting("https://boards.greenhouse.io/example/jobs/12345")
    assert result is not None
    assert requested == ["https://boards-api.greenhouse.io/v1/boards/example/jobs/12345"]
    assert "ATS API verified: greenhouse" in result
    assert "Company: Example Labs" in result



@pytest.mark.anyio
async def test_greenhouse_adapter_reads_company_name_metadata(monkeypatch):
    import httpx
    from app.job_assistant.ats import fetch_public_ats_posting

    class FakeResponse:
        content = b"{}"

        def raise_for_status(self):
            return None

        def json(self):
            return {
                "title": "Backend Engineer",
                "company_name": "Example Systems",
                "location": {"name": "Remote"},
                "content": "<h2>Responsibilities</h2>" + ("Build services. " * 20)
                + "<h2>Requirements</h2>" + ("Python required. " * 20),
            }

    class FakeClient:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, **kwargs):
            return FakeResponse()

    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    result = await fetch_public_ats_posting("https://boards.greenhouse.io/example/jobs/12345")
    assert result is not None
    assert "Company: Example Systems" in result


@pytest.mark.anyio
async def test_ats_rate_limit_is_reported_instead_of_falling_back_to_page_fetch(monkeypatch):
    import httpx
    from app.job_assistant.ats import ATSFetchError, fetch_public_ats_posting

    class FakeResponse:
        content = b"{}"
        headers = {"Retry-After": "90"}

        def raise_for_status(self):
            request = httpx.Request("GET", "https://boards-api.greenhouse.io/v1/boards/acme/jobs/12345")
            response = httpx.Response(429, headers=self.headers, request=request)
            raise httpx.HTTPStatusError("rate limited", request=request, response=response)

    class FakeClient:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, **kwargs):
            return FakeResponse()

    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    with pytest.raises(ATSFetchError) as captured:
        await fetch_public_ats_posting("https://boards.greenhouse.io/acme/jobs/12345")
    assert captured.value.category == "http_429_rate_limited"
    assert "Retry-After: 90" in captured.value.detail



@pytest.mark.anyio
async def test_ats_adapter_classifies_http_401_as_auth_required_and_exposes_status(monkeypatch):
    import httpx
    from app.job_assistant.ats import ATSFetchError, fetch_public_ats_posting

    class FakeResponse:
        content = b"{}"

        def raise_for_status(self):
            request = httpx.Request("GET", "https://boards-api.greenhouse.io/v1/boards/acme/jobs/12345")
            response = httpx.Response(401, request=request)
            raise httpx.HTTPStatusError("authentication required", request=request, response=response)

    class FakeClient:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, **kwargs):
            return FakeResponse()

    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    with pytest.raises(ATSFetchError) as captured:
        await fetch_public_ats_posting("https://boards.greenhouse.io/acme/jobs/12345")
    assert captured.value.category == "http_401_auth_required"
    assert captured.value.status_code == 401
