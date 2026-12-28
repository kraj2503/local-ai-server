# Home AI Resume Manager patch

This patch adds immutable private resume versions, a durable per-job re-evaluation/tailoring queue, company/role research, single-page LaTeX PDF generation, and explicit Gmail SMTP sending.

## Important behaviour and data provenance

- Upload a master source in PDF, TXT or Markdown. Original uploads and generated `.tex`/PDF files are stored under `RESUME_STORAGE_DIR`, outside the PWA static directory, with restrictive directory/file permissions. The database stores metadata, extracted text, SHA-256, and relative paths.
- Version activation creates a new career-profile revision. Historical resume files are not overwritten.
- Every batch pins both an immutable source-file version and a `CareerProfileRevision`. It snapshots all `job_listings.is_active = true` when the user clicks **Re-evaluate + tailor all active jobs**.
- Jobs are processed sequentially. The UI polls durable per-job states for matching, company research, LaTeX generation and ready/failed outcomes. A batch can be cancelled. Interrupted work is re-queued after its worker lease expires.
- Resume copy is assembled deterministically from structured career-profile fields. The generator does not ask an LLM to write achievements, invent metrics, or copy another candidate's resume. If a verified field is missing, add it to the profile. If the facts cannot fit legibly, the job item fails rather than using a font smaller than 9 pt.
- Generated resumes are A4 portrait, one-column, text-selectable PDFs with conventional section headings and no tables, images, icons, or layout columns. LuaLaTeX and PDF checks validate exactly one page, extracted text, candidate name, and (when present) contact email. Poppler `pdftotext` is used as an independent parser check when installed, with `pypdf` as fallback. Generated PDFs are also capped at 2.4 MB. ATS products differ; no universal pass is promised.
- Company research is a pair of SearXNG searches per company/role, cached for the configured number of days. Results are shown with source links. Public resume/CV mentions are explicitly marked **unverified**: a search result does not establish that someone was hired or successful. Home AI does not copy candidate names, contact details, resume content, or claimed achievements into your resume.
- The email draft is created for your review. No email is sent during batch processing. A user must edit/confirm recipient, subject and body and click Send, then confirm the send dialog. Only Gmail SMTP settings already used by Home AI are consumed. No application is auto-marked as submitted.
- SMTP outcomes that are uncertain are marked `unknown`, and repeat sends are blocked to avoid accidental duplicates. Check Gmail Sent before taking further action.

## Install prerequisites

On Ubuntu/Debian, install a LuaLaTeX engine and common packages:

```bash
sudo apt-get update
sudo apt-get install -y texlive-luatex texlive-latex-recommended texlive-latex-extra poppler-utils
```

Check the engine and text extractor are available:

```bash
lualatex --version
pdftotext -v
```

`pdftotext` is used as an independent text-layer check when installed. If it is not available, Home AI falls back to `pypdf`.

Then in the Home AI virtual environment:

```bash
pip install -r requirements.txt
```

Configure the existing Gmail SMTP credentials in `.env` (never commit them):

```dotenv
GMAIL_SMTP_HOST=smtp.gmail.com
GMAIL_SMTP_PORT=587
GMAIL_SMTP_USERNAME=your-address@gmail.com
GMAIL_SMTP_APP_PASSWORD=your-google-app-password
GMAIL_SMTP_FROM_NAME=Home AI Job Assistant
```

Resume Manager settings are optional and default to:

```dotenv
RESUME_STORAGE_DIR=data/private/resumes
RESUME_LATEX_ENGINE=lualatex
RESUME_LATEX_TIMEOUT_SECONDS=75
RESUME_COMPANY_RESEARCH_CACHE_DAYS=10
RESUME_COMPANY_RESEARCH_RESULTS_PER_QUERY=5
```

Run the database migration and restart Home AI:

```bash
alembic upgrade head
```

## First run

1. Open Career Profile and upload the source resume (the original binary is retained privately as an immutable version).
2. Review and complete the structured career profile. The generator uses the structured fields, not free-form assumptions from the source resume text.
3. Open Job Openings and click **Re-evaluate + tailor all active jobs**.
4. Watch each job's progress. Review research sources and each one-page PDF/LaTeX file.
5. Review/edit the recipient, subject and body. Send only from the per-job Send button after the confirmation prompt.

The batch processes the active listings present when it was created; listings discovered later are not silently added to that run.

## Automatic tailored resumes in the discovery report

After each discovery run (scheduled or manual) Home AI tailors one resume per **new** strong/possible match and emails a single report: the Excel workbook (best match first) plus `HomeAI_Resumes_<date>.zip`.

Flow: the discovery run ends → a delivery row is claimed (one report per run) and held as `awaiting_resumes` → a `trigger=discovery` batch is queued on the existing resume worker → when the batch finishes the report is sent. A sweeper (every 60 s) sends it anyway, with whatever is ready, after `JOB_REPORT_RESUME_WAIT_MINUTES`. If resumes cannot be produced (no LaTeX, profile or master resume missing, nothing suitable) the workbook is sent immediately and the email says why. Discovery itself never waits for LaTeX.

ZIP layout: `00_INDEX.csv` (rank, score, company, role, URLs, ATS, folder, keyword coverage %, skills not in profile) and one `NN_<Company>_<Role>_<score>/` folder per job with `<First>_<Last>_Resume.pdf`, `.docx` and `job_link.txt`. Lowest scores are dropped first if the archive would exceed `JOB_REPORT_ATTACHMENT_MAX_MB`; dropped jobs are listed in the email.

| Variable | Default | Meaning |
|---|---|---|
| `JOB_REPORT_ATTACH_RESUMES` | `true` | `false` restores workbook-only emails |
| `JOB_REPORT_RESUME_MIN_SCORE` | `50` | minimum match score (strong/possible only) |
| `JOB_REPORT_RESUME_MAX_PER_RUN` | `15` | cap on resumes per run |
| `JOB_REPORT_RESUME_WAIT_MINUTES` | `45` | send without waiting longer |
| `JOB_REPORT_ATTACHMENT_MAX_MB` | `18` | ZIP size budget (Gmail limit is 25 MB after base64) |
| `RESUME_AUTO_COMPANY_RESEARCH` | `false` | SearXNG research in automatic batches |
| `RESUME_DATE_FORMAT` | `mm/yyyy` | or `mon_yyyy` |
| `RESUME_PAPER_SIZE` | `auto` | `a4`, `letter`, or `auto` (Letter for US/Canada locations) |

Resume content comes only from the verified profile. Per job Home AI ranks entries by weighted JD keywords, shows exact synonyms as `AWS (Amazon Web Services)`, and never adds a JD term the profile cannot back; unbacked JD terms are reported as gaps. Optional `summary_variants` / `headline_variants` in the profile (approved verbatim text) are chosen per job by keyword score. Every PDF passes automated ATS-readability checks (one page, single column, text layer, parse check of name/email/headings/entries) and has a DOCX twin; this is not a guarantee for any employer's system. Identical jobs are not recompiled (reuse is keyed on job text, profile revision, source resume version and generator version).

Run `alembic upgrade head` and `pip install -r requirements.txt` (adds `python-docx`) before restarting.
