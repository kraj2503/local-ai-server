# Home AI Job Discovery Corrections

This patch corrects the job-discovery defects observed in the 2026-12-05 manual run.

## What changes

- Company extraction now accepts explicit employer/company labels and clear title suffixes. It no longer treats phrases such as `employer-paid medical coverage` as an employer name.
- Greenhouse, Lever and Ashby response normalization recognizes additional public company metadata fields. Company names are validated before HR research.
- Location and other labelled fields use line-anchored extraction; disclaimer fragments are rejected as locations.
- Job-aggregator/search/category pages are rejected using both URL and page-title/content signals, including titles such as `2,733 Open Jobs Today`.
- Required skills are only recorded when the listing has an explicit requirements/qualifications signal. Incidental mentions in general copy are not treated as required skills.
- Match scores now include an evidence cap: no identified required skills caps the score at 49; only one or two identified required skills caps it at 74. The reason is surfaced in the job card. Three or more identified required skills use the existing weighted score.
- Every discovery run re-scores all active saved listings against the current profile revision, so legacy 100% title-only scores are corrected even if a listing is not re-fetched.
- Existing listings are repaired when company/location metadata is clearly contaminated. Corrected company names also refresh the identity key when no conflicting identity exists.
- Local Ollama extraction reports bounded failure categories (timeout, empty response, invalid JSON/schema, model unavailable, etc.). `llm_processed_count` continues to mean successful structured extractions; when attempts fail, the run warnings show attempted/succeeded/failed counts and failure types. There is no cloud fallback.
- HR research runs only for strong/possible matches with a plausible company name. Search results must mention that company and recruiting-related terms before they are saved or fetched. Individual LinkedIn profile pages remain excluded.
- `/pwa/config` now returns a normal optional-feature configuration response when Web Push is disabled. The frontend displays that push is not configured instead of treating it as a server failure.

The existing 100-unique-candidate page limit, profile-priority discovery, strong/possible HR research policy, four daily scheduled runs, PostgreSQL schema and local-only inference are preserved.

## Database migration

**No database migration is required.** This patch uses the existing tables and columns.

## Apply on the Mac development checkout

From the repository root:

```bash
git apply --check ~/Downloads/HomeAI_Job_Discovery_Corrections.patch
git apply ~/Downloads/HomeAI_Job_Discovery_Corrections.patch

.venv/bin/python -m compileall -q app tests
node --check web/app.js

.venv/bin/python -m pytest \
  tests/test_job_assistant_matching.py \
  tests/test_job_assistant_extraction.py \
  tests/test_job_assistant_ats.py \
  tests/test_job_assistant_normalization.py \
  tests/test_job_assistant_query_plan.py \\
  tests/test_job_assistant_llm_extraction.py -q

.venv/bin/python -m pytest -q
```

Do not run an Alembic upgrade for this patch. The full test suite should be run in the project's `.venv`, where the declared LangChain/Ollama/PostgreSQL dependencies are installed.

## Verify the next manual discovery run

1. Run discovery from the PWA after applying the patch.
2. In run history, inspect the warning details if Ollama extraction fails. The diagnostic includes attempted/succeeded/failed counts and bounded failure categories, without logging job-page contents or secrets.
3. Check that a listing with no identified required skills cannot score above 49%, and one with only one or two identified skills cannot score above 74%.
4. Confirm the company field contains an actual employer name or is blank. Benefits/disclaimer text must not appear as a company or location.
5. Confirm generic job-search/category pages are filtered and do not appear as openings.
6. HR research should only be attempted for strong/possible matches with a valid employer name. It must not issue queries using snippets or benefits text as company names.

Apply and validate on the Mac first. Do not deploy this patch to the Dell production service until the Mac test suite and a manual discovery run are reviewed.
