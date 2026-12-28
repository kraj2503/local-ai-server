import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
from docx import Document

import app.services.latex_resume_service as latex_service
from app.services.ats_check import (
    KeywordScorer, coverage, extract_job_keywords, parse_check, profile_evidence,
)
from app.services.docx_resume_service import EntryMeta, EntryTitle, render_docx, validate_docx
from app.services.latex_resume_service import (
    build_resume_content, choose_paper, estimate_height_pt, render_latex,
)

PROFILE = {
    "personal": {"full_name": "Jordan Example", "email": "jordan@example.com", "phone": "+91 98765 43210",
                 "linkedin_url": "https://www.linkedin.com/in/jordan"},
    "professional_headline": "Backend Software Engineer",
    "professional_summary": "Engineer who builds and maintains internal services.",
    "summary_variants": [{"label": "cloud", "text": "Engineer who deploys Python services on AWS."}],
    "skills": ["Python", "FastAPI", "AWS", "Docker"],
    "work_experience": [
        {"company": "Example Ltd", "title": "Technology Developer", "location": "Bengaluru",
         "start_date": "2024-07-01", "is_current": True,
         "achievements": ["Built a workflow service using Python.", "Deployed services on AWS using Docker."],
         "technologies": ["Python", "AWS"]},
        {"company": "Old Co", "title": "Junior Developer", "start_date": "2022-01-01", "end_date": "2024-06-01",
         "achievements": ["Maintained reporting jobs."], "technologies": []},
    ],
    "education": [{"institution": "Example University", "degree": "BSc", "field_of_study": "Computer Science"}],
}
JOB = {"title": "Python Backend Engineer", "location": "Austin, TX",
       "description": "Python, FastAPI, Kubernetes and Amazon Web Services.",
       "required_skills": ["Python", "Amazon Web Services", "Kubernetes"]}


def rendered(content):
    return "\n".join(str(line) for _, lines in content.sections for line in lines)


def test_generator_adds_no_em_or_en_dashes_and_title_precedes_company_line():
    content = build_resume_content(PROFILE, JOB)
    text = rendered(content)
    assert "\u2014" not in text and "\u2013" not in text
    lines = dict(content.sections)["Experience"]
    assert isinstance(lines[0], EntryTitle) and lines[0] == "Technology Developer"
    assert isinstance(lines[1], EntryMeta) and lines[1] == "Example Ltd | Bengaluru | 07/2024 - Present"
    assert "Summary" in dict(content.sections) and "Professional Summary" not in dict(content.sections)


def test_exact_synonym_surfaced_but_unbacked_jd_terms_never_appear():
    content = build_resume_content(PROFILE, JOB)
    skills = dict(content.sections)["Skills"][0]
    assert "AWS (Amazon Web Services)" in skills
    assert "Kubernetes" not in rendered(content) and "kubernetes" not in rendered(content).casefold()


def test_summary_variant_with_best_keyword_score_is_chosen_verbatim():
    cloud_job = dict(JOB, required_skills=["AWS"], description="AWS")
    content = build_resume_content(PROFILE, cloud_job)
    assert dict(content.sections)["Summary"] == ["Engineer who deploys Python services on AWS."]
    plain_job = {"title": "Clerk", "description": "filing", "required_skills": []}
    assert dict(build_resume_content(PROFILE, plain_job).sections)["Summary"] == [PROFILE["professional_summary"]]


def test_keyword_extraction_weights_and_coverage_split_backed_and_unbacked():
    keywords = {k.canonical: k for k in extract_job_keywords(JOB)}
    assert keywords["python"].weight == 3 and keywords["kubernetes"].weight == 3
    assert "amazon web services" in keywords
    result = coverage("Python AWS FastAPI services", list(keywords.values()), PROFILE)
    assert "Amazon Web Services" in result.covered           # AWS is the same skill
    assert result.missing_unbacked == ["Kubernetes"]
    assert 0 < result.pct < 100
    evidence = profile_evidence(PROFILE)
    assert "kubernetes" not in evidence


def test_backed_keywords_rank_entries_first():
    scorer = KeywordScorer(PROFILE, JOB)
    assert scorer.score("Deployed services on AWS using Docker.") > scorer.score("Maintained reporting jobs.")


