import pytest

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_engine
from app.repositories.memory_repository import MemoryRepository


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
async def db_session(anyio_backend):
    engine = get_engine()

    try:
        async with engine.connect() as connection:
            transaction = await connection.begin()

            session = AsyncSession(
                bind=connection,
                expire_on_commit=False,
                join_transaction_mode="create_savepoint",
            )

            try:
                yield session
            finally:
                await session.close()
                await transaction.rollback()
    finally:
        # Prevent asyncpg connections from leaking across event loops.
        await engine.dispose()


@pytest.mark.anyio
async def test_memory_creation_and_active_search(db_session):
    repository = MemoryRepository(db_session)

    # pgvector column is configured for 768 dimensions.
    embedding = [1.0] + [0.0] * 767

    memory = await repository.create(
        content="Integration test memory",
        embedding=embedding,
        category="general",
        importance=0.8,
    )

    results = await repository.search(
        embedding,
        min_similarity=0.65,
    )

    assert memory.is_active is True
    assert any(item.id == memory.id for item, _ in results)


@pytest.mark.anyio
async def test_superseded_memory_is_excluded_from_search_but_kept_in_history(
    db_session,
):
    repository = MemoryRepository(db_session)

    embedding = [1.0] + [0.0] * 767

    old_memory = await repository.create(
        content="I use Python 3.10",
        embedding=embedding,
    )

    new_memory = await repository.create(
        content="I use Python 3.13",
        embedding=embedding,
    )

    superseded = await repository.supersede(
        old_memory.id,
        new_memory.id,
    )

    assert superseded is True

    # Reload the old record from PostgreSQL.
    old_record = await repository.get_by_id(old_memory.id)

    assert old_record is not None
    assert old_record.is_active is False
    assert old_record.superseded_by_id == new_memory.id
    assert old_record.superseded_at is not None

    # Active semantic search should return the replacement only.
    results = await repository.search(
        embedding,
        min_similarity=0.65,
    )

    result_ids = {memory.id for memory, _ in results}

    assert new_memory.id in result_ids
    assert old_memory.id not in result_ids

    # Historical listing should retain both records.
    history = await repository.list_all()
    history_ids = {memory.id for memory in history}

    assert old_memory.id in history_ids
    assert new_memory.id in history_ids
