# Handoff: Home AI next steps (updated 2026-12-29, end of day)

Read `docs/PROJECT.md` first: it has the architecture, operations, pipeline and settings. This file is only the rules and the task list.

## 0. Ground rules

- Production is the Dell: `ssh user@home-server`, repo `/home/raj/Desktop/local-ai-server`, service `local-ai-server`.
  Edit on the Mac, commit, push, then `git pull --ff-only origin main` on the Dell.
- **Ask the user before** restarting the service, running alembic migrations, or anything that sends email. Give them:
  `sudo systemctl restart local-ai-server && journalctl -u local-ai-server -n 20 --no-pager`
- Never print or commit `.env`. Never add a cloud LLM. Never send to employers or recruiters; the per-job application email was removed on purpose.
- No fabrication in resumes; say "ATS-readability checks passed".
- Do not hammer SearXNG with test queries: DuckDuckGo and Google CSE rate-limit it, and the live service shares it.
- Checks after every change: `node --check web/app.js`; `.venv/bin/python -m compileall -q app`; the pytest list in `docs/PROJECT.md` section 8.
- Bump `CACHE_NAME` in `web/sw.js` when `web/*` changes. Do not commit `app/__pycache__/main.cpython-313.pyc`.
- The Mac has an uncommitted user edit in `tests/test_job_assistant_llm_circuit_breaker.py` (line 18 has the typo `is_opefn`). Leave it alone.
- Commit trailer: `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`. One branch per task; ask before merging to `main`.

## 1. Current state

`main` has everything: junk-listing filter, ATS board sweep with Indian companies and funded-company probing, India-first
queries, role matching, resume file naming. The user restarted the service after the coverage change; the resume
file-naming change (`f4e4703`) is pulled on the Dell and **needs a restart** to take effect.

Verified: tests pass; a manual run found 74 new jobs (35 scoring 50 or more) from the board sweep and feeds.
Not verified: the Indian-site search queries (search engines were rate-limited), chat tool use in a real conversation,
the new UI in a browser, the DOCX in Word.

## 2. Tasks, in priority order

1. **Seniority penalty.** The user has 2.5+ years of experience (first role started 2024-07). Add a mild score penalty in `matching.py` for Senior/Sr/Lead
   titles (do not hide them), with a reason line, and a test.
2. **Fill missing company names** for ATS-sourced jobs (Greenhouse/Lever boards do not always return the company); derive from the board slug as done for Ashby in `ats.py`.
3. **Verify Indian-site queries** after search recovers: run each simple query once, check the URLs are individual vacancies and pass extraction. Use at most a handful of queries, with pauses.
4. **Tame "Re-evaluate + tailor all active jobs"**: tailor the top N by score (default 15, score at least 50) via `enqueue_resume_batch(job_ids=...)` like `chat_tools.tailor_resumes`; update `runResumeManagerButton` and the help copy.
5. **Mark outdated resumes**: add `profile_revision` and `is_outdated` to `JobTailoredResumeSummary`; UI "Outdated" chip and Regenerate button; "(outdated)" in `list_job_matches`.
6. **Profile editor** for `summary_variants`, `headline_variants`, `skill_groups` (`web/index.html`, `web/app.js` around `renderProfileEntry`).
7. **Profile facts, user decides**: grade 9.01 or 9.05; "SRM Institute of Science & Technology" capitalisation; headline Software Developer or Software Engineer; add "Generative AI" skill.
8. **Drop legacy email columns** (`resume_application_emails`, `suggested_recipient`, `email_subject`, `email_body`): alembic migration, single head check, user runs `alembic upgrade head`.
9. **DB-backed tests** for `resumes.zip`, `report` on `/discovery/runs`, `tailored_resume` on `/openings`, `format=docx` 404. Ask before adding a test database if no pattern exists.
10. **Restyle** Chat, Smart Home, Inbox, Story Studio; dedupe `:root` blocks in `styles.css`; use the `ui-ux-pro-max` skill; check 375px and 1440px, light and dark.
11. **Phase 3** (only if asked): Ollama bullet rewording with the numbers/nouns/technologies guard and per-variant user approval.

## 3. Optional for the user

Passwordless restart:
```bash
echo 'raj ALL=(root) NOPASSWD: /usr/bin/systemctl restart local-ai-server' | sudo tee /etc/sudoers.d/local-ai-server
sudo chmod 440 /etc/sudoers.d/local-ai-server && sudo visudo -c
```
