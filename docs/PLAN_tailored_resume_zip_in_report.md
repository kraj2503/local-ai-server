# Plan: tailored-resume ZIP in the job discovery email (+ ATS hardening, UI later)

Audience: the implementing agent (Sonnet 5.5). Read this whole file before writing code.
Written: 2026-12-29. Repo: `local-ai-server` (FastAPI + async SQLAlchemy/PostgreSQL + Alembic, vanilla-JS PWA in `web/`).

---

## 0. Where the work happens (read first)

All implementation, testing and running happen **on the Dell server, not the Mac**.

| Item | Value |
|---|---|
| SSH | `ssh user@home-server` (Tailscale — works). `user@home-server` (LAN) only works on the home network; it timed out on 2026-12-29. |
| Repo | `/home/raj/Desktop/local-ai-server` (branch `main`, clean, in sync with `origin/main`) |
| OS / HW | Ubuntu 26.04.1, 12 cores, 14 GiB RAM (≈9 GiB available), 48 GB free disk |
| Service | systemd `local-ai-server.service`, `User=raj`, `.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000` |
| Also running | `ollama.service`, `postgresql@18-main`, Docker (SearXNG), `local-ai-story-image.service` (Stable Diffusion — shares RAM/CPU; watch memory during LaTeX batches) |
| Already installed | `lualatex`, `pdftotext`, TeX packages `enumitem`/`titlesec`/`microtype`, `.venv` |
| Missing | `python-docx` (phase 2.4 → add to `requirements.txt`, `.venv/bin/pip install -r requirements.txt`) |
| Alembic head | `6e2f9a1c4b70` → parent the new migration on whatever `alembic heads` prints at the time |
| `.env` | `JOB_REPORT_EMAIL_ENABLED=true` already. Never print or commit `.env`. |

The Dell checkout is **5 commits ahead of the Mac** (Story Studio work, `docs/HOME_AI_PROJECT_STATUS_2026-12-28.md`).
None of the files this plan touches differ except `app/core/config.py` (Story Studio settings added) —
add new settings without disturbing those. The Mac copy is stale; don't develop there.

Workflow on the Dell:
- Work on a branch (`git switch -c feat/report-resume-zip`), commit per step, push to `origin`; the user
  merges. Don't commit to `main` directly.
- The service runs from the same checkout. **Restarting `local-ai-server.service` or running
  `alembic upgrade head` on the live DB affects production** (4 scheduled discovery runs/day at
  07/11/15/19 Asia/Kolkata, which email the user). Ask the user before each restart/migration, and
  avoid doing them within ~15 minutes of a scheduled run.
- Tests: `.venv/bin/python -m pytest -q` in the repo. The real-LaTeX test runs here (not skipped).
- For a manual end-to-end check, prefer a small `max_candidates` and confirm with the user first,
  since it sends a real email.

## 1. Goal (what the user asked for)

Today, each discovery run (scheduled 4×/day, or manual) finds jobs, scores them against the career
profile, and emails an Excel workbook. The user wants:

1. The **same email** to also carry a **ZIP** containing **one tailored resume per newly found job that
   suits them** (strong/possible match).
2. Each resume is **custom-built for that job** and **ATS-safe** (Workday, Greenhouse, Lever, iCIMS,
   Taleo, SmartRecruiters, Ashby…).
3. Optimise the pipeline end to end (speed, sorting, report quality).
4. **Later**: UI for all of this in the PWA (phase 4 below; do not start it until phases 0–3 pass).

## 2. Non-negotiable constraints (already in the codebase — keep them)

- **No fabrication.** Resume content comes only from the verified structured career profile
  (`CareerProfileRevision.snapshot`). Ranking, selecting, ordering and *exact-synonym* expansion are
  allowed; inventing skills, metrics, titles or achievements is not. Never add a JD keyword to the resume
  that the profile cannot back. (See `build_resume_sections` docstring in
  `app/services/latex_resume_service.py`.)
- **Nothing is sent to employers/recruiters automatically.** The report goes only to
  `JOB_REPORT_EMAIL_TO` (the user). Per-job recruiter emails remain manual with confirmation.
