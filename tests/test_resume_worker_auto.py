import asyncio
import hashlib
import uuid
from types import SimpleNamespace

from app.services import resume_manager_worker as w
from app.services.latex_resume_service import GENERATOR_VERSION


class Rows:
    def __init__(self, rows):
        self._rows = rows

    def scalars(self):
        return self

    def all(self):
        return self._rows

    def scalar_one_or_none(self):
        return self._rows[0] if self._rows else None


def factory_for(rows):
    class Session:
        async def execute(self, statement):
            return Rows(rows)

    class Factory:
        def __call__(self):
            return self

        async def __aenter__(self):
            return Session()

        async def __aexit__(self, *a):
            return False

    return Factory()


def make_row(tmp_path, *, version=GENERATOR_VERSION, fingerprint="fp", good_hash=True, docx=None):
    pdf = tmp_path / "r.pdf"
    tex = tmp_path / "r.tex"
    pdf.write_bytes(b"pdf")
    tex.write_bytes(b"tex")
    return SimpleNamespace(
        latex_relative_path="r.tex", pdf_relative_path="r.pdf",
        pdf_sha256=hashlib.sha256(b"pdf").hexdigest() if good_hash else "0" * 64,
        page_count=1, ats_validation={"generator_version": version, "job_fingerprint": fingerprint},
        docx_relative_path=docx, keyword_coverage={"pct": 80},
    )


def find(tmp_path, monkeypatch, row):
    monkeypatch.setattr(w, "resolve_private_path", lambda rel: tmp_path / rel)
    worker = w.ResumeManagerWorker(factory_for([row]))
    return asyncio.run(worker._find_reusable(uuid.uuid4(), 1, uuid.uuid4(), "fp"))


def test_reuse_returns_existing_artifact_without_compiling(tmp_path, monkeypatch):
    found = find(tmp_path, monkeypatch, make_row(tmp_path))
    assert found is not None and found[1] == "r.pdf" and found[6] == {"pct": 80}


def test_reuse_rejected_on_changed_generator_job_text_checksum_or_missing_docx(tmp_path, monkeypatch):
    assert find(tmp_path, monkeypatch, make_row(tmp_path, version=GENERATOR_VERSION - 1)) is None
    assert find(tmp_path, monkeypatch, make_row(tmp_path, fingerprint="other")) is None
    assert find(tmp_path, monkeypatch, make_row(tmp_path, good_hash=False)) is None
    assert find(tmp_path, monkeypatch, make_row(tmp_path, docx="gone.docx")) is None


def test_finished_batch_notifies_report_pipeline_and_never_raises(monkeypatch):
    seen = []

    class Session:
        async def get(self, model, key):
            return SimpleNamespace(discovery_run_id=uuid.UUID(int=7))

    class Factory:
        def __call__(self):
            return self

        async def __aenter__(self):
            return Session()

        async def __aexit__(self, *a):
            return False

    async def deliver(factory, run_id, **kw):
        seen.append(run_id)
        raise RuntimeError("smtp down")

    import app.job_assistant.report_pipeline as rp
    monkeypatch.setattr(rp, "deliver_pending_report", deliver)
    asyncio.run(w.ResumeManagerWorker(Factory())._notify_report(uuid.uuid4()))
    assert seen == [uuid.UUID(int=7)]


def _run_item(monkeypatch, tmp_path, *, skip_research):
    run_id, item_id, job_id, version_id = (uuid.uuid4() for _ in range(4))
    run = SimpleNamespace(id=run_id, worker_token=None, resume_version_id=version_id, profile_revision=1,
                          options={"skip_research": skip_research}, ready_count=0, lease_until=None)
    item = SimpleNamespace(id=item_id, status="processing", stage="", progress_message="", completed_at=None,
                           research_data=None, suggested_recipient=None, email_subject=None, email_body=None,
                           match_score=None, match_category=None, error=None)
    job = SimpleNamespace(id=job_id, title="Backend Engineer", company="Acme", location="Remote",
                          description="Python", required_skills=["Python"], work_arrangement=None,
                          salary_text=None, experience_required=None)
    revision = SimpleNamespace(revision=1, snapshot={"personal": {"full_name": "A B"}, "skills": ["Python"]})
    added = []

    class Session:
        async def get(self, model, key):
            return {"ResumeBatchRun": run, "ResumeBatchItem": item, "JobListing": job,
                    "ResumeVersion": SimpleNamespace(id=version_id)}[model.__name__]

        async def execute(self, statement):
            return Rows([] if "tailored_resumes" in str(statement) else [revision])

        def add(self, obj):
            added.append(obj)

        async def commit(self):
            pass

    class Factory:
        def __call__(self):
            return self

        async def __aenter__(self):
            return Session()

        async def __aexit__(self, *a):
            return False

    worker = w.ResumeManagerWorker(Factory())
    run.worker_token = worker.worker_id
    researched, generated = [], []

    async def research(session, **kw):
        researched.append(kw)
        return {"suggested_contacts": []}

    async def stage(*a, **k):
        return True

    async def no_reuse(*a, **k):
        return None

    def generate(profile, job_data, output_dir):
        generated.append(output_dir)
        root = tmp_path
        tex, pdf = root / "resume.tex", root / "resume.pdf"
        tex.write_text("t"); pdf.write_bytes(b"p")
        return SimpleNamespace(latex_path=tex, pdf_path=pdf, pdf_sha256="x" * 64, page_count=1, ats_validation={},
                               docx_path=None, keyword_coverage={"pct": 50.0})

    monkeypatch.setattr(w, "research_company_role", research)
    monkeypatch.setattr(w, "generate_one_page_resume", generate)
    monkeypatch.setattr(worker, "_set_item_stage", stage)
    monkeypatch.setattr(worker, "_find_reusable", no_reuse)
    monkeypatch.setattr(w, "get_settings", lambda: SimpleNamespace(resume_storage_dir=tmp_path))
    asyncio.run(worker._process_item(run_id, item_id, job_id))
    return item, researched, generated, added


def test_skip_research_option_skips_stage_but_keeps_email_draft(monkeypatch, tmp_path):
    item, researched, generated, added = _run_item(monkeypatch, tmp_path, skip_research=True)
    assert researched == [] and len(generated) == 1
    assert item.status == "ready" and "Backend Engineer" in item.email_body
    assert item.research_data.get("skipped") is True
    assert added and added[0].ats_validation["generator_version"] == GENERATOR_VERSION


def test_research_runs_when_not_skipped(monkeypatch, tmp_path):
    item, researched, _, _ = _run_item(monkeypatch, tmp_path, skip_research=False)
    assert len(researched) == 1 and item.status == "ready"
