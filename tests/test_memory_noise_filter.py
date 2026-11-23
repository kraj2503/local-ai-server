from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.memory.extractor import MemoryExtractor
from app.memory.policy import MemoryPolicy, is_trivial_conversation
from app.schemas.memory_candidate import (
    MemoryCandidate,
    MemoryDecision,
)
from app.services.chat_service import ChatService


@pytest.mark.parametrize(
    "text",
    [
        "hi",
        "Hello!",
        "hey there",
        "hello again",
        "hello ai",
        "good morning",
        "thanks",
        "thank you",
        "okay",
        "got it",
        "The user said hello again.",
    ],
)
def test_trivial_conversation_detector(text):
    assert is_trivial_conversation(text) is True


def test_greeting_with_a_durable_fact_is_not_trivial():
    text = "Hello, I use Python for backend development."

    assert is_trivial_conversation(text) is False


def test_policy_blocks_greeting_even_when_extractor_says_save():
    candidate = MemoryCandidate(
        content="Hello again!",
        category="general",
        importance=0.9,
        decision=MemoryDecision.SAVE,
    )

    decision, reason = MemoryPolicy().evaluate(candidate)

    assert decision == MemoryDecision.BLOCK
    assert "greeting" in reason.lower() or "small talk" in reason.lower()


def test_policy_allows_durable_fact():
    candidate = MemoryCandidate(
        content="I prefer Python for backend development.",
        category="preferences",
        importance=0.9,
        decision=MemoryDecision.SAVE,
    )

    decision, _ = MemoryPolicy().evaluate(candidate)

    assert decision == MemoryDecision.SAVE


@pytest.mark.anyio
async def test_extractor_skips_model_for_greeting_only_conversation():
    extractor = MemoryExtractor.__new__(MemoryExtractor)
    extractor.structured_llm = AsyncMock()

    result = await extractor.extract(
        [
            {"role": "user", "content": "Hello again!"},
            {"role": "assistant", "content": "Hello!"},
        ]
    )

    assert result.candidates == []
    extractor.structured_llm.ainvoke.assert_not_awaited()


@pytest.mark.anyio
async def test_chat_service_skips_memory_retrieval_for_greeting():
    service = ChatService.__new__(ChatService)
    service.memory_service = SimpleNamespace(search_memories=AsyncMock(return_value=[]))

    result = await service._retrieve_relevant_memories("Hello again!")

    assert result == []
    service.memory_service.search_memories.assert_not_awaited()
