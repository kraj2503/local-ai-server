import asyncio
import uuid
from types import SimpleNamespace

from pydantic import SecretStr

from app.job_assistant import report_pipeline as rp
from app.services.resume_manager_service import ResumeBatchUnavailable


def settings(**over):
    base = dict(
        job_report_email_enabled=True, job_report_email_to="me@example.com",
        gmail_smtp_username="bot@example.com", gmail_smtp_app_password=SecretStr("x"),
        job_report_attach_resumes=True, job_report_resume_min_score=50,
        job_report_resume_max_per_run=15, job_report_resume_wait_minutes=45,
        resume_auto_company_research=False,
    )
    base.update(over)
    return SimpleNamespace(**base)


class FakeSession:
    def __init__(self):
        self.executed, self.commits, self.rollbacks = [], 0, 0

    async def get(self, model, key):
        return SimpleNamespace(revision=3)

    async def execute(self, statement):
        self.executed.append(statement)

    async def commit(self):
        self.commits += 1

    async def rollback(self):
        self.rollbacks += 1


def wire(monkeypatch, *, cfg=None, candidates=(), enqueue=None, claim=(True, "preparing")):
    cfg = cfg or settings()
    calls = SimpleNamespace(sent=[], immediate=[], enqueued=[])
    monkeypatch.setattr(rp, "get_settings", lambda: cfg)
    monkeypatch.setattr(rp, "report_config_status", lambda s: ("me@example.com", None))

    async def claim_delivery(session, run, status):
        return claim

    async def select_candidates(session, run_id, revision, *, min_score, limit):
        calls.selected = (revision, min_score, limit)
        return list(candidates)

    async def transition(session, run_id, froms, to):
        return True

    async def send_claimed(session, run, *, note=None):
        calls.sent.append(note)
        return "sent"

    async def deliver(session, run, *, note=None):
        calls.immediate.append(note)
        return "sent"

    async def enqueue_resume_batch(session, **kw):
        calls.enqueued.append(kw)
        if enqueue is not None:
            raise enqueue
        return SimpleNamespace(id=uuid.uuid4())

    monkeypatch.setattr(rp, "claim_delivery", claim_delivery)
    monkeypatch.setattr(rp, "select_resume_candidates", select_candidates)
    monkeypatch.setattr(rp, "_transition", transition)
    monkeypatch.setattr(rp, "send_claimed_report", send_claimed)
    monkeypatch.setattr(rp, "deliver_discovery_report", deliver)
    monkeypatch.setattr(rp, "enqueue_resume_batch", enqueue_resume_batch)
    return calls


RUN = SimpleNamespace(id=uuid.uuid4())


def start():
    return asyncio.run(rp.start_report_pipeline(FakeSession(), RUN))


def test_candidates_enqueue_batch_and_hold_report(monkeypatch):
    ids = [uuid.uuid4(), uuid.uuid4()]
    calls = wire(monkeypatch, candidates=ids)
    assert start() == "awaiting_resumes"
    assert calls.selected == (3, 50, 15)
    kw = calls.enqueued[0]
    assert kw["job_ids"] == ids and kw["trigger"] == "discovery" and kw["discovery_run_id"] == RUN.id
    assert kw["options"] == {"skip_research": True}
    assert calls.sent == [] and calls.immediate == []  # nothing emailed yet


def test_no_candidates_sends_immediately_with_reason(monkeypatch):
    calls = wire(monkeypatch, candidates=[])
    assert start() == "sent"
    assert calls.enqueued == [] and "no resumes" in calls.sent[0]


def test_attach_disabled_delivers_workbook_only(monkeypatch):
    calls = wire(monkeypatch, cfg=settings(job_report_attach_resumes=False), candidates=[uuid.uuid4()])
    assert start() == "sent"
    assert calls.immediate == [None] and calls.enqueued == []


def test_missing_latex_sends_immediately_with_reason(monkeypatch):
    err = ResumeBatchUnavailable("no_latex", "LaTeX engine missing", http_status=503)
    calls = wire(monkeypatch, candidates=[uuid.uuid4()], enqueue=err)
    assert start() == "sent"
    assert "LaTeX engine is not installed" in calls.sent[0]


def test_already_claimed_run_does_nothing(monkeypatch):
    calls = wire(monkeypatch, candidates=[uuid.uuid4()], claim=(False, "sent"))
    assert start() == "sent"
    assert calls.enqueued == [] and calls.sent == []


def test_unexpected_pipeline_error_still_sends_workbook(monkeypatch):
    calls = wire(monkeypatch, candidates=[uuid.uuid4()], enqueue=RuntimeError("boom"))
    assert start() == "sent"
    assert "only the workbook" in calls.sent[0]


def test_hook_and_sweeper_race_sends_exactly_once(monkeypatch):
    sent, state = [], {"won": False}

    async def transition(session, run_id, froms, to):
        if state["won"]:
            return False
        state["won"] = True  # atomic UPDATE ... WHERE status='awaiting_resumes'
        return True

    async def send_claimed(session, run, *, note=None):
        await asyncio.sleep(0.01)
        sent.append(run.id)
        return "sent"

    class Factory:
        def __call__(self):
            return self

        async def __aenter__(self):
            s = FakeSession()
            s.get = lambda model, key: asyncio.sleep(0, result=SimpleNamespace(id=key))
            return s

        async def __aexit__(self, *a):
            return False

    monkeypatch.setattr(rp, "_transition", transition)
    monkeypatch.setattr(rp, "send_claimed_report", send_claimed)

    async def race():
        return await asyncio.gather(*(rp.deliver_pending_report(Factory(), RUN.id) for _ in range(4)))

    results = asyncio.run(race())
    assert len(sent) == 1
    assert results.count("sent") == 1 and results.count("not_pending") == 3


def test_candidate_query_filters_new_strong_possible_and_orders_by_score():
    captured = {}

    class Session:
        async def execute(self, statement):
            captured["sql"] = str(statement.compile(compile_kwargs={"literal_binds": False}))

            class R:
                def scalars(self):
                    return self

                def all(self):
                    return []

            return R()

    asyncio.run(rp.select_resume_candidates(Session(), uuid.uuid4(), 3, min_score=50, limit=7))
    sql = captured["sql"]
    assert "job_discovery_run_jobs.discovery_status" in sql
    assert "job_matches.score >=" in sql and "job_matches.category IN" in sql
    assert "ORDER BY job_matches.score DESC" in sql and "LIMIT" in sql
