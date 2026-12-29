# Home AI: project reference

Single source of truth for how Home AI works, how to run it and what is left to do.
Last updated 2026-12-29 (`main` at the commit that added this file). Older patch notes, plans and status
snapshots were deleted because this file replaces them; they remain in git history.
Story Studio has its own notes: `docs/STORY_STUDIO_PROJECT_NOTES.md`. Next tasks: `docs/HANDOFF_next_steps_2026-12-29.md`.

## 1. What it is

A single-user, self-hosted AI server: FastAPI backend, installable PWA (`web/`), local inference through Ollama,
PostgreSQL, SearXNG for search, systemd service. Areas: chat with memory, Job Assistant (profile, discovery,
matching, tailored resumes, report email), Smart Home (Tuya, ongoing), Story Studio (prototype), notifications.
Inference is local only. No cloud LLM is used or allowed.

## 2. Where things run

| Item | Value |
|---|---|
| Production host | Home server, Ubuntu, 12 cores, 14 GiB RAM. `ssh user@home-server` (Tailscale) |
| Repo on the Dell | `/home/raj/Desktop/local-ai-server` (the live service runs from this checkout) |
| Dev checkout | Mac, `~/Desktop/Development/local-ai-server`. Edit, commit, push, then `git pull --ff-only` on the Dell |
| Service | `local-ai-server.service` (uvicorn on 127.0.0.1:8000). Also: ollama, postgresql@18-main, SearXNG (Docker, :8080), Stable Diffusion |
| Restart | `sudo systemctl restart local-ai-server && journalctl -u local-ai-server -n 20 --no-pager` |
| DB tunnel from the Mac | `ssh -N -L 5433:127.0.0.1:5432 user@home-server` |
| Models | `qwen3.5:4b` for job-page extraction |

Ground rules: never print or commit `.env`; ask before restarting the service, running alembic migrations or
anything that sends email; never send anything to employers or recruiters (Gmail SMTP is only for the report
email to the user); resume content comes only from the verified career profile (reorder and select, never
invent); say "ATS-readability checks passed", never "passes all ATS".

## 3. Repository map

| Path | Purpose |
|---|---|
| `app/api/routes/` | `chat`, `job_assistant`, `job_assistant_discovery`, `resume_manager`, `smart_home`, `story_studio*`, `pwa`, `scheduler` and others |
| `app/job_assistant/` | discovery, sources, ATS boards, extraction, matching, role matching, reporting, resume bundle, chat tools |
| `app/services/` | resume generation (LaTeX, DOCX), resume worker, profile parser, chat service |
| `app/db/models/`, `migrations/` | SQLAlchemy models; Alembic (single head `7a1c3e5d9b20`) |
| `app/cutout_tales/`, `tools/growkaz_cutout/` | Cutout Tales: script-to-video generator (section in the PWA, `/pwa/cutout-tales/*`). Jobs and files live on disk under `CUTOUT_TALES_OUTPUT_DIR`, no DB. Renderer is a standalone Python+pycairo tool with its own venv; setup in its README (`setup_dell.sh`, works with or without sudo). Planner (`spec_builder.py`) decides wide / close-up / door-reveal shots, tension lighting, stamps and an optional closing card deterministically; the local LLM only styles them. `options.py` feeds `/options` and `/check`, which power the story-prompt builder and script checker in the UI. Premade hand-crafted reel: `template=vault` |
| `web/` | PWA: `index.html`, `app.js`, `styles.css`, `sw.js` (bump `CACHE_NAME` when `web/*` changes) |
| `scripts/` | one-off tools, e.g. `deactivate_junk_listings.py` |
| `tests/` | pytest suite |

## 4. Job discovery pipeline

Runs twice daily, at 12:00 (noon) and 20:00 (8 pm) IST (`JOB_DISCOVERY_CRON`) or on demand (PWA button, chat tool).
`JobDiscoveryService.run` in `app/job_assistant/discovery_service.py`:

1. **Plan queries** (`query_planner.py`, max 40): every preferred title worldwide/remote; every title per preferred
   city; one query per Indian board (Instahyre, Hirist, Foundit, Wellfound jobs, Workable); Indian employers; ATS
   site queries (Greenhouse, Lever, Ashby, SmartRecruiters, iCIMS, Workday); startup boards; funding queries
   (global and Indian, Inc42/Entrackr). Nested `("a" OR "b")` groups return nothing on some engines, so the new
   queries use simple one-city, one-title forms.
2. **Search** via SearXNG (concurrency 4). **Funding** queries are run separately: headlines such as "X raises $N"
   and roundups "From A to B" become leads in `job_company_sources`. A lead is never a vacancy.
