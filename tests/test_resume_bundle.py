import csv
import hashlib
import io
import random
import uuid
import zipfile

from app.job_assistant import resume_bundle
from app.job_assistant.resume_bundle import (
    BundleEntry, assemble_bundle, candidate_file_stem, safe_segment,
)


def entry(score=80, company="Acme", role="Backend Engineer", pdf=b"%PDF-1.5 fake", **kw):
    return BundleEntry(
        job_id=uuid.uuid4(), score=score, category="strong_match", company=company, role=role,
        location="Remote", job_url="https://jobs.example.com/1", apply_url="https://boards.greenhouse.io/acme/jobs/1",
        pdf_bytes=pdf, **kw,
    )


def names(result):
    return zipfile.ZipFile(io.BytesIO(result.zip_bytes)).namelist()


def test_safe_segment_strips_separators_traversal_unicode_and_length():
    assert "/" not in safe_segment("a/b\\c")
    assert ".." not in safe_segment("../../etc/passwd")
    assert safe_segment("Zoë Müller – Sr. Engineer") == "Zoe_Muller_Sr_Engineer"
    assert len(safe_segment("x" * 500)) == 80
    assert safe_segment("???") == ""


def test_candidate_file_stem_uses_first_and_last_name():
    assert candidate_file_stem("Kshitiz Raj Singh") == "Kshitiz_Singh_Resume"
    assert candidate_file_stem("Madonna") == "Madonna_Resume"
    assert candidate_file_stem("") == "Resume"


def test_zip_layout_order_and_index():
    low, high = entry(score=55, company="Low Co"), entry(score=91, company="High Co", docx_bytes=b"docx")
    result = assemble_bundle([low, high], full_name="Test Person", max_bytes=10_000_000)
    files = names(result)
    assert files[0] == "00_INDEX.csv"
    assert result.included[0].score == 91
    assert any(n.startswith("01_High_Co_") and n.endswith("/Test_Person_Resume.pdf") for n in files)
    assert any(n.startswith("01_High_Co_") and n.endswith("/Test_Person_Resume.docx") for n in files)
    assert not any(n.startswith("02_Low_Co_") and n.endswith(".docx") for n in files)
    assert any(n.endswith("/job_link.txt") for n in files)
    rows = list(csv.reader(io.StringIO(zipfile.ZipFile(io.BytesIO(result.zip_bytes)).read("00_INDEX.csv").decode("utf-8-sig"))))
    assert rows[0][:3] == ["rank", "score", "category"]
    assert [r[1] for r in rows[1:]] == ["91", "55"]
    assert rows[1][8] == "greenhouse"


def test_long_hostile_titles_and_collisions_are_safe_and_unique():
    entries = [entry(score=70, company="Same", role="../../Role " + "é" * 200) for _ in range(3)]
    result = assemble_bundle(entries, full_name="A B", max_bytes=10_000_000)
    folders = {n.split("/")[0] for n in names(result) if "/" in n}
    assert len(folders) == 3
    for name in names(result):
        assert ".." not in name and not name.startswith("/")
        assert all(len(part) <= 80 + 25 for part in name.split("/"))


def test_size_cap_drops_lowest_scores_first():
    noisy = lambda seed: random.Random(seed).randbytes(100_000)  # incompressible
    entries = [entry(score=90 - i * 10, company=f"C{i}", pdf=b"%PDF" + noisy(str(i))) for i in range(4)]
    full = assemble_bundle(entries, full_name="A B", max_bytes=10_000_000)
    limit = len(full.zip_bytes) - 150_000
    result = assemble_bundle(entries, full_name="A B", max_bytes=limit)
    assert result.dropped_for_size and len(result.included) < 4
    assert min(e.score for e in result.included) > max(e.score for e in result.dropped_for_size)
    assert all(result.skipped[e.job_id].startswith("dropped") for e in result.dropped_for_size)
    nothing = assemble_bundle(entries, full_name="A B", max_bytes=10)
    assert nothing.zip_bytes is None and len(nothing.dropped_for_size) == 4


def test_zip_is_deterministic_and_index_neutralises_formulas():
    risky = entry(company="=HYPERLINK(\"http://x\")", role="@cmd")
    first = assemble_bundle([risky], full_name="A B", max_bytes=10_000_000)
    second = assemble_bundle([risky], full_name="A B", max_bytes=10_000_000)
    assert first.zip_sha256 == second.zip_sha256
    index = zipfile.ZipFile(io.BytesIO(first.zip_bytes)).read("00_INDEX.csv").decode("utf-8-sig")
    assert "'=HYPERLINK" in index and "'@cmd" in index


def test_read_verified_rejects_checksum_mismatch_and_missing(tmp_path, monkeypatch):
    path = tmp_path / "a.pdf"
    path.write_bytes(b"hello")
    monkeypatch.setattr(resume_bundle, "resolve_private_path", lambda rel: tmp_path / rel)
    good = hashlib.sha256(b"hello").hexdigest()
    assert resume_bundle._read_verified("a.pdf", good) == b"hello"
    assert resume_bundle._read_verified("a.pdf", "0" * 64) is None
    assert resume_bundle._read_verified("missing.pdf", good) is None


def test_download_filenames_use_candidate_name_and_role():
    from app.job_assistant.resume_bundle import resume_download_filename, resumes_zip_filename

    assert resume_download_filename("Kshitiz Raj", "Software Engineer, Payments", "pdf") == "Kshitiz_Raj_Software_Engineer_Payments.pdf"
    assert resume_download_filename("Kshitiz Kumar Raj", "AI Engineer", ".docx") == "Kshitiz_Raj_AI_Engineer.docx"
    assert resume_download_filename(None, None, "pdf") == "Resume.pdf"
    assert resumes_zip_filename("Kshitiz Raj", "2026-12-29") == "Kshitiz_Raj_Resumes_2026-12-29.zip"
    assert resumes_zip_filename("", "x") == "Resumes_x.zip"
    assert "HomeAI" not in resume_download_filename("Kshitiz Raj", "x", "pdf")
