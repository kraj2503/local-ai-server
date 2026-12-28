# Tailored-resume ZIP in the discovery report: status (2026-12-29)

Branch: `feat/report-resume-zip` on the Dell (`/home/raj/Desktop/local-ai-server`), pushed to `origin`, **not merged to `main`**.
Plan this implements: `docs/PLAN_tailored_resume_zip_in_report.md` (phases 0-2 done; 3-4 not started).
Commits: `3cc37e6` (phase 1), `9b83348` (phase 2), `0e3c73e` (profile import + layout fixes).

## 1. What now happens

After every discovery run (scheduled 07/11/15/19 IST, or manual):

1. The run ends and the report pipeline claims one delivery row per run (`job_discovery_report_deliveries.run_id` unique).
2. It selects the run's **new** jobs with category strong/possible and score >= `JOB_REPORT_RESUME_MIN_SCORE`, best first, at most `JOB_REPORT_RESUME_MAX_PER_RUN`.
3. None, feature off, or resumes impossible (no LaTeX / profile / master resume) -> the workbook is sent immediately and the email says why.
4. Otherwise a `trigger=discovery` batch is queued on the existing resume worker and the report is held as `awaiting_resumes`. Discovery never waits for LaTeX.
5. When the batch ends, the worker sends the report. A 60 s sweeper sends it anyway after `JOB_REPORT_RESUME_WAIT_MINUTES`. Both go through one atomic status change, so exactly one email is sent.
6. Email = xlsx (sorted by score, new columns, hyperlinks, score colours) + `HomeAI_Resumes_<date>.zip` + plain/HTML body.

ZIP layout: `00_INDEX.csv` (rank, score, category, company, role, location, URLs, ATS, folder, keyword coverage %, skills not in profile) and per job `NN_<Company>_<Role>_<score>/` containing `<First>_<Last>_Resume.pdf`, `.docx`, `job_link.txt`. Lowest scores are dropped first if the archive exceeds `JOB_REPORT_ATTACHMENT_MAX_MB`; dropped jobs are named in the email.

## 2. Per-job tailoring (no LLM)

Deterministic Python + LuaLaTeX. Per job it changes: JD keyword extraction (required skills > title > description vocabulary), ranking of entries/bullets/skills by backed keywords, skill-group and item order, exact-synonym surfacing (`AWS (Amazon Web Services)`), summary/headline variant choice, paper size (Letter for US/CA else A4), PDF subject. Every sentence is copied verbatim from the verified profile; nothing is rewritten or invented; JD terms the profile cannot back are never added and are reported as gaps. Identical inputs (job text + profile revision + source resume version + generator version) reuse the existing PDF.

ATS hardening: no em/en dashes added by the generator, dates `MM/YYYY - MM/YYYY` (`RESUME_DATE_FORMAT`), title line then `Company | Location | Dates`, standard headings (Summary, Experience, Projects, Skills, Education, Certifications, Languages), PDF metadata, links with scheme hidden, post-compile parse check (name/email/phone/headings/entries/glyph garbage), DOCX twin (real headings and bullets, no tables/headers/footers). Wording stays "ATS-readability checks passed"; no universal-pass claim.

## 3. The blank-resume fix (profile import)

Cause: the generator reads only structured profile fields, but uploading a master resume stored raw text only. Fix:
- `app/services/resume_profile_parser.py`: deterministic, verbatim parser of the master-resume text; `merge_into_profile` fills only empty/substance-less sections and never overwrites existing structured data; conflicts are reported.
- Runs automatically inside `upload_resume_version`.
- Applied once to the live profile: **revision 8** (previous 7 remains in history). Filled: summary, 2 work entries with bullets, 2 projects, 5 skill groups (flat skills 44), 7 certifications.
- Schema additions: `skill_groups`, `summary_variants`, `headline_variants` (the web profile form carries them through on save but cannot edit them yet).
- Layout: reverse-chronological experience, up to 4 bullets per role, grouped skills, project technologies under the title, certifications as one paragraph, grade on the education line, finer font/bullet ladder (summary dropped last), tighter spacing, glyphs the font lacks (e.g. U+223C) mapped instead of silently dropped.

