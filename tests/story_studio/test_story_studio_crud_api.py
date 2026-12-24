from datetime import datetime, timezone
import uuid

import pytest
from fastapi.testclient import TestClient

from app.api.routes import story_studio
from app.core.pwa_auth import require_pwa_session
from app.db.models.story_studio import StoryStudioEpisode, StoryStudioProject
from app.db.session import get_db_session
from app.main import app


ORIGIN = "https://home-server"


class FakeResult:
    def __init__(self, items):
        self._items = items

    def all(self):
        return self._items


class FakeAsyncSession:
    def __init__(self):
        self.projects = {}
        self.episodes = {}

    async def get(self, model, item_id):
        store = self.projects if model is StoryStudioProject else self.episodes
        return store.get(item_id)

    def add(self, item):
        now = datetime.now(timezone.utc)
        if item.id is None:
            item.id = uuid.uuid4()
        if item.created_at is None:
            item.created_at = now
        if item.updated_at is None:
            item.updated_at = now
        if item.status is None:
            item.status = "draft"

        store = self.projects if isinstance(item, StoryStudioProject) else self.episodes
        store[item.id] = item

    async def scalars(self, statement):
        model = statement.column_descriptions[0]["entity"]
        store = self.projects if model is StoryStudioProject else self.episodes
        return FakeResult(list(store.values()))

    async def commit(self):
        return None

    async def refresh(self, item):
        item.updated_at = datetime.now(timezone.utc)

    async def delete(self, item):
        store = self.projects if isinstance(item, StoryStudioProject) else self.episodes
        store.pop(item.id, None)


@pytest.fixture
def db():
    return FakeAsyncSession()


@pytest.fixture
def client(db):
    async def override_db():
        yield db

    app.dependency_overrides[require_pwa_session] = lambda: None
    app.dependency_overrides[get_db_session] = override_db

    with TestClient(app) as test_client:
        yield test_client

    app.dependency_overrides.pop(require_pwa_session, None)
    app.dependency_overrides.pop(get_db_session, None)


def _headers():
    return {"Origin": ORIGIN}


def test_project_create_get_update_delete(client):
    created = client.post(
        "/pwa/story-studio/projects",
        json={"title": "The Mysterious Portal", "description": "A short adventure"},
        headers=_headers(),
    )
    assert created.status_code == 201
    project = created.json()
    project_id = project["id"]
    assert project["title"] == "The Mysterious Portal"
    assert project["status"] == "draft"

    fetched = client.get(f"/pwa/story-studio/projects/{project_id}")
    assert fetched.status_code == 200
    assert fetched.json()["description"] == "A short adventure"

    updated = client.patch(
        f"/pwa/story-studio/projects/{project_id}",
        json={"status": "active", "title": "The Portal"},
        headers=_headers(),
    )
    assert updated.status_code == 200
    assert updated.json()["title"] == "The Portal"
    assert updated.json()["status"] == "active"

    deleted = client.delete(
        f"/pwa/story-studio/projects/{project_id}",
        headers=_headers(),
    )
    assert deleted.status_code == 204

    missing = client.get(f"/pwa/story-studio/projects/{project_id}")
    assert missing.status_code == 404


def test_episode_create_get_update_delete(client):
    project = client.post(
        "/pwa/story-studio/projects",
        json={"title": "The Mysterious Portal"},
        headers=_headers(),
    ).json()

    created = client.post(
        f"/pwa/story-studio/projects/{project['id']}/episodes",
        json={
            "title": "Episode 1",
            "synopsis": "Hero discovers a portal.",
            "story_text": "A mysterious light appears.",
            "narration_text": "One evening, Hero found a portal.",
        },
        headers=_headers(),
    )
    assert created.status_code == 201
    episode = created.json()
    episode_id = episode["id"]
    assert episode["project_id"] == project["id"]
    assert episode["status"] == "draft"

    fetched = client.get(f"/pwa/story-studio/episodes/{episode_id}")
    assert fetched.status_code == 200
    assert fetched.json()["narration_text"] == "One evening, Hero found a portal."

    updated = client.patch(
        f"/pwa/story-studio/episodes/{episode_id}",
        json={"status": "scripted", "narration_text": "Updated narration."},
        headers=_headers(),
    )
    assert updated.status_code == 200
    assert updated.json()["status"] == "scripted"
    assert updated.json()["narration_text"] == "Updated narration."

    deleted = client.delete(
        f"/pwa/story-studio/episodes/{episode_id}",
        headers=_headers(),
    )
    assert deleted.status_code == 204

    missing = client.get(f"/pwa/story-studio/episodes/{episode_id}")
    assert missing.status_code == 404


