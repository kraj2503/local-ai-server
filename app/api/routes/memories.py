from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.api.dependencies import get_memory_service
from app.schemas.memory import (
    MemoryCreate,
    MemoryDeleteResponse,
    MemoryResponse,
    MemorySearchItem,
    MemorySearchResponse,
)
from app.services.memory_service import MemoryService

router = APIRouter()


@router.post(
    "/memories",
    response_model=MemoryResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_memory(
    request: MemoryCreate,
    service: MemoryService = Depends(get_memory_service),
) -> MemoryResponse:
    memory = await service.save_memory(
        content=request.content,
        category=request.category,
        importance=request.importance,
        source_conversation_id=request.source_conversation_id,
    )

    return memory


@router.get(
    "/memories",
    response_model=list[MemoryResponse],
)
async def list_memories(
    service: MemoryService = Depends(get_memory_service),
):
    return await service.list_memories()


@router.get(
    "/memories/search",
    response_model=MemorySearchResponse,
)
async def search_memories(
    q: str = Query(min_length=1, max_length=10000),
    limit: int = Query(default=5, ge=1, le=50),
    min_similarity: float = Query(default=0.40, ge=0, le=1),
    service: MemoryService = Depends(get_memory_service),
) -> MemorySearchResponse:
    results = await service.search_memories(
        q,
        limit=limit,
        min_similarity=min_similarity,
    )

    return MemorySearchResponse(
        results=[
            MemorySearchItem(
                memory=memory,
                similarity=similarity,
            )
            for memory, similarity in results
        ],
        total=len(results),
    )


@router.delete(
    "/memories/{memory_id}",
    response_model=MemoryDeleteResponse,
)
async def delete_memory(
    memory_id: UUID,
    service: MemoryService = Depends(get_memory_service),
) -> MemoryDeleteResponse:
    deleted = await service.delete_memory(memory_id)

    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Memory not found.",
        )

    return MemoryDeleteResponse(deleted=True)
