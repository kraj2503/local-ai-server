import json

import pytest

pytest.importorskip("langchain_core")

from app.job_assistant.llm_extraction import (
    extract_with_local_ollama,
    extract_with_local_ollama_detailed,
)


class FakeProvider:
    def __init__(self, response):
        self.response = response
        self.calls = []

    async def generate(self, messages, **kwargs):
        self.calls.append(kwargs)
        return self.response


@pytest.mark.anyio
async def test_local_extraction_accepts_only_fields_with_verbatim_source_evidence():
    source = "AI Engineer at Example Labs. Location: Pune. Python and FastAPI are required."
    response = {
        "title": {"value": "AI Engineer", "evidence": "AI Engineer"},
        "company": {"value": "Example Labs", "evidence": "Example Labs"},
        "location": {"value": "Pune", "evidence": "Location: Pune"},
        "employment_type": {"value": None, "evidence": None},
        "work_arrangement": {"value": None, "evidence": None},
        "salary_text": {"value": "₹20 LPA", "evidence": "salary: ₹20 LPA"},
        "experience_required": {"value": None, "evidence": None},
        "requisition_id": {"value": None, "evidence": None},
        "required_skills": [{"skill": "Python", "evidence": "Python and FastAPI are required"}],
        "confidence": 0.9,
    }
    result = await extract_with_local_ollama(
        provider=FakeProvider(json.dumps(response)), model="local-test",
        source_text=source, search_title="AI Engineer",
    )
    assert result is not None
    assert result["company"] == "Example Labs"
    assert result["location"] == "Pune"
    assert "salary_text" not in result
    assert result["required_skills"] == ["Python"]


@pytest.mark.anyio
async def test_local_extraction_rejects_malformed_model_output():
    result = await extract_with_local_ollama(
        provider=FakeProvider("not json"), model="local-test",
        source_text="Job description", search_title="Engineer",
    )
    assert result is None



@pytest.mark.anyio
async def test_detailed_local_extraction_reports_validated_success():
    source = "AI Engineer at Example Labs. Location: Pune."
    response = {
        "title": {"value": "AI Engineer", "evidence": "AI Engineer"},
        "company": {"value": "Example Labs", "evidence": "Example Labs"},
        "location": {"value": "Pune", "evidence": "Location: Pune"},
        "employment_type": {"value": None, "evidence": None},
        "work_arrangement": {"value": None, "evidence": None},
        "salary_text": {"value": None, "evidence": None},
        "experience_required": {"value": None, "evidence": None},
        "requisition_id": {"value": None, "evidence": None},
        "required_skills": [],
        "confidence": 0.8,
    }
    outcome = await extract_with_local_ollama_detailed(
        provider=FakeProvider(json.dumps(response)), model="local-test",
        source_text=source, search_title="AI Engineer",
    )
    assert outcome.status == "success"
    assert outcome.fields["company"] == "Example Labs"


@pytest.mark.anyio
async def test_detailed_local_extraction_uses_bounded_non_reasoning_generation():
    source = "AI Engineer at Example Labs. Location: Pune."
    response = {
        "title": {"value": "AI Engineer", "evidence": "AI Engineer"},
        "company": {"value": "Example Labs", "evidence": "Example Labs"},
        "location": {"value": "Pune", "evidence": "Location: Pune"},
        "employment_type": {"value": None, "evidence": None},
        "work_arrangement": {"value": None, "evidence": None},
        "salary_text": {"value": None, "evidence": None},
        "experience_required": {"value": None, "evidence": None},
        "requisition_id": {"value": None, "evidence": None},
        "required_skills": [],
        "confidence": 0.8,
    }
    provider = FakeProvider(json.dumps(response))

    outcome = await extract_with_local_ollama_detailed(
        provider=provider,
        model="local-test",
        source_text=source,
        search_title="AI Engineer",
    )

    assert outcome.status == "success"
    assert len(provider.calls) == 1
    assert provider.calls[0]["reasoning"] is False
    assert provider.calls[0]["num_predict"] == 384
    assert provider.calls[0]["num_ctx"] == 8192
    assert provider.calls[0]["temperature"] == 0.0



@pytest.mark.anyio
async def test_detailed_local_extraction_exposes_failure_category_without_source_data():
    class BrokenProvider:
        async def generate(self, messages, **kwargs):
            raise RuntimeError("model not found")

    outcome = await extract_with_local_ollama_detailed(
        provider=BrokenProvider(), model="local-test",
        source_text="AI Engineer", search_title="AI Engineer",
    )
    assert outcome.fields is None
    assert outcome.status == "generation_error"
    assert outcome.detail == "model_not_available"