- **Idempotent email delivery.** One report per discovery run (`job_discovery_report_deliveries.run_id`
  unique claim). Uncertain SMTP outcomes → `unknown`, never auto-retried.
- Private artefacts stay under `RESUME_STORAGE_DIR` (0700/0600), never under `web/`.
- Local-only inference (Ollama). No cloud LLM.
- Don't claim "passes all ATS". Implement measurable checks and report them; wording in emails/UI must
  stay honest ("ATS-readability checks passed"), consistent with existing `layout_note`.

## 3. Current state (verified by reading the code)

| Area | File | State |
|---|---|---|
| Discovery run | `app/job_assistant/discovery_service.py` (`JobDiscoveryService.run`) | Works; writes `JobListing`, `JobMatch`, `JobDiscoveryRunJob(discovery_status="new")`. |
| Scheduled task | `app/job_assistant/tasks.py` | Runs discovery, then **immediately** calls `deliver_discovery_report`. |
| Manual run | `app/api/routes/job_assistant_discovery.py:83` | Same, **inside the HTTP request** (blocks the request while SMTP runs). |
| Report | `app/job_assistant/reporting.py` | xlsx with sheets "Newly Discovered" + "All Jobs Discovered", **sorted by `discovered_at`, not by score**. Plain-text body. Only one attachment (xlsx). No matched/missing skills columns. |
| Matching | `app/job_assistant/matching.py` | Deterministic; categories `strong_match` (≥75), `possible_match` (≥50), `poor_match`. |
| Tailoring worker | `app/services/resume_manager_worker.py` | Durable, leased, sequential queue. Per item: re-score → company research (SearXNG) → LaTeX → `TailoredResume`. Started in `app/main.py`. |
| Batch creation | `app/services/resume_manager_service.py:263` `create_resume_batch` | **Manual only**, takes **all active jobs**, refuses if any batch is queued/processing, raises `HTTPException` (API-coupled). |
| Generator | `app/services/latex_resume_service.py` | One-page LuaLaTeX PDF, A4 only, single column, verbatim profile text ranked by token overlap, validates page count / text layer / name / email / size. Uses `—` and `–` separators, `Mon YYYY` dates. No keyword-coverage metric. No DOCX. No PDF metadata. Up to 4 full LaTeX compiles per job. |
| Tests | `tests/test_resume_manager.py`, `tests/test_job_assistant_*` | No tests for `reporting.py`. LuaLaTeX test skips when the engine is absent; on the Dell both `lualatex` and `pdftotext` exist, so it runs. |

## 4. Target design

```
Discovery run (scheduled/manual)
  └─ finishes → select NEW jobs of this run with category in {strong, possible}
                (score ≥ JOB_REPORT_RESUME_MIN_SCORE), sort by score desc, cap at MAX_PER_RUN
     └─ enqueue ResumeBatchRun(trigger="discovery", discovery_run_id=run.id, skip_research=True)
     └─ report delivery row → status "awaiting_resumes" (claim made now, so only one report per run)
Resume worker processes the batch (existing durable queue)
  └─ when batch reaches a terminal state → deliver report for discovery_run_id:
        xlsx (sorted by score, new columns) + ZIP of ready resumes + HTML/plain body
Fallback: report-wait sweeper sends the report WITHOUT/with partial ZIP if the batch is not
          terminal after JOB_REPORT_RESUME_WAIT_MINUTES, or if attaching is disabled/impossible
          (no LaTeX engine, no active resume version, profile incomplete) — and says why in the body.
```

Key rule: **the discovery task must never wait synchronously for tailoring.** Delivery is triggered
by batch completion (worker hook) or the sweeper, whichever comes first, guarded by the existing
unique-claim row so only one email goes out.

## 5. Phases and tasks