3. **Public feeds** (`sources.py`): Himalayas, Remote OK, We Work Remotely, Jobicy, Remotive. Filtered by role match.
4. **ATS board sweep** (`ats_boards.py`, new): reads the public list API of about 80 company boards (Greenhouse,
   Lever, Ashby, SmartRecruiters) plus every board seen in saved jobs plus boards found for recently funded companies
   (exact slug match, last 90 days). Keeps titles that match the profile roles, drops Staff/Principal and non-engineering
   titles, keeps locations in India, preferred cities or open remote ("Remote - California" is dropped). Unseen
   vacancies come first, juniors before seniors. Cap `JOB_DISCOVERY_ATS_MAX_CANDIDATES` (80).
5. **Fetch** candidates (cap `JOB_DISCOVERY_MAX_JOBS`, default 150, max 200): ATS postings through the public ATS
   API, everything else through the SSRF-safe web fetch. 401/403/429 are recorded and respected, never bypassed.
6. **Extract** (`extraction.py`): deterministic first; local Ollama for up to 10 pages per run with verbatim-evidence
   checks and a circuit breaker. **Rejected** as non-vacancies: search/category pages, and (new) listing-page titles
   such as "Remote Software Developer Jobs - Crossover" (`looks_like_listing_page_title`).
7. **Upsert and score** (`matching.py`, `deterministic_profile_aware_v3`): skills 50, title 20, location 10, arrangement 10,
   salary 10, industry 5, experience 5. Cap 49 with no identified skills, 74 with fewer than 3. Hard filters score 0.
   Titles are compared with `role_match.py`, which treats full stack / fullstack, AI / ML / GenAI / LLM and SDE as
   the same role families.
8. **Report**: see section 5.

Last verified run (manual, 2026-12-29 16:00 IST, search engines rate-limited): 166 sources, 99 candidates, 74 new,
35 of them scoring 50 or more. Earlier runs found 0 to 3 new jobs.

Search engine limits: SearXNG forwards to DuckDuckGo/Google CSE, which rate-limit bursts (CAPTCHA, "too many requests").
Do not fire large batches of test queries at it; the live service shares it.

## 5. Report email and tailored resumes

After each run one report is claimed per run (`job_discovery_report_deliveries.run_id` is unique). New strong/possible
matches with score at least `JOB_REPORT_RESUME_MIN_SCORE` (50), best first, up to `JOB_REPORT_RESUME_MAX_PER_RUN` (15),
get a `trigger=discovery` resume batch on the resume worker; the report waits (`awaiting_resumes`) and is sent when the
batch ends, or after `JOB_REPORT_RESUME_WAIT_MINUTES` (45) with whatever is ready. If resumes are impossible the workbook
goes out at once and the email says why. Email: Excel workbook `HomeAI_Job_Discovery.xlsx` plus
`<First>_<Last>_Resumes_<date>.zip` (`00_INDEX.csv` and one folder per job with PDF, DOCX and `job_link.txt`).

Resume generation is deterministic Python plus LuaLaTeX, no LLM. Every sentence is copied verbatim from the verified
profile. Per job it ranks entries and bullets by backed JD keywords, shows exact synonyms (`AWS (Amazon Web Services)`),
picks summary/headline variants, chooses A4 or Letter, and reports JD terms the profile cannot back as gaps. Output is
one page, single column, selectable text, with a DOCX twin and automated ATS-readability checks. Identical inputs
reuse the existing PDF. Prerequisites: `texlive-luatex texlive-latex-recommended texlive-latex-extra poppler-utils`,
`python-docx`.

File names: single downloads are `First_Last_<Role>.pdf|docx|tex`; the ZIP is `First_Last_Resumes_<date>.zip`; the name
comes from the profile revision the resume was built from. Inside the PDF the header is the name plus the profile
headline ("Software Developer"); metadata title is "<Name> - Resume".

Master resume upload (`POST /pwa/jobs/resume-manager/...`) stores an immutable private version and
deterministically fills empty profile sections from it (`resume_profile_parser.py`, never overwrites).

Settings: `JOB_REPORT_ATTACH_RESUMES`, `JOB_REPORT_RESUME_MIN_SCORE`, `JOB_REPORT_RESUME_MAX_PER_RUN`,
`JOB_REPORT_RESUME_WAIT_MINUTES`, `JOB_REPORT_ATTACHMENT_MAX_MB` (18), `RESUME_AUTO_COMPANY_RESEARCH` (false),
`RESUME_DATE_FORMAT` (`mm/yyyy`), `RESUME_PAPER_SIZE` (`auto`), `RESUME_STORAGE_DIR`, `RESUME_LATEX_ENGINE`,
`RESUME_LATEX_TIMEOUT_SECONDS`. Gmail SMTP (`GMAIL_SMTP_*`) is used only for this report.

## 6. Discovery settings

