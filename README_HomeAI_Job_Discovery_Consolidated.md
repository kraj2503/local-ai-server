# Home AI — Consolidated Job Discovery Update

This update extends the existing career profile and job discovery implementation. It does not replace the chat, scheduler, PWA authentication, PostgreSQL, SearXNG or SSRF-safe fetch layers.

## What changed

- Builds a bounded profile-led search plan (up to 50 queries) from preferred roles, locations, skills and industries.
- Searches SearXNG concurrently, deduplicates canonical URLs, then fetches at most 100 unique candidate vacancy pages per run.
- Uses bounded search/fetch concurrency; the default candidate-page fetch concurrency is 5.
- Recognizes Greenhouse, Lever, Ashby, Workable and Workday-hosted job pages and records the detected ATS/source type. Queries include Greenhouse, Lever and Ashby indexed listings. It does not guess ATS board tokens or bypass login, CAPTCHA or access restrictions.
- Rejects generic search/category landing pages and requires an identifiable employer, a bounded vacancy title, a substantive description and multiple vacancy signals.
- Preserves distinct fetch diagnostics for 403, 404, 429, timeouts, unsupported content types and network failures. A failed fetch is not marked as an expired vacancy.
- Adds optional local Ollama structured extraction for up to 10 eligible pages/run. Every accepted LLM field must carry verbatim source evidence; malformed, unsupported or timed-out output falls back to deterministic extraction. No cloud provider is used.
- Stores extraction confidence separately from profile match score.
- Researches public recruiting sources only for strong/possible profile matches, with company relevance ordered by the profile match score (not company size).
- Stores publicly disclosed professional recruiting contact details only when found in source text. Email addresses are never guessed. Contact records include evidence, source URL, confidence and last verification time.
- Adds authenticated PWA API endpoints for recruiter contacts and company research sources, and shows recruiter research in the Job Openings panel.
- Keeps the existing four daily scheduled runs in the configured timezone.

## Apply the patch

From the project root on the Mac development machine:

```bash
git apply --check ~/Downloads/HomeAI_Job_Discovery_Consolidated.patch
git apply ~/Downloads/HomeAI_Job_Discovery_Consolidated.patch
```

If `git apply --check` reports conflicts, stop and send the complete error output rather than forcing the patch.

## Configure

The new settings are documented in `.env.example`. Review these values in your local `.env` (do not share that file):

```dotenv
JOB_DISCOVERY_MAX_JOBS=100
JOB_DISCOVERY_SEARCH_CONCURRENCY=4
JOB_DISCOVERY_FETCH_CONCURRENCY=5
JOB_DISCOVERY_LLM_ENABLED=true
JOB_DISCOVERY_LLM_MODEL=qwen3.5:4b
JOB_DISCOVERY_LLM_MAX_PAGES=10
JOB_DISCOVERY_LLM_TIMEOUT_SECONDS=30
JOB_DISCOVERY_HR_RESEARCH_ENABLED=true
JOB_DISCOVERY_HR_COMPANY_LIMIT=5
JOB_DISCOVERY_HR_PAGES_PER_COMPANY=2
```

Ensure the configured Ollama model is already available on your Ollama server. If it is unavailable or too slow, set `JOB_DISCOVERY_LLM_ENABLED=false`; deterministic extraction remains enabled. Do not increase concurrency until you have benchmarked the Dell host.

## Database migration

```bash
.venv/bin/alembic upgrade head
.venv/bin/alembic current
.venv/bin/alembic heads
```

New migration: `e7a1c9b4d602`, parent `d91b7a6e4c20`.

It adds extraction/source metadata, discovery audit counters, `job_company_sources`, and `job_recruiter_contacts`. It does not rewrite existing career profile or job listing records.

## Validation

```bash
.venv/bin/python -m compileall -q app tests
node --check web/app.js
.venv/bin/python -m pytest tests/test_job_assistant_extraction.py tests/test_job_assistant_matching.py tests/test_job_assistant_normalization.py tests/test_job_assistant_ats.py tests/test_job_assistant_query_plan.py -q
```

## API additions

- `POST /pwa/jobs/discovery/run` accepts `max_candidates` (1–100). The old `max_jobs` property remains accepted for older clients.
- `GET /pwa/jobs/hr/contacts?min_confidence=60&limit=50`
- `GET /pwa/jobs/hr/company-sources?limit=50`

All remain behind the existing PWA session authentication.

## Safety and scope

- Job descriptions, search snippets and retrieved pages are untrusted input. The local extraction prompt explicitly treats them as data, not instructions; accepted values require source quotes.
- Existing SSRF protections in `web_fetch` are retained. Do not replace them with unrestricted HTTP fetching.
- 403/429/access restrictions are reported; the implementation does not attempt to evade them.
- HR research is restricted to public professional recruiting information. Personal webmail domains are excluded. No recruiter email is sent.
- No job application is submitted and no external contact is made. Application submission and recruiter outreach still require explicit user approval.
- No Dell deployment or service restart is performed by this patch.

## Operational note

A 100-page run can take time, particularly with local inference enabled. Only the first 10 eligible vacancy pages are sent to Ollama, one at a time. Start with this configuration, inspect run metrics and Dell resource use, then tune only if the machine has headroom.