### Phase 0 — hygiene (small, do first)
1. On the Dell: `git pull`, create the feature branch, run `.venv/bin/python -m pytest -q`, record the baseline
   (note any pre-existing failures; don't fix unrelated ones without asking).
2. Copy this plan into the Dell repo at `docs/` if it isn't there already.

### Phase 1 — automatic tailoring for discovery runs + ZIP in the email (core ask)

**1.1 Migration** (`migrations/versions/…_auto_tailor_report_zip.py`; run `alembic heads` first and
parent on the single current head — there have been merge heads before):
- `resume_batch_runs`: `trigger VARCHAR(20) NOT NULL DEFAULT 'manual'`,
  `discovery_run_id UUID NULL FK job_discovery_runs.id ON DELETE SET NULL` (index),
  `options JSONB NOT NULL DEFAULT '{}'` (e.g. `{"skip_research": true}`).
- `tailored_resumes`: `docx_relative_path VARCHAR(1000) NULL` (phase 2),
  `keyword_coverage JSONB NOT NULL DEFAULT '{}'` (phase 2),
  index on `(job_id, profile_revision, resume_version_id)` for reuse lookup.
- `job_discovery_report_deliveries`: `resume_batch_id UUID NULL`, `attached_resume_count INT DEFAULT 0`,
  `zip_sha256 VARCHAR(64) NULL`, `ready_after TIMESTAMPTZ NULL` (deadline for the sweeper).
  New allowed status value `awaiting_resumes` (status is a plain string column — check model).
- Mirror all columns in `app/db/models/resume_manager.py` and `app/db/models/job_discovery_report.py`.

**1.2 Config** (`app/core/config.py` + `.env.example`):
```
JOB_REPORT_ATTACH_RESUMES=true
JOB_REPORT_RESUME_MIN_SCORE=50          # ≥ possible_match
JOB_REPORT_RESUME_MAX_PER_RUN=15        # bound LaTeX time per run
JOB_REPORT_RESUME_WAIT_MINUTES=45       # then send without waiting further
JOB_REPORT_ATTACHMENT_MAX_MB=18         # Gmail limit is 25 MB after base64 (+33%)
RESUME_AUTO_COMPANY_RESEARCH=false      # auto batches skip SearXNG research by default
```

**1.3 Decouple batch creation from HTTP** (`app/services/resume_manager_service.py`):
- Extract a domain function `enqueue_resume_batch(session, *, job_ids, trigger, discovery_run_id=None,
  options=None) -> ResumeBatchRun | None` that raises a domain error (new `ResumeBatchUnavailable`
  with a `reason` code: `no_latex`, `no_profile`, `no_resume_version`, `no_jobs`) instead of
  `HTTPException`. `create_resume_batch` (manual endpoint) becomes a thin wrapper that maps the
  error to the current HTTP codes and keeps its current behaviour (all active jobs, block if busy).
- Auto batches **may queue behind** an active batch (worker is sequential; that is fine). Only the
  manual path keeps the "already queued or processing" 409.
- **Reuse**: in the worker, before generating, look for an existing `TailoredResume` with the same
  `job_id`, `profile_revision`, `resume_version_id` whose files still exist and whose sha256 matches;
  if found, copy the row reference (new `TailoredResume` row pointing at the same files is fine) and
  mark the item ready. Saves compile time across the 4 daily runs.

**1.4 Hook discovery → batch** (new module `app/job_assistant/report_pipeline.py`):
- `async def start_report_pipeline(session, run) -> str`:
  1. If email disabled/not configured → return as today.
  2. Claim the delivery row (move the claim logic out of `deliver_discovery_report` into a helper).
  3. If `JOB_REPORT_ATTACH_RESUMES` is false → deliver immediately (today's behaviour).
  4. Select candidate jobs: `JobDiscoveryRunJob.run_id == run.id AND discovery_status == 'new'`
     joined with the `JobMatch` for the current profile revision, `score >= MIN_SCORE`, order by
     score desc, limit `MAX_PER_RUN`.
  5. None → deliver immediately (body says "no new suitable jobs → no resumes").
  6. Else `enqueue_resume_batch(trigger="discovery", discovery_run_id=run.id,
     options={"skip_research": not RESUME_AUTO_COMPANY_RESEARCH})`; on `ResumeBatchUnavailable`
     deliver immediately with the reason in the body. Otherwise set delivery `status="awaiting_resumes"`,
     `resume_batch_id`, `ready_after = now + WAIT_MINUTES`.
- Replace the `deliver_discovery_report` calls in `app/job_assistant/tasks.py` and the manual route
  with `start_report_pipeline`. In the manual route, run it via `asyncio.create_task` with its own
  session (don't hold the request open) — or keep awaiting it, since it no longer sends mail when
  resumes are attached; pick one and test it.

**1.5 Worker completion hook** (`resume_manager_worker.py`):
- Honour `run.options["skip_research"]`: skip the `company_research` stage (still set a minimal email
  draft so the manual UI keeps working).
- When `_process_run` sets a terminal status and `run.discovery_run_id` is set, call
  `deliver_pending_report(discovery_run_id)` (in its own session, wrapped in try/except + logging —
  a report failure must never crash the worker loop).
- Cancelled auto batch → still deliver, with whatever is ready.

**1.6 Sweeper** — the report must go out even if the worker dies or is stuck:
- Add a cheap periodic check (reuse the resume worker's poll loop, every ~60 s, or the scheduler):
  deliveries with `status='awaiting_resumes' AND ready_after < now()` → `deliver_pending_report`.
- `deliver_pending_report` atomically transitions `awaiting_resumes → sending`
  (`UPDATE … WHERE status='awaiting_resumes' RETURNING`) so the hook and the sweeper can't both send.

**1.7 ZIP builder** (`app/job_assistant/resume_bundle.py`):
- Input: `resume_batch_id`. Read `TailoredResume` rows of `ready` items, verify each file's sha256
  against the row (skip + note on mismatch), resolve paths via `resolve_private_path`.
- Layout (ASCII-safe, ≤ 80 chars per segment, collision-safe):
  ```
  HomeAI_Resumes_<YYYY-MM-DD_HHMM>.zip
    00_INDEX.csv                         rank, score, category, company, role, location, job_url, apply_url, folder, keyword_coverage
    01_<Company>_<Role>_<score>/
        <First>_<Last>_Resume.pdf         # name recruiters see after upload; never "resume (3).pdf"
        <First>_<Last>_Resume.docx        # phase 2
        job_link.txt                      # apply URL + ATS detected
  ```
- Order folders by score desc. Enforce `JOB_REPORT_ATTACHMENT_MAX_MB` on the compressed size: drop
  the lowest-scored folders until it fits and list the dropped ones in the email body.
- `zipfile.ZIP_DEFLATED`, deterministic timestamps; build in memory (sizes are small, ~60–120 KB/PDF).

**1.8 Report changes** (`app/job_assistant/reporting.py`):
- `_smtp_send` takes a list of `(bytes, maintype, subtype, filename)` attachments.
- Workbook:
  - Sort both sheets by **match score desc** (nulls last), then `discovered_at` desc.
  - New columns: `Matched Skills`, `Missing Skills`, `Tailored Resume` (zip folder name / "not
    generated: <reason>"), `ATS Keyword Coverage %` (phase 2; blank until then).
  - Make `Job URL`/`Application URL` real hyperlinks; header bold; conditional fill on score
    (≥75 green, 50–74 amber). Keep exactly two sheets (the body text promises that) or update the text.
- Body: send `multipart/alternative` (plain + small HTML table of the top ≤10 new matches: score,
  role, company, link). Add lines: resumes attached N, skipped M (reasons), dropped for size K.
- Subject: `Home AI job discovery: {new} new, {n_resumes} tailored resumes ({status})`.

**1.9 Tests** (new `tests/test_job_report_pipeline.py`, `tests/test_resume_bundle.py`,
`tests/test_reporting_workbook.py`); follow existing test style (unit-level, fakes over real DB where
the current tests do so):
- candidate selection: only `new` + score ≥ min + cap + order.
- no candidates / attach disabled / LaTeX missing → immediate delivery with reason.
- hook vs sweeper race → exactly one `_smtp_send` call (mock it).
- zip: filenames sanitized (`/`, `..`, unicode, very long titles), collisions, size cap drops lowest
  scores, sha mismatch skipped, INDEX.csv content.
- workbook: score sort, new columns, hyperlinks.
- worker: `skip_research` skips the research stage; reuse path doesn't recompile.

**Phase 1 acceptance:** a scheduled run with ≥1 new strong/possible match produces exactly one email
containing the xlsx and a ZIP with one folder per resume-ready job, within `WAIT_MINUTES`; the
discovery task itself returns without waiting for LaTeX.

### Phase 2 — ATS hardening of the generated resume

Everything here edits `app/services/latex_resume_service.py` (+ a new `ats_check.py`) and must keep the
no-fabrication rule.

**2.1 Parser-safe text** (cheap, high value):
- Replace `—`/`–` separators the generator *adds* (not user text) with ` | ` / ` - `. Some parsers
  mis-split entries on em/en dashes.
- Dates: render `MM/YYYY – MM/YYYY` → use `MM/YYYY - MM/YYYY` or `Mon YYYY - Present` consistently;
  Workday/Taleo parse both, numeric is safest. Make it a setting `RESUME_DATE_FORMAT=mm/yyyy|mon_yyyy`.
- Experience entry line order: `Job Title` line, then `Company | Location | Dates` — title first is what
  Workday's parser keys on. Current code produces `Title — Company` + `Location | Period`; adjust.
- Standard section headings only: `Summary`, `Experience`, `Projects`, `Skills`, `Education`,
  `Certifications`, `Languages`. (Already close; rename `Professional Summary` → `Summary` optional.)
- Contact line: keep on body text (no header/footer) — already true; put email and phone as plain text,
  URLs without `https://` prefix to save width (keep the link target).
- PDF metadata via `\hypersetup{pdftitle={<Name> - Resume}, pdfauthor={<Name>}, pdfsubject={<Role>}}`.
- Paper: `RESUME_PAPER_SIZE=auto|a4|letter`; `auto` → Letter when the job location is US/Canada,
  else A4. Update the A4-only validation to accept the chosen size.

**2.2 Keyword coverage (the "tailored for this job" signal):**
- New `app/services/ats_check.py`:
  - `extract_job_keywords(job)` → ordered list from `required_skills` (weight 3), title tokens/phrases
    (weight 2), and skill-like terms in the description matched against a known-skill vocabulary built
    from `matching.SKILL_ALIASES` + the profile's own skills/technologies (weight 1). Deterministic; no LLM.
  - `coverage(resume_text, keywords)` → `{covered:[], missing_backed:[], missing_unbacked:[], pct}`
    where *backed* = the profile has evidence for it (skill list or entry technologies/achievements).
- Generator uses it:
  - **Promote** backed keywords: any entry/skill whose text contains a backed JD keyword is ranked
    above others (replace the bag-of-tokens `_relevance` with weighted keyword hits; keep token overlap
    as tiebreaker).
  - **Exact-term surfacing**: when the profile skill is an alias of the JD term (via
    `SKILL_ALIASES`, e.g. profile `AWS`, JD `Amazon Web Services`), render `AWS (Amazon Web Services)`.
    This is the same skill — allowed. Never add an unbacked term.
  - If `missing_backed` is non-empty after layout (dropped for space), retry selection preferring
    those entries before going to smaller fonts.
  - Store result in `TailoredResume.keyword_coverage`; `missing_unbacked` = honest "gaps" list shown
    in the xlsx/INDEX.csv/UI so the user can update the profile if they truly have the skill.
- Summary choice: let the profile hold optional `summary_variants: [{label, text}]` (schema change in
  `app/schemas/career_profile.py`, default `[]`); pick the variant with the best keyword score. Text
  stays verbatim. Headline likewise (`headline_variants`).

**2.3 Independent parse check** (in `ats_check.py`, run after compile on the pdftotext/pypdf text):
- Assert, in extracted reading order: name in first 3 lines; email and phone regex found; every
  rendered section heading present and in order; each experience entry's title, company and a date
  range are recoverable on adjacent lines; no `(cid:` glyph garbage; no ligature glyphs (`ﬁ`,`ﬂ`);
  bullet characters extract as `•` or `-`. Put the result in `ats_validation["parse_check"]` and fail
  the item if name/email/headings fail.

**2.4 DOCX twin** (`requirements.txt`: `python-docx>=1.1,<2`):
- Some Workday/Taleo/iCIMS tenants parse DOCX more reliably than PDF. Render the **same `sections`**
  to DOCX: Calibri/Arial 10–11 pt, real Word headings (`Heading 1`) for section titles, real
  bulleted list style, no tables/text boxes/headers/footers/images. Save next to the PDF, record
  `docx_relative_path`, include it in the ZIP. Validate by re-reading with python-docx (name/email
  present). Page count can't be checked without LibreOffice — note it as "approx. one page".

**2.5 Compile speed:**
- Today: up to 4 sequential full compiles per job. Estimate line count before compiling and start at
  the most likely layout; remember the layout that fit for the previous job in the same batch as the
  first attempt. Target ≤ 1.5 compiles/job on average. Measure and log per-job duration.

**2.6 Tests:** extend `tests/test_resume_manager.py`: separator/date formatting, alias surfacing,
unbacked JD term never appears in output, coverage numbers, parse-check on a fixture text, DOCX has
headings/bullets and no tables, Letter vs A4 selection.

**Phase 2 acceptance:** for a fixture profile + JD, generated PDF and DOCX contain every backed JD
keyword that fits, zero unbacked ones, pass the parse check, and the xlsx/INDEX show coverage %.

### Phase 3 — optional local-LLM assist (default OFF; only if the user asks)
Bullet rephrasing toward JD wording via local Ollama, with a strict guard: output accepted only if
every number, proper noun and technology in the rewritten bullet appears in the source bullet, and the
user approves variants once into the profile (`achievement_variants`). Never in the auto path
without approval. Skip this phase unless requested.

### Phase 4 — UI (later; after phases 1–2 pass)
`web/index.html`, `web/app.js`, `web/styles.css`; new endpoints in `app/api/routes/resume_manager.py`
/ `job_assistant_discovery.py`, all behind `verify_same_origin` + PWA session like the existing ones.
- Job Openings cards: badge "Tailored resume ready", download PDF / DOCX, keyword coverage % with
  covered / missing-in-profile chips, link to the batch item.
- Discovery run history: report delivery status (`awaiting_resumes`, `sent`, `unknown` …), resume
  count, **Download ZIP** (`GET /pwa/jobs/discovery/runs/{run_id}/resumes.zip`, streamed, built by the
  same `resume_bundle` function).
- Resume Manager panel: show `trigger` (manual / discovery) per batch; list queued batches.
- Settings card: attach resumes on/off, min score, max per run, paper size, date format (persist in
  DB or keep env-only — decide with the user; env-only is fine for v1).
- Run `node --check web/app.js` after changes.

## 6. Order of work / commit plan
1. Phase 0 fix + baseline.  2. Migration + models + config.  3. `enqueue_resume_batch` refactor (manual
endpoint behaviour unchanged; existing tests green).  4. Report pipeline + worker hook + sweeper.
5. ZIP builder + report changes.  6. Phase 1 tests.  7. Phase 2 items 2.1 → 2.5, tests each.
8. Update `README_RESUME_MANAGER.md` with the new env vars and flow.  9. Phase 4 UI.
One logical commit per step on the feature branch. Migrations and service restarts on the Dell need the user's OK first (see section 0).

## 7. Validation commands
Run on the Dell in `/home/raj/Desktop/local-ai-server` (migration only after the user agrees):
```bash
.venv/bin/alembic upgrade head && .venv/bin/alembic heads   # exactly one head
.venv/bin/python -m compileall -q app tests
.venv/bin/python -m pytest -q
node --check web/app.js
sudo systemctl restart local-ai-server && journalctl -u local-ai-server -n 50 --no-pager   # with user OK
```
Manual: set `JOB_REPORT_EMAIL_ENABLED=true`, trigger `POST /pwa/jobs/discovery/run` with a small
`max_candidates`, confirm one email with xlsx + zip, open each PDF/DOCX, and paste the PDF text
(`pdftotext resume.pdf -`) to eyeball reading order.

## 8. Open questions for the user (defaults chosen; proceed with defaults unless told otherwise)
- Which jobs get resumes: default strong + possible (score ≥ 50), max 15 per run.
- Include DOCX alongside PDF: default yes.
- Company research in auto batches: default off (speed).
- Paper size: default `auto` (Letter for US/CA, else A4).
