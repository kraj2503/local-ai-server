import asyncio
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import app.services.memory_service as memory_service_module
from app.schemas.memory_reconciliation import (
    MemoryReconciliation,
    ReconciliationAction,
)


def make_memory(content="Existing fact"):
    return SimpleNamespace(
        id=uuid.uuid4(),
        content=content,
        category="general",
        is_active=True,
    )


@pytest.fixture
def setup_service(monkeypatch):
    session = SimpleNamespace(
        commit=AsyncMock(),
        rollback=AsyncMock(),
        refresh=AsyncMock(),
    )

    repository = SimpleNamespace(
        candidates=[],
        find_similar_active=AsyncMock(),
        create=AsyncMock(),
        supersede=AsyncMock(return_value=True),
        delete=AsyncMock(),
        list_all=AsyncMock(),
        search=AsyncMock(),
    )

    async def find_similar_active(*args, **kwargs):
        return repository.candidates

    repository.find_similar_active.side_effect = find_similar_active

    async def create_memory(**kwargs):
        return make_memory(kwargs["content"])

    repository.create.side_effect = create_memory

    embeddings = SimpleNamespace(embed_text=AsyncMock(return_value=[0.1, 0.2, 0.3]))

    reconciler = SimpleNamespace(
        compare=AsyncMock(return_value=MemoryReconciliation(action="independent"))
    )

    conversation_repository = SimpleNamespace(
        get_by_id=AsyncMock(return_value=object())
    )

    monkeypatch.setattr(
        memory_service_module,
        "MemoryRepository",
        lambda session: repository,
    )
    monkeypatch.setattr(
        memory_service_module,
        "EmbeddingService",
        lambda settings: embeddings,
    )
    monkeypatch.setattr(
        memory_service_module,
        "MemoryReconciler",
        lambda settings: reconciler,
    )
    monkeypatch.setattr(
        memory_service_module,
        "ConversationRepository",
        lambda session: conversation_repository,
    )

    service = memory_service_module.MemoryService(session, None)

    return SimpleNamespace(
        service=service,
        session=session,
        repository=repository,
        reconciler=reconciler,
        embeddings=embeddings,
    )


def test_new_memory_is_saved(setup_service):
    async def run():
        ctx = setup_service

        result = await ctx.service.save_memory("I use Python")

        assert result.content == "I use Python"
        ctx.repository.create.assert_awaited_once()
        ctx.repository.supersede.assert_not_awaited()
        ctx.session.commit.assert_awaited_once()

    asyncio.run(run())


def test_duplicate_memory_is_not_saved(setup_service):
    async def run():
        ctx = setup_service
        existing = make_memory("I use Python")

        ctx.repository.candidates = [(existing, 0.95)]
        ctx.reconciler.compare.return_value = MemoryReconciliation(
            action=ReconciliationAction.DUPLICATE,
            target_memory_id=existing.id,
        )

        result = await ctx.service.save_memory("I use Python")

        assert result.id == existing.id
        ctx.repository.create.assert_not_awaited()
        ctx.repository.supersede.assert_not_awaited()
        ctx.session.commit.assert_awaited_once()

    asyncio.run(run())


def test_updated_memory_supersedes_old_memory(setup_service):
    async def run():
        ctx = setup_service
        existing = make_memory("I use Python 3.10")

        ctx.repository.candidates = [(existing, 0.90)]
        ctx.reconciler.compare.return_value = MemoryReconciliation(
            action=ReconciliationAction.UPDATE,
            target_memory_id=existing.id,
        )

        result = await ctx.service.save_memory("I now use Python 3.13")

        assert result.content == "I now use Python 3.13"
        ctx.repository.create.assert_awaited_once()
        ctx.repository.supersede.assert_awaited_once_with(
            existing.id,
            result.id,
        )
        ctx.session.commit.assert_awaited_once()

    asyncio.run(run())


def test_independent_fact_keeps_existing_memory(setup_service):
    async def run():
        ctx = setup_service
        existing = make_memory("I use Python")

        ctx.repository.candidates = [(existing, 0.70)]
        ctx.reconciler.compare.return_value = MemoryReconciliation(
            action=ReconciliationAction.INDEPENDENT,
        )

        result = await ctx.service.save_memory("My server runs Lubuntu")

        assert result.content == "My server runs Lubuntu"
        ctx.repository.create.assert_awaited_once()
        ctx.repository.supersede.assert_not_awaited()
        ctx.session.commit.assert_awaited_once()

    asyncio.run(run())


def test_invalid_reconciliation_target_is_rejected(setup_service):
    async def run():
        ctx = setup_service
        existing = make_memory("Existing fact")

        ctx.repository.candidates = [(existing, 0.90)]
        ctx.reconciler.compare.return_value = MemoryReconciliation(
            action=ReconciliationAction.UPDATE,
            target_memory_id=uuid.uuid4(),
        )

        with pytest.raises(ValueError):
            await ctx.service.save_memory("Updated fact")

        ctx.repository.create.assert_not_awaited()
        ctx.session.rollback.assert_awaited_once()

    asyncio.run(run())
