# Home AI

A self-hosted personal AI server with a FastAPI backend, browser UI/PWA, local model providers, persistent workflows, and modular assistants.

Repository: https://github.com/kraj2503/local-ai-server

> Active development. Updated 2026-12-29. Experimental Blender Story Studio scripts and assets in `~/homeai-story-studio` are not yet confirmed to be committed in this repository.

## Capabilities

- Local AI chat through a provider abstraction (Ollama in the documented Dell deployment).
- Persistent conversations and memory workflows.
- Job Assistant: career profile, discovery (search, public feeds, company ATS boards incl. Indian companies, funding watch), matching/scoring, tailored one-page resumes (PDF and DOCX) and a four-times-daily report email with a resume ZIP.
- Smart-home device discovery and control integrations (Tuya work remains ongoing).
- Story Studio: story/package generation, episode/run persistence, narration, image generation, and animatic workflows.
- Browser-based UI/PWA.

## Repository map

| Path | Purpose |
|---|---|
| `app/api/routes/` | FastAPI endpoints for chat, jobs, resumes, smart home, Story Studio, and related workflows |
| `app/core/` | Configuration and shared infrastructure |
| `app/db/models/` | SQLAlchemy persistence models |
| `app/job_assistant/` | Job discovery and assistant services |
| `app/story_studio/` | Story Studio services |
| `migrations/` | Alembic migrations |
| `web/` | Browser UI and PWA assets |
| `deploy/`, `infra/` | Deployment and infrastructure |
| `tests/` | Automated tests |

## Technology

Python, FastAPI, SQLAlchemy, Alembic, Ollama, LangChain/LangGraph components, HTML/CSS/JavaScript, FFmpeg, Piper TTS, Blender (experimental animation/rendering), and stable-diffusion.cpp (local image generation).

Exact Python dependencies are in `requirements.txt`. Blender, Ollama, FFmpeg, Piper, and stable-diffusion.cpp may require separate installation.

## Development setup

```bash
git clone https://github.com/kraj2503/local-ai-server.git
cd local-ai-server
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# Edit .env with local values; never commit it.
alembic upgrade head
pytest
```

Check the current application entry point and deployment configuration before starting Uvicorn; deployment details are host-specific.

## Story Studio

The backend creates story packages and animatics. The longer-term direction is a story-aware cinematic pipeline for 45–60 second vertical shorts: narrative beats, shot planning, reusable environments, Hero Boy character animation, camera direction, prop interaction, continuity, narration synchronization, and render validation.

The current still-image animatic path (FFmpeg pan/zoom/fades) is a prototype, not the intended final character-animation system. See [Story Studio project notes](docs/STORY_STUDIO_PROJECT_NOTES.md).

## Documentation

- [Project reference: architecture, operations, job pipeline, resumes, settings, open items](docs/PROJECT.md)
- [Next steps for a fresh session](docs/HANDOFF_next_steps_2026-12-29.md)
- [Story Studio project notes and engineering handoff](docs/STORY_STUDIO_PROJECT_NOTES.md)

## Security and Git hygiene

Never commit secrets, `.env`, credentials, tokens, private certificates, database files, personal career/application data, model weights, caches, or generated media. Keep local endpoints private unless protected by authentication and a secured network/reverse proxy. Review `.gitignore` before adding files. Use Git LFS or an artifact store for approved large assets.

## Engineering principles

- Verified user data is the source of truth.
- Keep provider-specific logic behind service interfaces.
- Make long-running generation observable, resumable, and cancellable.
- Prefer deterministic, testable transformations.
- Document prototype status and known limitations honestly.
