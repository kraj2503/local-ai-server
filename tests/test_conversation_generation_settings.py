from types import SimpleNamespace

from app.schemas.chat import ChatRequest
from app.services.chat_service import ChatService


def make_service():
    service = ChatService.__new__(ChatService)
    service.settings = SimpleNamespace(
        default_model="qwen3.5:4b",
        default_temperature=0.7,
        model_reasoning={
            "qwen3.5:4b": "low",
            "qwen2.5:3b": False,
            "llama3:8b": False,
        },
        num_predict=2048,
    )
    return service


def test_existing_conversation_settings_are_preserved_when_omitted():
    service = make_service()
    conversation = SimpleNamespace(
        model="llama3:8b",
        temperature=0.25,
        reasoning=False,
        num_predict=1024,
    )

    result = service._resolve_generation_settings(
        ChatRequest(message="Continue"),
        conversation,
    )

    assert result == {
        "model": "llama3:8b",
        "temperature": 0.25,
        "reasoning": False,
        "num_predict": 1024,
    }


def test_switching_model_uses_that_models_configured_reasoning_default():
    service = make_service()
    conversation = SimpleNamespace(
        model="qwen3.5:4b",
        temperature=0.3,
        reasoning="high",
        num_predict=4096,
    )

    result = service._resolve_generation_settings(
        ChatRequest(message="Continue", model="qwen2.5:3b"),
        conversation,
    )

    assert result == {
        "model": "qwen2.5:3b",
        "temperature": 0.3,
        "reasoning": False,
        "num_predict": 4096,
    }


def test_explicit_reasoning_and_token_limit_override_saved_values():
    service = make_service()
    conversation = SimpleNamespace(
        model="qwen3.5:4b",
        temperature=0.3,
        reasoning="low",
        num_predict=2048,
    )

    result = service._resolve_generation_settings(
        ChatRequest(
            message="Continue",
            reasoning="high",
            num_predict=512,
        ),
        conversation,
    )

    assert result["reasoning"] == "high"
    assert result["num_predict"] == 512


def test_new_conversation_uses_application_defaults():
    service = make_service()
    conversation = SimpleNamespace(
        model=None,
        temperature=None,
        reasoning=None,
        num_predict=None,
    )

    result = service._resolve_generation_settings(
        ChatRequest(message="Start"),
        conversation,
    )

    assert result == {
        "model": "qwen3.5:4b",
        "temperature": 0.7,
        "reasoning": "low",
        "num_predict": 2048,
    }
