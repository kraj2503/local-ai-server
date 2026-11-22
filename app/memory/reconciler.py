
import json

from langchain_ollama import ChatOllama

from app.core.config import Settings
from app.schemas.memory_reconciliation import MemoryReconciliation


class MemoryReconciler:
    def __init__(self, settings: Settings):
        self.llm = ChatOllama(
            base_url=settings.ollama_base_url,
            model=settings.memory_extraction_model,
            temperature=0.0,
            reasoning=False,
        ).with_structured_output(
            MemoryReconciliation,
            method="json_schema",
        )

    async def compare(
        self,
        new_content: str,
        existing_memories: list[dict],
    ) -> MemoryReconciliation:
        if not existing_memories:
            return MemoryReconciliation(action="independent")

        prompt = f"""
You reconcile long-term personal memories.

Compare the NEW FACT with the EXISTING MEMORIES.

NEW FACT:
{new_content}

EXISTING MEMORIES:
{json.dumps(existing_memories, ensure_ascii=False)}

Choose exactly one action:

- duplicate: An existing memory already expresses the same fact.
- update: The new fact clearly replaces or corrects one existing fact.
- independent: The facts are different, complementary, or ambiguous.

Rules:
- Do not infer facts that are not explicitly stated.
- Do not treat merely related facts as duplicates.
- Do not assume a newer fact replaces an older one unless they concern
  the same attribute and the new fact clearly updates it.
- If uncertain, choose independent.
- For duplicate or update, target_memory_id must be the ID of the
  relevant existing memory.
- For independent, target_memory_id must be null.

Return only the structured result.
"""

        return await self.llm.ainvoke(prompt)
