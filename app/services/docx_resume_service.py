"""DOCX twin of the PDF resume, rendered from the very same section data.

Plain structure only (real Word headings and list bullets); no tables, text boxes,
headers/footers or images, which several ATS parsers handle poorly.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from docx import Document
from docx.shared import Inches, Pt

PAPER_INCHES = {"a4": (8.27, 11.69), "letter": (8.5, 11.0)}
_PARAGRAPH_SECTIONS = {"Skills", "Languages", "Summary", "Certifications"}


class EntryTitle(str):
    """First line of an experience/education/project entry (bold, not a bullet)."""


class EntryMeta(str):
    """Second line of an entry: ``Company | Location | Dates`` (plain, not a bullet)."""


def render_docx(
    sections: list[tuple[str, list[str]]],
    path: Path,
    *,
    paper: str = "a4",
    title: str = "",
    author: str = "",
    subject: str = "",
) -> None:
    document = Document()
    width, height = PAPER_INCHES.get(paper, PAPER_INCHES["a4"])
    section = document.sections[0]
    section.page_width, section.page_height = Inches(width), Inches(height)
    section.left_margin = section.right_margin = Inches(0.7)
    section.top_margin = section.bottom_margin = Inches(0.6)

    normal = document.styles["Normal"]
    normal.font.name = "Calibri"
    normal.font.size = Pt(10.5)
    normal.paragraph_format.space_after = Pt(2)
    normal.paragraph_format.space_before = Pt(0)
    heading = document.styles["Heading 1"]
    heading.font.name = "Calibri"
    heading.font.size = Pt(12)
    heading.font.bold = True
    heading.paragraph_format.space_before = Pt(8)
    heading.paragraph_format.space_after = Pt(3)

    for name, lines in sections:
        if name == "_header":
            if not lines:
                continue
            run = document.add_paragraph().add_run(lines[0])
            run.bold = True
            run.font.size = Pt(16)
            for extra in lines[1:3]:
                if extra:
                    document.add_paragraph(extra)
            continue
        document.add_heading(name, level=1)
        if name in _PARAGRAPH_SECTIONS:
            document.add_paragraph("\n".join(lines))
            continue
        for line in lines:
            if isinstance(line, EntryTitle):
                paragraph = document.add_paragraph()
                paragraph.paragraph_format.space_before = Pt(4)
                paragraph.paragraph_format.keep_with_next = True
                paragraph.add_run(str(line)).bold = True
            elif isinstance(line, EntryMeta):
                document.add_paragraph(str(line)).paragraph_format.keep_with_next = True
            else:
                document.add_paragraph(str(line), style="List Bullet")

    properties = document.core_properties
    properties.title, properties.author, properties.subject = title, author, subject
    document.save(str(path))


def validate_docx(path: Path, *, name: str, email: str, headings: list[str]) -> dict[str, Any]:
    """Re-read the file with python-docx. Page count cannot be verified without Word/LibreOffice."""
    document = Document(str(path))
    paragraphs = [p for p in document.paragraphs if p.text.strip()]
    text = "\n".join(p.text for p in paragraphs)
    found_headings = [p.text for p in paragraphs if p.style.name == "Heading 1"]
    bullets = sum(1 for p in paragraphs if p.style.name == "List Bullet")
    failures = []
    if not paragraphs or name.casefold() not in paragraphs[0].text.casefold():
        failures.append("name is not the first paragraph")
    if email and email.casefold() not in text.casefold():
        failures.append("email not present")
    if found_headings != headings:
        failures.append("section headings differ from the PDF")
    if document.tables:
        failures.append("document contains a table")
    section = document.sections[0]
    if any(p.text.strip() for p in section.header.paragraphs) or any(p.text.strip() for p in section.footer.paragraphs):
        failures.append("document has header/footer text")
    return {
        "passed": not failures, "failures": failures, "headings": found_headings,
        "bullet_paragraphs": bullets, "tables": len(document.tables),
        "page_count": "approximately one page (not verified without a Word renderer)",
    }