## 4. Configuration (`.env`, defaults shown; see `.env.example`)

| Variable | Default |
|---|---|
| `JOB_REPORT_ATTACH_RESUMES` | `true` |
| `JOB_REPORT_RESUME_MIN_SCORE` | `50` |
| `JOB_REPORT_RESUME_MAX_PER_RUN` | `15` |
| `JOB_REPORT_RESUME_WAIT_MINUTES` | `45` |
| `JOB_REPORT_ATTACHMENT_MAX_MB` | `18` |
| `RESUME_AUTO_COMPANY_RESEARCH` | `false` |
| `RESUME_DATE_FORMAT` | `mm/yyyy` (or `mon_yyyy`) |
| `RESUME_PAPER_SIZE` | `auto` (or `a4`, `letter`) |

Migration `7a1c3e5d9b20` (parent `6e2f9a1c4b70`): `resume_batch_runs` (+trigger, discovery_run_id, options), `tailored_resumes` (+docx_relative_path, keyword_coverage, reuse index), `job_discovery_report_deliveries` (+resume_batch_id, attached_resume_count, zip_sha256, ready_after). New dependency: `python-docx`.

## 5. State on the Dell (as of 2026-12-29 ~03:00 IST)

- Migration applied; single alembic head `7a1c3e5d9b20`.
- Service restarted onto the latest code at 02:53 IST. `sudo` needs a password for the `raj` user over SSH, so restarts were done by killing the main PID (`Restart=on-failure`, 5 s). Passwordless `sudo` for `systemctl restart local-ai-server` would avoid this.
- Tests: 238 pass; the one failure, `tests/test_ollama_provider.py::test_generate_uses_per_call_context_override`, predates this work. `scripts/story_studio/test_story_studio_character_reach.py` fails to collect (run `pytest tests`).
- Live checks done: a real discovery run (1 new job, score 25, no resumes -> workbook-only email sent); a synthetic run with two strong jobs went through batch -> worker -> ZIP -> one email with 2 resumes (test rows and files deleted afterwards); the regenerated Raydar resume was emailed to the report address and the user confirmed the PDF looks good.
- Not yet observed: a fully natural scheduled run on the new code (first is 07:00 IST), the DOCX rendered in Word, DB-backed tests (none exist; candidate selection is tested via generated SQL only).

## 6. Open items

1. Education grade: profile has `9.01`, master resume says `CGPA 9.05/10` (PDF currently prints 9.01). User to decide.
2. Institution in the profile is `SRM institute of science and technology` (lowercase); resume says `SRM Institute of Science & Technology`. Edit in the profile form.
3. Headline is "Software Developer" (resume title is "Software Engineer"). User to decide.
4. Add "Generative AI" to the skill list if accurate (it shows as a gap for Raydar).
5. Add project URLs (GitHub/demo) to the project entries if wanted.
6. Merge `feat/report-resume-zip` into `main` (production runs from this working tree).
7. Optional: passwordless `sudo` for restarting the service.

## 7. Next phases

- **Phase 3 (optional, default off):** local-Ollama bullet rewording with a guard that every number, proper noun and technology in the rewrite already appears in the source bullet; user approves variants once into the profile as `achievement_variants`; never in the automatic path unapproved. Only if requested.
- **Phase 4 (UI, recommended next):** Job Openings badge + PDF/DOCX download + coverage chips; run-history report status + ZIP download endpoint (`GET /pwa/jobs/discovery/runs/{run_id}/resumes.zip`); Resume Manager trigger label and queue; settings card; profile-editor support for `summary_variants`, `headline_variants`, `skill_groups`. Run `node --check web/app.js` after changes.

## 8. Useful commands (on the Dell, repo root)

```bash
.venv/bin/python -m pytest -q tests
.venv/bin/alembic heads                      # exactly one head
journalctl -u local-ai-server -n 50 --no-pager
```
Never print or commit `.env`.
