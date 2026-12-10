import asyncio
from types import SimpleNamespace

import pytest

from app.core.config import get_settings
from app.providers.exceptions import LLMGenerationError
from app.providers.ollama import OllamaProvider


class FakeChatOllama:
    response = None
    last_kwargs = None
    chunks = []
    stream_error = None

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        type(self).last_kwargs = kwargs

    async def ainvoke(self, messages):
        if isinstance(self.response, Exception):
            raise self.response
        return self.response

    async def astream(self, messages):
        for chunk in self.chunks:
            yield chunk

        if self.stream_error:
            raise self.stream_error


@pytest.fixture
def provider(monkeypatch):
    FakeChatOllama.response = None
    FakeChatOllama.chunks = []
    FakeChatOllama.stream_error = None

    monkeypatch.setattr(
        "app.providers.ollama.ChatOllama",
        FakeChatOllama,
    )

    return OllamaProvider(get_settings())


def chunk(content="", reasoning=""):
    return SimpleNamespace(
        content=content,
        additional_kwargs={"reasoning_content": reasoning},
    )


def test_model_configuration(provider):
    model = provider._get_model(
        "qwen3.5:4b",
        0.2,
        "low",
    )

    assert model.kwargs["reasoning"] == "low"
    assert model.kwargs["num_predict"] == 2048


def test_stream_preserves_thinking_and_answer(provider):
    FakeChatOllama.chunks = [
        chunk(reasoning="Let me think."),
        chunk(content="The answer "),
        chunk(content="is 391."),
    ]

    async def run():
        return [
            event
            async for event in provider.stream(
                [],
                model="qwen3.5:4b",
                temperature=0.2,
            )
        ]

    events = asyncio.run(run())

    assert [event["type"] for event in events] == [
        "thinking",
        "token",
        "token",
    ]

    assert events[0]["content"] == "Let me think."
    assert "".join(
        event["content"]
        for event in events
        if event["type"] == "token"
    ) == "The answer is 391."


def test_stream_rejects_reasoning_without_answer(provider):
    FakeChatOllama.chunks = [
        chunk(reasoning="Thinking without a final answer."),
    ]

    async def run():
        return [
            event
            async for event in provider.stream(
                [],
                model="qwen3.5:4b",
                temperature=0.2,
            )
        ]

    with pytest.raises(LLMGenerationError):
        asyncio.run(run())


def test_stream_rejects_whitespace_answer(provider):
    FakeChatOllama.chunks = [
        chunk(content="   "),
    ]

    async def run():
        return [
            event
            async for event in provider.stream(
                [],
                model="qwen3.5:4b",
                temperature=0.2,
            )
        ]

    with pytest.raises(LLMGenerationError):
        asyncio.run(run())


def test_stream_wraps_interrupted_generation(provider):
    FakeChatOllama.chunks = [
        chunk(reasoning="Working"),
    ]
    FakeChatOllama.stream_error = RuntimeError("Connection lost")

    async def run():
        return [
            event
            async for event in provider.stream(
                [],
                model="qwen3.5:4b",
                temperature=0.2,
            )
        ]

    with pytest.raises(LLMGenerationError):
        asyncio.run(run())


def test_generate_returns_valid_answer(provider):
    FakeChatOllama.response = SimpleNamespace(
        content="391",
        response_metadata={"done_reason": "stop"},
    )

    result = asyncio.run(
        provider.generate(
            [],
            model="qwen3.5:4b",
            temperature=0.2,
        )
    )

    assert result == "391"


def test_generate_rejects_empty_answer(provider):
    FakeChatOllama.response = SimpleNamespace(
        content="",
        response_metadata={"done_reason": "length"},
    )

    with pytest.raises(LLMGenerationError):
        asyncio.run(
            provider.generate(
                [],
                model="qwen3.5:4b",
                temperature=0.2,
            )
        )


def test_generate_uses_per_call_context_override(provider):
    FakeChatOllama.response = SimpleNamespace(
        content="structured result",
        response_metadata={"done_reason": "stop"},
    )

    result = asyncio.run(
        provider.generate(
            [],
            model="qwen3.5:4b",
            temperature=0.0,
            reasoning=False,
            num_predict=384,
            num_ctx=8192,
        )
    )

    assert result == "structured result"
    assert FakeChatOllama.last_kwargs["num_ctx"] == 8192
    assert FakeChatOllama.last_kwargs["num_predict"] == 384
    # The per-call override must not mutate the model's normal context default.
    assert provider._get_context_length("qwen3.5:4b") == 100_000

