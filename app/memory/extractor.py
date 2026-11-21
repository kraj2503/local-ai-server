from langchain_core.messages import HumanMessage, SystemMessage
from langchain_ollama import ChatOllama

from app.core.config import Settings
from app.schemas.memory_candidate import MemoryExtractionResult

MEMORY_EXTRACTION_PROMPT = """
You are the memory extraction component of a personal AI assistant.

Your task is to identify useful, durable information explicitly shared
by the USER that may be valuable in future conversations.

Extract information such as:
- Stable preferences
- Hardware and software configuration
- Active project decisions
- Recurring workflows
- Long-term goals
- Useful, non-sensitive facts

Rules:

1. Only extract information explicitly stated or clearly established
   by the user.
2. Assistant messages provide context, not independent facts.
3. Do not extract temporary questions, casual conversation,
   greetings, or one-time requests.
4. Do not invent, infer, or embellish facts.
5. Do not save passwords, API keys, tokens, or credentials.
6. Mark sensitive or uncertain information as "ask".
7. Mark secrets or prohibited information as "block".
8. Ordinary durable facts and preferences can be marked "save".
9. Avoid duplicate candidates.
10. Return an empty candidate list if nothing is worth remembering.


Use these categories accurately:

- preferences: stable user preferences
- hardware: physical hardware and specifications
- software: operating systems, applications and software configuration
- projects: active projects and architectural decisions
- workflow: recurring processes
- goals: long-term objectives
- skills: user skills and expertise
- technology: general technical interests
- general: facts that do not fit elsewhere

Examples:
"I prefer Python for backend development."
Category: preferences

"My server has 16 GB RAM."
Category: hardware

"My server runs Lubuntu."
Category: software

Use an importance score between 0 and 1.
Avoid using general when a more specific category applies.

Return structured output matching the supplied schema.
"""


class MemoryExtractor:
    def __init__(self, settings: Settings):
        self.llm = ChatOllama(
            base_url=settings.ollama_base_url,
            model=settings.memory_extraction_model,
            temperature=settings.memory_extraction_temperature,
            reasoning=False,
        )

        self.structured_llm = self.llm.with_structured_output(
            MemoryExtractionResult,
            method="json_schema",
        )

    async def extract(
        self,
        conversation: list[dict[str, str]],
    ) -> MemoryExtractionResult:

        recent_messages = conversation[-12:]

        transcript = "\n\n".join(
            f"{message['role'].upper()}: {message['content']}"
            for message in recent_messages
            if message["role"] in {"user", "assistant"}
        )

        if not transcript.strip():
            return MemoryExtractionResult()

        messages = [
            SystemMessage(content=MEMORY_EXTRACTION_PROMPT),
            HumanMessage(
                content=(
                    "Analyze this conversation and identify memory candidates.\n\n"
                    f"{transcript}"
                )
            ),
        ]

        result = await self.structured_llm.ainvoke(messages)

        if isinstance(result, MemoryExtractionResult):
            return result

        return MemoryExtractionResult.model_validate(result)