def test_project_and_episode_writes_require_same_origin(client):
    project = client.post(
        "/pwa/story-studio/projects",
        json={"title": "Origin test"},
        headers=_headers(),
    ).json()

    response = client.post(
        f"/pwa/story-studio/projects/{project['id']}/episodes",
        json={"title": "Episode"},
    )
    assert response.status_code == 403

    response = client.patch(
        f"/pwa/story-studio/projects/{project['id']}",
        json={"title": "Changed"},
    )
    assert response.status_code == 403


def test_patch_rejects_null_required_fields(client):
    project = client.post(
        "/pwa/story-studio/projects",
        json={"title": "Validation test"},
        headers=_headers(),
    ).json()

    response = client.patch(
        f"/pwa/story-studio/projects/{project['id']}",
        json={"title": None},
        headers=_headers(),
    )
    assert response.status_code == 422


def test_create_episode_rejects_unknown_project(client):
    response = client.post(
        f"/pwa/story-studio/projects/{uuid.uuid4()}/episodes",
        json={"title": "Orphan episode"},
        headers=_headers(),
    )
    assert response.status_code == 404


def test_episode_narration_generates_audio_and_persists_metadata(
    client, db, tmp_path, monkeypatch
):
    import wave
    from pathlib import Path
    from types import SimpleNamespace

    project = StoryStudioProject(title="Narration test")
    db.add(project)

    episode = StoryStudioEpisode(
        project_id=project.id,
        title="Episode 1",
        narration_text="Hello, Hero!",
    )
    db.add(episode)

    narration_id = "e" * 32
    raw = tmp_path / f"{narration_id}_piper.wav"
    final = tmp_path / f"{narration_id}_narration.wav"

    def make_wav(path: Path):
        with wave.open(str(path), "wb") as audio:
            audio.setnchannels(1)
            audio.setsampwidth(2)
            audio.setframerate(22050)
            audio.writeframes(b"\x00\x00" * 22050)

    make_wav(raw)
    make_wav(final)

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
        f"/pwa/story-studio/episodes/{episode.id}/narrations",
        headers=_headers(),
    )

    assert response.status_code == 200
    data = response.json()
    assert data["episode_id"] == str(episode.id)
    assert data["id"] == narration_id
    assert data["duration_seconds"] == 1.0
    assert data["sample_rate_hz"] == 22050
    assert data["channels"] == 1
    assert data["pitch_semitones"] == 3.0
    assert data["speed"] == 1.1

    saved = client.get(f"/pwa/story-studio/episodes/{episode.id}")
    assert saved.status_code == 200
    saved_data = saved.json()
    assert saved_data["narration_id"] == narration_id
    assert saved_data["narration_duration_seconds"] == 1.0
    assert saved_data["narration_sample_rate_hz"] == 22050
    assert saved_data["narration_channels"] == 1
    assert saved_data["narration_pitch_semitones"] == 3.0
    assert saved_data["narration_speed"] == 1.1


def test_episode_narration_rejects_missing_text(client, db):
    project = StoryStudioProject(title="Missing narration")
    db.add(project)

    episode = StoryStudioEpisode(
        project_id=project.id,
        title="Episode without narration",
    )
    db.add(episode)

    response = client.post(
        f"/pwa/story-studio/episodes/{episode.id}/narrations",
        headers=_headers(),
    )

    assert response.status_code == 422


def test_episode_narration_rejects_unknown_episode(client):
    response = client.post(
        f"/pwa/story-studio/episodes/{uuid.uuid4()}/narrations",
        headers=_headers(),
    )

    assert response.status_code == 404


def test_episode_narration_requires_same_origin(client, db):
    project = StoryStudioProject(title="Origin test")
    db.add(project)

    episode = StoryStudioEpisode(
        project_id=project.id,
        title="Episode",
        narration_text="Hello",
    )
    db.add(episode)

    response = client.post(
        f"/pwa/story-studio/episodes/{episode.id}/narrations",
    )

    assert response.status_code == 403
