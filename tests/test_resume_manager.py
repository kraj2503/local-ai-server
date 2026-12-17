from app.services.latex_resume_service import build_resume_sections, latex_escape, render_latex
from app.services.resume_company_research import _classify


def test_latex_escape_preserves_user_text_without_tex_control_sequences():
    value = "C++ & Python_3 100% {verified}"
    escaped = latex_escape(value)
    assert r"\&" in escaped
    assert r"\_" in escaped
    assert r"\%" in escaped
    assert r"\{" in escaped and r"\}" in escaped
    assert "C++" in escaped and "Python" in escaped


def test_resume_sections_only_contain_exact_profile_evidence():
    profile = {
        "personal": {"full_name": "A Candidate", "email": "candidate@example.com"},
        "professional_headline": "Software Engineer",
        "professional_summary": "Built and maintained internal services.",
        "skills": ["Python", "FastAPI", "PostgreSQL"],
        "work_experience": [{
            "company": "Example Ltd", "title": "Technology Developer",
            "start_date": "2024-07-01", "is_current": True,
            "achievements": ["Built a workflow service using Python."],
            "technologies": ["Python", "PostgreSQL"],
        }],
        "projects": [{
            "name": "Task Platform", "description": "Built a task orchestration platform.",
            "technologies": ["FastAPI"], "outcomes": [],
        }],
        "education": [{"institution": "Example University", "degree": "BSc"}],
    }
    job = {"title": "Python Backend Engineer", "description": "Python, FastAPI, PostgreSQL"}
    sections, _ = build_resume_sections(profile, job)
    rendered_facts = " ".join(line for _, lines in sections for line in lines)
    assert "Built a workflow service using Python." in rendered_facts
    assert "Built and maintained internal services." in rendered_facts
    assert "Example Ltd" in rendered_facts
    assert "Example University" in rendered_facts
    assert "₹" not in rendered_facts


def test_latex_layout_is_single_column_a4_and_not_graphical():
    latex = render_latex([("_header", ["A Candidate", "Engineer", "candidate@example.com"]), ("Experience", ["Built a verified service."])])
    assert "a4paper" in latex
    assert r"\begin{multicols}" not in latex
    assert r"\begin{tabular}" not in latex
    assert r"\includegraphics" not in latex
    assert r"\section*{Experience}" in latex


def test_company_research_never_labels_cv_mention_as_verified_hire():
    result = {
        "title": "Example Company - Backend Engineer Resume",
        "snippet": "A public CV mentioning Example Company and Python backend work.",
        "url": "https://example.org/resume",
    }
    assert _classify(result, "Example Company") == "public_resume_reference_unverified"
    unrelated = {"title": "Backend Engineer roles", "snippet": "A role description", "url": "https://jobs.example.org"}
    assert _classify(unrelated, "Example Company") == "role_or_industry_context"


def test_profile_technologies_are_eligible_for_job_specific_skills_section():
    profile = {
        "personal": {"full_name": "A Candidate"},
        "work_experience": [{
            "company": "Example Ltd", "title": "Developer",
            "technologies": ["FastAPI", "AWS"], "achievements": ["Built a verified API."],
        }],
    }
    sections, _ = build_resume_sections(profile, {"title": "AWS API Engineer", "required_skills": ["FastAPI", "AWS"]})
    skills = next(lines for title, lines in sections if title == "Skills")
    assert "FastAPI" in skills[0]
    assert "AWS" in skills[0]


def test_iso_profile_dates_render_as_month_and_year():
    profile = {
        "personal": {"full_name": "A Candidate"},
        "work_experience": [{
            "company": "Example Ltd", "title": "Developer",
            "start_date": "2024-07-01", "end_date": "2025-02-01",
            "achievements": ["Built a verified API."],
        }],
    }
    sections, _ = build_resume_sections(profile, {"title": "Developer"})
    rendered = " ".join(line for _, lines in sections for line in lines)
    assert "Jul 2024 – Feb 2025" in rendered



def test_worker_retries_initial_recovery_failure_without_crashing():
    import asyncio
    from app.services.resume_manager_worker import ResumeManagerWorker

    class TransientRecoveryWorker(ResumeManagerWorker):
        def __init__(self):
            super().__init__(session_factory=None, poll_interval=0)
            self.recovery_attempts = 0

        async def recover_interrupted(self):
            self.recovery_attempts += 1
            if self.recovery_attempts == 1:
                raise RuntimeError("temporary database outage")

        async def _claim_run(self):
            self.stop()
            return None

    worker = TransientRecoveryWorker()
    asyncio.run(worker.run_forever())
    assert worker.recovery_attempts == 2


def test_real_lualatex_artifact_is_multipage_a4_and_preserves_all_source_text(tmp_path, monkeypatch):
    import shutil
    from types import SimpleNamespace
    import pytest
    from pypdf import PdfReader
    import app.services.latex_resume_service as latex_service

    if not shutil.which("lualatex"):
        pytest.skip("LuaLaTeX is not installed in this test environment.")

    monkeypatch.setattr(latex_service, "get_settings", lambda: SimpleNamespace(
        resume_latex_engine="lualatex", resume_latex_timeout_seconds=75,
    ))

    achievements = [
        f"Verified achievement {i:02d}: designed and implemented a substantial backend service "
        f"with documented operational behaviour, reliable data processing and measurable "
        f"engineering responsibilities. Unique reference SOURCEFACT{i:02d}."
        for i in range(1, 61)
    ]
    master_only_fact = (
        "MASTER RESUME UNIQUE FACT: independently maintained a legacy integration "
        "with documented compatibility requirements."
    )

    profile = {
        "personal": {"full_name": "Jordan Example", "email": "jordan@example.com"},
        "professional_headline": "Software Engineer",
        "professional_summary": "Experienced software engineer building backend systems.",
        "skills": ["Python", "FastAPI"],
        "work_experience": [{
            "company": "Example Ltd", "title": "Technology Developer",
            "start_date": "2024-07-01", "is_current": True,
            "achievements": achievements,
            "technologies": ["Python", "FastAPI", "AWS"],
        }],
        "education": [{"institution": "Example University", "degree": "BSc Computer Science"}],
        "master_resume_text": master_only_fact,
    }

    artifact = latex_service.generate_multi_page_resume(
        profile,
        {
            "title": "Python Backend Engineer",
            "description": "Python, FastAPI, AWS",
            "required_skills": ["Python", "FastAPI"],
        },
        tmp_path / "resume",
    )

    reader = PdfReader(str(artifact.pdf_path), strict=True)
    extracted_pages = [page.extract_text() or "" for page in reader.pages]
    extracted_text = "\n".join(extracted_pages)

    assert artifact.page_count > 1
    assert len(reader.pages) == artifact.page_count

    for page in reader.pages:
        media = page.mediabox
        assert abs(float(media.width) - 595.2756) <= 1.5
        assert abs(float(media.height) - 841.8898) <= 1.5

    assert artifact.ats_validation["paper"].startswith("A4")
    assert artifact.ats_validation["selectable_text"] is True
    assert artifact.ats_validation["font_size"] == "10pt"
    assert artifact.ats_validation["candidate_name_extracted"] is True
    assert artifact.ats_validation["contact_email_extracted"] is True

    assert "Jordan Example" in extracted_text
    assert "jordan@example.com" in extracted_text
    assert master_only_fact in extracted_text

    for i in (1, 30, 60):
        assert f"SOURCEFACT{i:02d}" in extracted_text
