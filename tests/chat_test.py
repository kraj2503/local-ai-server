import pytest

from uuid import uuid4
from fastapi.testclient import TestClient

from app.main import app
from app.api.dependencies import get_chat_service
from app.schemas.chat import ChatResponse

client = TestClient(app)


class MockChatService:

    async def process_chat(self, request):

        conversation_id = request.conversation_id or uuid4()

        return ChatResponse(
            conversation_id=conversation_id,
            message=f"Mock response to: {request.message}",
            model=request.model or "qwen2.5:3b",
            status="completed",
        )


@pytest.fixture(autouse=True)
def override_chat_service():

    app.dependency_overrides[get_chat_service] = lambda: MockChatService()

    yield

    app.dependency_overrides.pop(get_chat_service, None)


def test_chat_endpoint():

    response = client.post("/api/v1/chat", json={"message": "Hello AI!"})

    assert response.status_code == 200

    data = response.json()

    assert data["message"] == "Mock response to: Hello AI!"
    assert data["model"] == "qwen2.5:3b"
    assert data["status"] == "completed"
    assert data["conversation_id"] is not None


def test_chat_with_existing_conversation_id():

    conversation_id = str(uuid4())

    response = client.post(
        "/api/v1/chat",
        json={
            "conversation_id": conversation_id,
            "message": "Continue our conversation",
        },
    )

    assert response.status_code == 200

    assert response.json()["conversation_id"] == conversation_id


def test_chat_with_invalid_empty_message():

    response = client.post("/api/v1/chat", json={"message": ""})

    assert response.status_code == 422
