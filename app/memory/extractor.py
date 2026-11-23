from langchain_core.messages import HumanMessage, SystemMessage
from langchain_ollama import ChatOllama

from app.core.config import Settings
from app.memory.policy import is_trivial_conversation
from app.schemas.memory_candidate import MemoryExtractionResult

MEMORY_EXTRACTION_PROMPT = """
You are the memory extraction component of a personal AI assistant.

Identify only useful, durable information explicitly shared by the USER
that is likely to improve future conversations.

Potentially useful information:
- Stable preferences
- Hardware and software configuration
- Active project decisions
- Recurring workflows
- Long-term goals
- Useful, non-sensitive facts and skills

Do NOT create memories from:
- Greetings: hi, hello, hey, hello again, good morning
- Acknowledgements: okay, ok, got it, understood, thanks
- Farewells or ordinary small talk
- One-time questions or routine requests
- The assistant's own statements or assumptions

Rules:
1. Only extract information explicitly stated or clearly established by the user.
2. Assistant messages provide context, not independent facts.
3. Do not invent, infer, or embellish facts.
4. Do not save passwords, API keys, tokens, or credentials.
5. Mark sensitive or uncertain information as "ask".
6. Mark secrets or prohibited information as "block".
7. Ordinary durable facts and preferences can be marked "save".
8. Avoid duplicate candidates.
9. Return an empty candidate list if nothing is worth remembering.

Categories:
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
User: "I prefer Python for backend development."
Category: preferences

User: "My server has 16 GB RAM."
Category: hardware

User: "Hello again!"
Candidates: []

Use an importance score between 0 and 1. Avoid "general" when a
more specific category applies. Return structured output matching
the supplied schema.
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

        user_messages = [
            message["content"]
            for message in recent_messages
            if message.get("role") == "user"
        ]

        # Do not invoke the extraction model for greeting-only exchanges.
        if not any(
            content.strip() and not is_trivial_conversation(content)
            for content in user_messages
        ):
            return MemoryExtractionResult()

        transcript = "\n\n".join(
            f"{message['role'].upper()}: {message['content']}"
            for message in recent_messages
            if message.get("role") in {"user", "assistant"}
        )

        if not transcript.strip():
            return MemoryExtractionResult()

        messages = [
            SystemMessage(content=MEMORY_EXTRACTION_PROMPT),
            HumanMessage(
                content=(
                    "Analyze this conversation and identify durable "
                    "memory candidates. Return no candidates for "
                    "greetings or small talk.\n\n"
                    f"{transcript}"
                )
            ),
        ]

        result = await self.structured_llm.ainvoke(messages)

        if isinstance(result, MemoryExtractionResult):
            return result

        return MemoryExtractionResult.model_validate(result)
