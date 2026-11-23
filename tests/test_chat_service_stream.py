import asyncio
from types import SimpleNamespace
from uuid import uuid4

from app.providers.exceptions import LLMGenerationError
from app.schemas.chat import ChatRequest
from app.services.chat_service import ChatService


class FakeProvider:
    def __init__(self, chunks=None, error=None):
        self.chunks = chunks or []
        self.error = error

    async def stream(
        self, messages, *, model, temperature, reasoning=None, num_predict=None
    ):
        self.options = {
            "model": model,
            "temperature": temperature,
            "reasoning": reasoning,
            "num_predict": num_predict,
        }
        for chunk in self.chunks:
            yield chunk

        if self.error:
            raise self.error


def make_service(chunks=None, error=None):
    service = ChatService.__new__(ChatService)

    conversation_id = uuid4()
    saved_messages = []
    processed_memories = []

    service.settings = SimpleNamespace(
        default_model="qwen3.5:4b",
        default_temperature=0.2,
        model_reasoning={"qwen3.5:4b": "low"},
        num_predict=2048,
    )
    service.provider = FakeProvider(chunks, error)

    async def save_user(request):
        return conversation_id, [], {
            "model": request.model or "qwen3.5:4b",
            "temperature": request.temperature if request.temperature is not None else 0.2,
            "reasoning": request.reasoning if request.reasoning is not None else "low",
            "num_predict": request.num_predict or 2048,
        }

    async def retrieve_memories(message):
        return []

    async def save_assistant(conversation_id, message):
        saved_messages.append(message)

    async def process_memories(**kwargs):
        processed_memories.append(kwargs)
        return [], 0

    service._save_user_message = save_user
    service._retrieve_relevant_memories = retrieve_memories
    service._save_assistant_message = save_assistant
    service._process_memories = process_memories
    service._build_messages = lambda *args: []

    return service, saved_messages, processed_memories, conversation_id


def collect(service, request=None):
    async def run():
        return [
            event
            async for event in service.stream_chat(
                request or ChatRequest(message="Calculate 17 times 23")
            )
        ]

    return asyncio.run(run())


def test_successful_stream_preserves_thinking_and_saves_answer():
    service, saved, memories, conversation_id = make_service(
        chunks=[
            {"type": "thinking", "content": "Working through it."},
            {"type": "token", "content": "391"},
        ]
    )

    events = collect(service)

    assert [event["event"] for event in events] == [
        "start",
        "thinking",
        "token",
        "done",
    ]
    assert events[1]["content"] == "Working through it."
    assert saved == ["391"]
    assert len(memories) == 1
    assert events[-1]["conversation_id"] == str(conversation_id)


def test_reasoning_only_stream_does_not_complete():
    service, saved, memories, _ = make_service(
        chunks=[
            {"type": "thinking", "content": "Still reasoning."},
        ]
    )

    events = collect(service)

    assert events[-1]["event"] == "error"
    assert not any(event["event"] == "done" for event in events)
    assert saved == []
    assert memories == []


def test_interrupted_stream_does_not_complete():
    service, saved, memories, _ = make_service(
        chunks=[
            {"type": "thinking", "content": "Working."},
        ],
        error=LLMGenerationError("Connection lost"),
    )

    events = collect(service)

    assert events[-1]["event"] == "error"
    assert not any(event["event"] == "done" for event in events)
    assert saved == []
    assert memories == []


def test_partial_answer_followed_by_failure_is_not_saved():
    service, saved, memories, _ = make_service(
        chunks=[
            {"type": "token", "content": "The answer is "},
        ],
        error=LLMGenerationError("Connection lost"),
    )

    events = collect(service)

    assert any(
        event["event"] == "token"
        and event["content"] == "The answer is "
        for event in events
    )
    assert events[-1]["event"] == "error"
    assert not any(event["event"] == "done" for event in events)
    assert saved == []
    assert memories == []


def test_stream_passes_explicit_generation_settings_to_provider():
    service, _, _, _ = make_service(
        chunks=[{"type": "token", "content": "Done"}]
    )
    request = ChatRequest(
        message="Use a concise response",
        model="llama3:8b",
        temperature=0.4,
        reasoning=False,
        num_predict=512,
    )

    collect(service, request)

    assert service.provider.options == {
        "model": "llama3:8b",
        "temperature": 0.4,
        "reasoning": False,
        "num_predict": 512,
    }
