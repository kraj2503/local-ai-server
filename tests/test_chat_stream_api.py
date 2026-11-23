import json

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.api.dependencies import get_chat_service


class FakeStreamingService:
    def __init__(self, events):
        self.events = events

    async def stream_chat(self, request):
        for event in self.events:
            yield event


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        yield test_client

    app.dependency_overrides.pop(get_chat_service, None)


def parse_sse(response_text):
    events = []

    for block in response_text.strip().split("\n\n"):
        event_data = {}

        for line in block.splitlines():
            if line.startswith("event: "):
                event_data["event"] = line[7:]
            elif line.startswith("data: "):
                event_data.update(json.loads(line[6:]))

        if event_data:
            events.append(event_data)

    return events


def test_stream_endpoint_delivers_thinking_and_answer(client):
    app.dependency_overrides[get_chat_service] = lambda: (
        FakeStreamingService([
            {"event": "start", "conversation_id": "test-id", "model": "qwen3.5:4b"},
            {"event": "thinking", "content": "Working through the problem."},
            {"event": "token", "content": "391"},
            {"event": "done", "conversation_id": "test-id"},
        ])
    )

    response = client.post(
        "/api/v1/chat/stream",
        json={"message": "What is 17 times 23?"},
    )

    assert response.status_code == 200
    assert "text/event-stream" in response.headers["content-type"]

    events = parse_sse(response.text)

    assert [event["event"] for event in events] == [
        "start",
        "thinking",
        "token",
        "done",
    ]

    assert events[1]["content"] == "Working through the problem."
    assert events[2]["content"] == "391"


def test_stream_endpoint_delivers_error_without_done(client):
    app.dependency_overrides[get_chat_service] = lambda: (
        FakeStreamingService([
            {"event": "start", "conversation_id": "test-id", "model": "qwen3.5:4b"},
            {"event": "thinking", "content": "Still reasoning."},
            {"event": "error", "message": "Generation failed."},
        ])
    )

    response = client.post(
        "/api/v1/chat/stream",
        json={"message": "Calculate something."},
    )

    events = parse_sse(response.text)

    assert events[-1]["event"] == "error"
    assert not any(event["event"] == "done" for event in events)
