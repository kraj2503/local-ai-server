import asyncio
import io
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from openpyxl import load_workbook

from app.job_assistant import reporting


class _Result:
    def __init__(self, rows):
        self._rows = rows

    def scalars(self):
        return self

    def all(self):
        return self._rows


class _Session:
    """Returns canned results in the order _build_workbook issues its queries."""

    def __init__(self, *results):
        self._results = [_Result(r) for r in results]

    async def execute(self, _statement):
        return self._results.pop(0)


def job(title, company, days_ago, url="https://jobs.example.com/x"):
    when = datetime(2026, 12, 20, tzinfo=timezone.utc) - timedelta(days=days_ago)
    return SimpleNamespace(
        id=uuid.uuid4(), title=title, company=company, location="Remote", requisition_id=None,
        canonical_url=url, application_url=url, source_name="src", source_domain="example.com",
        is_active=True, verification_status="verified", first_seen_at=when, last_seen_at=when, discovered_at=when,
    )


def match(job_id, score, category, matched=("python",), missing=("rust",)):
    return SimpleNamespace(job_id=job_id, profile_revision=1, score=score, category=category,
                           matched_skills=list(matched), missing_skills=list(missing))


def build(jobs, matches, new_jobs, **kwargs):
    run = SimpleNamespace(id=uuid.uuid4())
    # queries: all jobs, matches, new jobs, (contacts only when companies exist)
    session = _Session(jobs, matches, new_jobs, [])
    data, top = asyncio.run(reporting._build_workbook(session, run, **kwargs))
    return load_workbook(io.BytesIO(data)), top


def test_new_sheet_sorted_by_score_desc_with_unscored_last_and_new_columns():
    a, b, c = job("Low", "A", 1), job("High", "B", 5), job("NoScore", "C", 0)
    book, top = build([a, b, c], [match(a.id, 55, "possible_match"), match(b.id, 90, "strong_match")], [a, b, c],
                      resume_status={b.id: "01_B_High_90", a.id: "not generated: generation failed"},
                      coverage_by_job={b.id: 83.3})
    assert book.sheetnames == ["Newly Discovered", "All Jobs Discovered"]
    sheet = book["Newly Discovered"]
    headers = [c.value for c in sheet[1]]
    assert {"Matched Skills", "Missing Skills", "Tailored Resume", "ATS Keyword Coverage %"} <= set(headers)
    roles = [sheet.cell(row=r, column=headers.index("Role") + 1).value for r in (2, 3, 4)]
    assert roles == ["High", "Low", "NoScore"]
    resume_col = headers.index("Tailored Resume") + 1
    assert sheet.cell(row=2, column=resume_col).value == "01_B_High_90"
    assert sheet.cell(row=3, column=resume_col).value.startswith("not generated")
    assert sheet.cell(row=2, column=headers.index("ATS Keyword Coverage %") + 1).value == 83.3
    assert sheet.cell(row=2, column=headers.index("Matched Skills") + 1).value == "python"
    assert [r["role"] for r in top] == ["High", "Low"]


def test_urls_are_hyperlinks_and_scores_colored():
    a = job("Role", "A", 1, url="https://jobs.example.com/a")
    book, _ = build([a], [match(a.id, 80, "strong_match")], [a])
    sheet = book["Newly Discovered"]
    headers = [c.value for c in sheet[1]]
    link_cell = sheet.cell(row=2, column=headers.index("Job URL") + 1)
    assert link_cell.hyperlink is not None and link_cell.hyperlink.target == "https://jobs.example.com/a"
    assert sheet.cell(row=2, column=headers.index("Match Score") + 1).fill.start_color.rgb.endswith("C6EFCE")
    assert sheet["A1"].font.bold
