import wave
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.core.pwa_auth import require_pwa_session
from app.main import app
from app.api.routes import story_studio


def _make_wav(path: Path):
    with wave.open(str(path), "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(22050)
        audio.writeframes(b"\x00\x00" * 22050)


@pytest.fixture
def client():
    app.dependency_overrides[require_pwa_session] = lambda: None
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.pop(require_pwa_session, None)


def test_create_narration_returns_metadata_and_private_urls(client, tmp_path, monkeypatch):
    narration_id = "a" * 32
    raw = tmp_path / f"{narration_id}_piper.wav"
    final = tmp_path / f"{narration_id}_narration.wav"
    _make_wav(raw)
    _make_wav(final)

    async def fake_generate(text):
        assert text == "Hello, Hero!"
        return SimpleNamespace(
            raw_audio_path=raw,
            audio_path=final,
            pitch_semitones=3.0,
            speed=1.1,
        )

    monkeypatch.setattr(
        story_studio.story_studio_voice_service,
        "generate_narration",
        fake_generate,
    )

    response = client.post(
        "/pwa/story-studio/narrations",
        json={"text": "Hello, Hero!"},
        headers={"Origin": "https://home-server"},
    )

    assert response.status_code == 200
    data = response.json()
    assert data["id"] == narration_id
    assert data["duration_seconds"] == 1.0
    assert data["sample_rate_hz"] == 22050
    assert data["channels"] == 1
    assert data["pitch_semitones"] == 3.0
    assert data["speed"] == 1.1
    assert data["audio_url"].endswith("/final")
    assert data["raw_audio_url"].endswith("/raw")
    assert str(tmp_path) not in response.text


def test_create_narration_rejects_missing_origin(client):
    response = client.post(
        "/pwa/story-studio/narrations",
        json={"text": "Hello"},
    )
    assert response.status_code == 403


def test_create_narration_rejects_empty_text(client):
    response = client.post(
        "/pwa/story-studio/narrations",
        json={"text": "   "},
        headers={"Origin": "https://home-server"},
    )
    assert response.status_code == 422


def test_download_narration_returns_generated_wav(client, tmp_path, monkeypatch):
    narration_id = "b" * 32
    raw = tmp_path / f"{narration_id}_piper.wav"
    _make_wav(raw)

    monkeypatch.setattr(
        story_studio.story_studio_voice_service,
        "_storage_root",
        lambda: tmp_path,
    )

    response = client.get(
        f"/pwa/story-studio/narrations/{narration_id}/raw"
    )

    assert response.status_code == 200
    assert response.headers["content-type"] == "audio/wav"
    assert response.headers["cache-control"] == "private, no-store"
    assert response.content[:4] == b"RIFF"


def test_download_narration_rejects_path_traversal(client):
    response = client.get(
        "/pwa/story-studio/narrations/../../etc/passwd/raw"
    )
    assert response.status_code in {404, 422}


def test_download_narration_rejects_unknown_track(client):
    response = client.get(
        f"/pwa/story-studio/narrations/{'c' * 32}/other"
    )
    assert response.status_code == 404


def test_story_studio_requires_pwa_session():
    with TestClient(app) as unauthenticated:
        response = unauthenticated.get(
            f"/pwa/story-studio/narrations/{'d' * 32}/raw"
        )
    assert response.status_code == 401