def test_paper_auto_selects_letter_for_us_canada_else_a4():
    assert choose_paper({"location": "Austin, TX"}, "auto") == "letter"
    assert choose_paper({"location": "Toronto, ON, Canada"}, "auto") == "letter"
    assert choose_paper({"location": "Remote - United States"}, "auto") == "letter"
    assert choose_paper({"location": "Bengaluru, India"}, "auto") == "a4"
    assert choose_paper({"location": "London, UK"}, "auto") == "a4"
    assert choose_paper({"location": "Austin, TX"}, "a4") == "a4"
    assert "letterpaper" in render_latex([("_header", ["A", "", "a@b.co"]), ("Skills", ["x"])], paper="letter")


def test_latex_has_pdf_metadata_and_links_keep_full_target():
    content = build_resume_content(PROFILE, JOB)
    tex = render_latex(content.sections, metadata={"pdftitle": "Jordan Example - Resume", "pdfauthor": "Jordan Example"})
    assert r"\hypersetup{pdftitle={Jordan Example - Resume},pdfauthor={Jordan Example}}" in tex
    assert r"\href{https://www.linkedin.com/in/jordan}{linkedin.com/in/jordan}" in tex


PARSE_TEXT = """Jordan Example
Backend Engineer
jordan@example.com | +91 98765 43210

Summary
Text

Experience
Technology Developer
Example Ltd | 07/2024 - Present
\u2022 Built things

Skills
Python
"""


def test_parse_check_passes_clean_text_and_fails_missing_name_email_or_heading():
    ok = parse_check(PARSE_TEXT, name="Jordan Example", email="jordan@example.com", phone="+91 98765 43210",
                     headings=["Summary", "Experience", "Skills"],
                     entries=[("Technology Developer", "Example Ltd", "07/2024 - Present")], expects_bullets=True)
    assert ok["passed"] and not ok["warnings"]
    bad = parse_check(PARSE_TEXT.replace("Jordan Example", "X").replace("jordan@example.com", "n/a"),
                      name="Jordan Example", email="jordan@example.com", headings=["Summary", "Education"])
    assert not bad["passed"] and len(bad["failures"]) == 3
    swapped = parse_check(PARSE_TEXT, name="Jordan Example", headings=["Skills", "Experience"])
    assert any("out of order" in f for f in swapped["failures"])
    warn = parse_check(PARSE_TEXT + "\n(cid:12) \ufb01", name="Jordan Example", headings=["Summary"])
    assert warn["passed"] and len(warn["warnings"]) == 2


def test_docx_twin_has_real_headings_bullets_and_no_tables(tmp_path):
    content = build_resume_content(PROFILE, JOB)
    path = tmp_path / "resume.docx"
    render_docx(content.sections, path, paper="letter", title="Jordan Example - Resume", author="Jordan Example")
    headings = [t for t, _ in content.sections if t != "_header"]
    result = validate_docx(path, name="Jordan Example", email="jordan@example.com", headings=headings)
    assert result["passed"], result
    document = Document(str(path))
    assert not document.tables and result["bullet_paragraphs"] >= 3
    assert document.core_properties.author == "Jordan Example"
    assert round(document.sections[0].page_width.inches, 2) == 8.5
    missing = validate_docx(path, name="Someone Else", email="jordan@example.com", headings=headings)
    assert not missing["passed"]


def test_estimator_grows_with_content_and_shrinks_with_smaller_layouts():
    small = estimate_height_pt(build_resume_content(PROFILE, JOB).sections, "10pt", False)
    big_profile = dict(PROFILE, work_experience=PROFILE["work_experience"] * 6)
    big = estimate_height_pt(build_resume_content(big_profile, JOB).sections, "10pt", False)
    assert big > small
    assert estimate_height_pt(build_resume_content(big_profile, JOB).sections, "9pt", True) < big


@pytest.mark.skipif(not shutil.which("lualatex"), reason="LuaLaTeX is not installed")
def test_real_pdf_and_docx_pass_parse_checks_with_backed_keywords_only(tmp_path, monkeypatch):
    monkeypatch.setattr(latex_service, "get_settings", lambda: SimpleNamespace(
        resume_latex_engine="lualatex", resume_latex_timeout_seconds=75,
        resume_date_format="mm/yyyy", resume_paper_size="auto",
    ))
    artifact = latex_service.generate_one_page_resume(PROFILE, JOB, tmp_path / "out")
    validation = artifact.ats_validation
    assert validation["paper"] == "US Letter portrait" and validation["page_count"] == 1
    assert validation["parse_check"]["passed"] and validation["docx_validation"]["passed"]
    assert artifact.docx_path and Path(artifact.docx_path).is_file()
    assert artifact.keyword_coverage["missing_unbacked"] == ["Kubernetes"]
    assert "Amazon Web Services" in artifact.keyword_coverage["covered"]
    assert validation["compile_count"] <= 2
