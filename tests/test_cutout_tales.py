import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.cutout_tales import pipeline
from app.cutout_tales.spec_builder import build_spec, group_shots, sanitize_shot


def _timing(parts=1, sentences=6, length=2.0):
    out = []
    for _ in range(parts):
        out.append([
            {"t0": i * length, "t1": (i + 1) * length, "text": f"Why does money matter number {i}?"}
            for i in range(sentences)
        ])
    return out


def _covered(spec, timing):
    for part, sentences in zip(spec["parts"], timing):
        expected = 0
        for shot in part["shots"]:
            assert shot["s"][0] == expected
            expected = shot["s"][1] + 1
        assert expected == len(sentences)


def test_group_shots_covers_every_sentence_without_tiny_shots():
    sentences = _timing(sentences=7, length=1.0)[0]
    groups = group_shots(sentences)
    assert groups[0][0] == 0 and groups[-1][1] == 6
    assert all(b + 1 == next_a for (_, b), (next_a, _) in zip(groups, groups[1:]))
    # a too-short final shot is merged into the previous one, so the last shot may hold one extra sentence
    assert all(b - a + 1 <= 4 for a, b in groups)


def test_heuristic_spec_covers_the_timeline_and_uses_only_valid_values():
    timing = _timing(parts=2)
    spec, planner = asyncio.run(build_spec(timing, "Money"))
    assert planner == "heuristic"
    _covered(spec, timing)
    kinds = {o["k"] for p in spec["parts"] for s in p["shots"] for o in s["overlays"]}
    assert kinds <= {"caption", "icon"}


def test_llm_shots_are_sanitised_and_bad_shots_fall_back():
    timing = _timing(sentences=4, length=2.0)  # 2 shots of 2 sentences each

    async def llm(prompt: str) -> str:
        return json.dumps({"shots": [
            {"i": 1, "set": "castle", "mood": "gold",
             "chars": [{"n": "dragon", "x": 99999, "pose": "fly", "expr": "happy"}],
             "overlays": [{"k": "bigword", "t": 0.2, "text": "X" * 200, "size": 999}, {"k": "nope"}, "junk"]},
            {"i": 2, "set": "apt"},  # no chars and no overlays: unusable
        ]})

    spec, planner = asyncio.run(build_spec(timing, "T", llm))
    assert planner == "mixed"
    _covered(spec, timing)
    first = spec["parts"][0]["shots"][0]
    assert first["set"] == "plain" and first["mood"] == "gold"
    assert first["chars"][0]["n"] == "you" and first["chars"][0]["x"] <= 1720 and first["chars"][0]["pose"] == "idle"
    assert first["overlays"][0]["size"] <= 100 and len(first["overlays"][0]["text"]) <= 61
    assert spec["parts"][0]["shots"][1]["overlays"][0]["k"] == "caption"  # heuristic fallback


def test_llm_failure_falls_back_entirely():
    async def llm(prompt: str) -> str:
        raise RuntimeError("ollama down")

    spec, planner = asyncio.run(build_spec(_timing(), "T", llm))
    assert planner == "heuristic"


def test_sanitize_rejects_speech_without_a_character_and_nudges_simultaneous_overlays():
    shot = sanitize_shot({"overlays": [{"k": "speech", "text": "hi"}, {"k": "stamp", "t": 1, "text": "A"},
                                       {"k": "tag", "t": 1, "text": "B"}]}, 6.0)
    kinds = [o["k"] for o in shot["overlays"]]
    assert "speech" not in kinds
    times = [o["t"] for o in shot["overlays"]]
    assert len(set(times)) == len(times)


def test_split_paragraphs_splits_long_blocks():
    script = "One. Two? Three!\n\n" + " ".join(f"Sentence {i}." for i in range(30))
    paragraphs = pipeline.split_paragraphs(script)
    assert paragraphs[0] == "One. Two? Three!"
    assert len(paragraphs) == 4 and all(len(p.split(". ")) <= 12 for p in paragraphs[1:])


def _settings(tmp_path: Path):
    return SimpleNamespace(cutout_tales_output_dir=tmp_path, cutout_tales_max_script_chars=500)


def test_job_ids_are_validated_and_jobs_round_trip(tmp_path):
    settings = _settings(tmp_path)
    with pytest.raises(pipeline.CutoutError):
        pipeline.job_dir(settings, "../etc")
    job = pipeline.create_job(settings, "  My video ", "Hello there. This is a script.", speed=1.0, use_llm=False, use_music=False)
    assert job["title"] == "My video" and job["status"] == "queued"
    # not active in this process, so a queued job reads as interrupted rather than hanging forever
    assert pipeline.read_job(settings, job["id"])["status"] == "failed"
    assert [j["id"] for j in pipeline.list_jobs(settings)] == [job["id"]]
    pipeline.delete_job(settings, job["id"])
    assert pipeline.list_jobs(settings) == []


def test_create_job_rejects_empty_and_oversized_scripts(tmp_path):
    settings = _settings(tmp_path)
    with pytest.raises(pipeline.CutoutError):
        pipeline.create_job(settings, "t", "   ", speed=1.0, use_llm=False, use_music=False)
    with pytest.raises(pipeline.CutoutError):
        pipeline.create_job(settings, "t", "word " * 200, speed=1.0, use_llm=False, use_music=False)
