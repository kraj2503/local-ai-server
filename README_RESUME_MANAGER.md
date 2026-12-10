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
