from __future__ import annotations

from io import BytesIO
from pathlib import Path

from pypdf import PdfReader


MAX_RESUME_PAGES = 75
MAX_RESUME_TEXT_CHARS = 100_000
SUPPORTED_RESUME_EXTENSIONS = {".pdf", ".txt", ".md"}


class ResumeImportError(ValueError):
    """Raised when a master resume cannot be safely converted to text."""


def extract_resume_text(filename: str, content: bytes) -> str:
    """Extract selectable text from a PDF or UTF-8 text/Markdown file.

    The original upload is intentionally not persisted by this function.
    Only the extracted, user-reviewable text is stored in the career profile.
    """
    extension = Path(filename).suffix.lower()
    if extension not in SUPPORTED_RESUME_EXTENSIONS:
        raise ResumeImportError("Supported resume formats are PDF, TXT and Markdown.")
    if not content:
        raise ResumeImportError("The selected resume file is empty.")

    if extension in {".txt", ".md"}:
        try:
            extracted = content.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise ResumeImportError("Text resumes must use UTF-8 encoding.") from exc
    else:
        if not content.startswith(b"%PDF-"):
            raise ResumeImportError("The selected file does not appear to be a valid PDF.")
        try:
            reader = PdfReader(BytesIO(content), strict=False)
            if reader.is_encrypted:
                raise ResumeImportError("Password-protected PDFs are not supported. Export an unlocked PDF.")
            if len(reader.pages) > MAX_RESUME_PAGES:
                raise ResumeImportError(f"PDF resumes are limited to {MAX_RESUME_PAGES} pages.")
            extracted = "\n\n".join(page.extract_text() or "" for page in reader.pages)
        except ResumeImportError:
            raise
        except Exception as exc:
            raise ResumeImportError("Could not read this PDF. Try exporting it again as a standard PDF.") from exc

    extracted = extracted.replace("\x00", "").strip()
    if not extracted:
        raise ResumeImportError(
            "No selectable text was found. Scanned/image-only PDFs need OCR and are not supported in this import step."
        )
    if len(extracted) > MAX_RESUME_TEXT_CHARS:
        raise ResumeImportError(
            f"Extracted resume text exceeds {MAX_RESUME_TEXT_CHARS:,} characters. Shorten the source resume and retry."
        )
    return extracted
