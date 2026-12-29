from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import app.job_assistant.discovery_service as discovery_module
from app.job_assistant.discovery_service import (
    ConsecutiveTimeoutCircuitBreaker,
    JobDiscoveryService,
)
from app.job_assistant.llm_extraction import LLMExtractionOutcome


def test_circuit_breaker_opens_after_configured_consecutive_timeouts():
    breaker = ConsecutiveTimeoutCircuitBreaker(threshold=2)

    assert breaker.record("timeout") is False
    assert breaker.is_opefn is False
    assert breaker.record("timeout") is True
    assert breaker.is_open is True


def test_non_timeout_result_resets_consecutive_timeout_streak():
    breaker = ConsecutiveTimeoutCircuitBreaker(threshold=2)

    breaker.record("timeout")
    assert breaker.record("invalid_json") is False
    assert breaker.consecutive_timeouts == 0
    assert breaker.record("timeout") is False


def test_open_circuit_breaker_stays_open_for_the_rest_of_the_run():
    breaker = ConsecutiveTimeoutCircuitBreaker(threshold=1)

    assert breaker.record("timeout") is True
    assert breaker.record("success") is True
    assert breaker.is_open is True


def test_circuit_breaker_rejects_invalid_threshold():
    with pytest.raises(ValueError):
        ConsecutiveTimeoutCircuitBreaker(threshold=0)


@pytest.mark.anyio
async def test_deterministic_extraction_is_preserved_when_ollama_times_out(monkeypatch):
    deterministic = {"title": "AI Engineer", "company": "Example Labs"}
    monkeypatch.setattr(discovery_module, "extract_job_fields", lambda **kwargs: deterministic)
    monkeypatch.setattr(
        discovery_module,
        "extract_with_local_ollama_detailed",
        AsyncMock(return_value=LLMExtractionOutcome(None, "timeout", "exceeded_90s")),
    )

    service = object.__new__(JobDiscoveryService)
    service.settings = SimpleNamespace(
        job_discovery_llm_enabled=True,
        job_discovery_llm_model="qwen3.5:4b",
        job_discovery_llm_timeout_seconds=90,
        job_discovery_llm_context_tokens=8192,
    )
    service._get_llm_provider = lambda: object()
    payload = (
        "Source URL: https://jobs.example.com/ai-engineer"
        "Content type: HTML"
        "Title: AI Engineer"
        "A verified vacancy description."
    )

    result, status = await service._extract_candidate(
        {"title": "AI Engineer"}, payload, allow_llm=True,
    )

    assert result is deterministic
    assert status == "timeout"