`JOB_DISCOVERY_SCHEDULE_ENABLED`, `_CRON`, `_TIMEZONE`, `_RESULTS_PER_QUERY` (15), `_MAX_SEARCH_QUERIES` (40),
`_MAX_JOBS` (150, max 200), `_SEARCH_CONCURRENCY` (4), `_FETCH_CONCURRENCY` (5), `_ATS_BOARDS_ENABLED`,
`_ATS_MAX_CANDIDATES` (80), `_FUNDING_RESEARCH_ENABLED`, `_FUNDING_COMPANY_LIMIT` (5), `_PUBLIC_FEEDS_ENABLED`,
`_JOBICY_*`, `_REMOTIVE_*`, `_LLM_ENABLED`, `_LLM_MODEL`, `_LLM_MAX_PAGES` (10), `_LLM_TIMEOUT_SECONDS`,
`_HR_RESEARCH_ENABLED`, `_HR_COMPANY_LIMIT`, `_HR_PAGES_PER_COMPANY`. All prefixed `JOB_DISCOVERY_`.
Recruiter research stores only publicly disclosed professional contacts, never guessed addresses, and nothing is sent.

## 7. Chat tools and PWA

Chat tools (offered only when the message is about jobs or resumes; regex `job_tool_intent` in `chat_service.py`):
`list_job_matches`, `get_job_discovery_status`, `run_job_discovery` (refuses if a run is in progress),
`tailor_resumes` (top N by score), `get_resume_batch_status`. Chat renders `[label](/pwa/...)` and http(s) links.

PWA: teal-on-slate design tokens with light theme, job cards with tailored-resume download, coverage chips, run history
with report status and ZIP download, Resume Manager with Manual/Auto labels. Chat, Smart Home, Inbox and Story Studio
still use the legacy CSS under the new tokens.

Useful endpoints: `GET /pwa/jobs/resume-manager/resumes/{id}/download?format=pdf|docx|tex`,
`GET /pwa/jobs/discovery/runs/{run_id}/resumes.zip`, `POST /pwa/jobs/discovery/run` (`max_candidates` 1 to 200),
`GET /pwa/jobs/hr/contacts`, `GET /pwa/jobs/hr/company-sources`.

## 8. Testing

```bash
node --check web/app.js
.venv/bin/python -m compileall -q app
.venv/bin/python -m pytest -q tests/test_job_chat_tools.py tests/test_resume_worker_auto.py tests/test_resume_manager.py \
  tests/test_resume_bundle.py tests/test_job_report_pipeline.py tests/test_job_discovery_history.py \
  tests/test_job_coverage.py tests/test_job_assistant_extraction.py tests/test_cutout_tales.py
.venv/bin/python -m pytest -q tests -k "job or match or source or sched or query or ats or feed or coverage or resume"
```

The full suite needs the database (tunnel on the Mac, direct on the Dell). Known old failure:
`tests/test_ollama_provider.py::test_generate_uses_per_call_context_override`. There are no DB-backed tests for the
new routes yet. Do not commit `app/__pycache__/main.cpython-313.pyc` (tracked by mistake; restore with `git checkout`).

## 9. Change log (2026-12-29)

- Reject listing/search pages saved as jobs; 17 existing junk rows deactivated with `scripts/deactivate_junk_listings.py`
  (dry run by default, `--apply` sets `is_active=false`, never deletes).
- ATS board sweep, Indian company boards, SmartRecruiters, funded-company board probing, Indian funding queries and roundup
  headline parsing, India-first query plan, role-variant matching, candidate cap 100 to 200.
- Resume download and ZIP names use the candidate name and role instead of "HomeAI".
- Earlier the same day: report email with tailored-resume ZIP, ATS hardening, profile import from the master resume,
  UI redesign, Phase 4 UI/API, removal of the per-job application email, job and resume chat tools.

## 10. Open items

1. Smoke-test chat tools in a real conversation ("show my top 5 jobs", "tailor resumes for my top 3").
2. Seniority: the user has 2.5+ years of experience (first role started 2024-07). Senior roles (usually 5+ years) still enter at scores 55 to 77; add a mild score penalty, not a filter.
3. Some ATS-sourced jobs have no company name; fill it from the board.
4. "Re-evaluate + tailor all active jobs" made a 554-resume batch; change it to top N by score.
5. Mark resumes outdated when the profile revision changes; add Regenerate.
6. Profile editor for `summary_variants`, `headline_variants`, `skill_groups`.
7. Profile facts for the user to decide: grade 9.01 or 9.05, institution capitalisation, headline Software Developer vs
   Software Engineer, whether to add "Generative AI".
8. Drop legacy email columns and table (production migration, needs OK).
9. DB-backed tests for the new routes.
10. Restyle Chat, Smart Home, Inbox and Story Studio; dedupe the repeated `:root` blocks in `styles.css`.
11. Verify the Indian-site queries (Instahyre, Hirist, Foundit, Wellfound, Workable) once search engines recover.
12. Smart Home: Tuya cloud login was never confirmed end to end; LAN discovery work continues.
13. Optional: passwordless restart via a sudoers entry; Phase 3 bullet rewording only if the user asks (every number, noun and
    technology must already appear in the source bullet; user approves each variant).
