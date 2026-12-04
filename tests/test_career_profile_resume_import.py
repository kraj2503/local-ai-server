import pytest

from app.services.resume_import_service import ResumeImportError, extract_resume_text


def test_imports_utf8_text_resume():
    text = extract_resume_text("master-resume.txt", b"\xef\xbb\xbf  Kshitiz Raj\nPython Engineer  ")
    assert text == "Kshitiz Raj\nPython Engineer"


def test_imports_markdown_resume():
    text = extract_resume_text("master-resume.md", b"# Experience\n\nBuilt APIs")
    assert text == "# Experience\n\nBuilt APIs"


def test_rejects_unsupported_resume_format():
    with pytest.raises(ResumeImportError, match="PDF, TXT and Markdown"):
        extract_resume_text("master-resume.docx", b"not-a-docx")


def test_rejects_invalid_pdf():
    with pytest.raises(ResumeImportError, match="valid PDF"):
        extract_resume_text("master-resume.pdf", b"not-a-pdf")


def test_rejects_empty_resume():
    with pytest.raises(ResumeImportError, match="empty"):
        extract_resume_text("master-resume.txt", b"")


def test_rejects_non_utf8_text_resume():
    with pytest.raises(ResumeImportError, match="UTF-8"):
        extract_resume_text("master-resume.txt", b"\xff\xfe")
