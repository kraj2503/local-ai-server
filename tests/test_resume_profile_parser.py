from app.schemas.career_profile import CareerProfileData
from app.services.latex_resume_service import build_resume_content, latex_escape, render_latex
from app.services.resume_profile_parser import merge_into_profile, parse_master_resume

MASTER = """Jordan Example
example.com | jordan@example.com
Summary
Engineer with 2+ years building services. Works across
Python and React.
Experience
Software Engineer \u2013 L2 Mar 2025 \u2013 Present
Acme Bank PLC Pune, IN
\u2022 Built a payments service handling \u223c10 repositories of config
across teams with measurable speedups.
\u2022 Migrated CI/CD pipelines to GitLab.
Graduate Developer Jul 2024 \u2013 Feb 2025
Acme Bank PLC Pune, IN
\u2022 Raised model accuracy from 82% to 96%.
Projects
Atlas \u2013 Multi-Agent System | Python, FastAPI, Pinecone Feb 2025
\u2022 Designed a supervisor agent.
\u2022 Added guardrails.
Technical Skills
Programming: Python, TypeScript
Backend: FastAPI, Multi-Agent Systems (A2A, HITL),
Kafka
Certifications & Courses
Google: Build Agents with ADK, Capstone Project
Engineering & Data Science: NPTEL Data Science, Red Hat Linux
Education
Example Institute Chennai, TN
B.Tech in Computer Science & Engineering | CGPA: 9.05/10 2020 \u2013 2024
"""

THIN = {
    "personal": {"full_name": "Jordan Example", "email": "jordan@example.com"},
    "professional_headline": "software Developer",
    "skills": ["Python", "reactjs"],
    "work_experience": [{"company": "Acme", "title": "Software Engineer", "employment_type": "Full-time",
                         "start_date": "2024-07-29", "achievements": [], "technologies": []}],
    "education": [{"institution": "example institute", "degree": "B.Tech", "grade": "9.01",
                   "start_date": "2020-09-01", "end_date": "2024-06-01"}],
}


def test_parser_extracts_every_section_verbatim():
    parsed = parse_master_resume(MASTER)
    assert parsed["professional_summary"] == "Engineer with 2+ years building services. Works across Python and React."
    first, second = parsed["work_experience"]
    assert first["title"] == "Software Engineer \u2013 L2" and first["is_current"] and first["start_date"].month == 3
    assert first["company"] == "Acme Bank PLC" and first["location"] == "Pune, IN"
    assert first["achievements"][0].endswith("across teams with measurable speedups.")  # wrapped line re-joined
    assert len(first["achievements"]) == 2 and not second["is_current"] and second["end_date"].month == 2
    project = parsed["projects"][0]
    assert project["name"] == "Atlas \u2013 Multi-Agent System"
    assert project["technologies"] == ["Python", "FastAPI", "Pinecone"] and len(project["outcomes"]) == 2
    groups = {g["label"]: g["items"] for g in parsed["skill_groups"]}
    assert groups["Backend"] == ["FastAPI", "Multi-Agent Systems (A2A, HITL)", "Kafka"]
    certs = parsed["certifications"]
    assert {"name": "Build Agents with ADK", "issuer": "Google"} in certs
    assert {"name": "NPTEL Data Science", "issuer": None} in certs  # category, not an issuer
    edu = parsed["education"][0]
    assert (edu["degree"], edu["field_of_study"], edu["grade"]) == ("B.Tech", "Computer Science & Engineering", "CGPA: 9.05/10")


def test_merge_fills_gaps_never_overwrites_and_reports_conflicts():
    merged, notes = merge_into_profile(THIN, parse_master_resume(MASTER))
    assert len(merged["work_experience"]) == 2 and merged["work_experience"][0]["achievements"]
    assert merged["work_experience"][0]["employment_type"] == "Full-time"
    assert merged["professional_headline"] == "Software Developer"
    assert merged["education"][0]["grade"] == "9.01"  # profile value wins
    assert merged["education"][0]["institution"] == "Example Institute"  # same name, resume casing
    assert any(n.startswith("CONFLICT") and "9.05" in n for n in notes)
    assert "reactjs" in merged["skills"] and "Kafka" in merged["skills"]
    CareerProfileData.model_validate(merged)  # stays schema-valid
    # Substantive structured data is left alone on a second pass.
    again, _ = merge_into_profile(merged, parse_master_resume(MASTER))
    assert again["work_experience"] == merged["work_experience"] and again["projects"] == merged["projects"]
    existing = dict(THIN, work_experience=[dict(THIN["work_experience"][0], achievements=["Mine."])])
    kept, _ = merge_into_profile(existing, parse_master_resume(MASTER))
    assert kept["work_experience"][0]["achievements"] == ["Mine."]


def test_import_adds_nothing_that_is_not_in_the_source_text():
    merged, _ = merge_into_profile(THIN, parse_master_resume(MASTER))
    flat = " ".join(MASTER.split())
    for entry in merged["work_experience"]:
        for bullet in entry["achievements"]:
            assert bullet in flat
    for project in merged["projects"]:
        for bullet in project["outcomes"]:
            assert bullet in flat


def test_resume_uses_groups_chronology_grade_line_and_keeps_tilde():
    merged, _ = merge_into_profile(THIN, parse_master_resume(MASTER))
    profile = CareerProfileData.model_validate(merged).model_dump(mode="json")
    content = build_resume_content(profile, {"title": "Python Engineer", "required_skills": ["Python"]})
    sections = dict(content.sections)
    experience = [str(x) for x in sections["Experience"]]
    assert experience.index("Software Engineer \u2013 L2") < experience.index("Graduate Developer")  # newest first
    assert any(line.startswith("Backend: ") for line in sections["Skills"])
    assert len(sections["Certifications"]) == 1 and "; " in sections["Certifications"][0]
    education = [str(x) for x in sections["Education"]]
    assert not any(line == "9.01" for line in education) and any("Grade: 9.01" in line for line in education)
    assert all(not line.startswith("Technologies") for line in sections["Experience"])
    tex = render_latex(content.sections)
    assert r"\textasciitilde{}10" in tex and "\u223c" not in tex


def test_latex_escape_maps_glyphs_the_font_would_drop():
    assert latex_escape("\u223c10 \u2212 x\u00a0y") == r"\textasciitilde{}10 - x y"
