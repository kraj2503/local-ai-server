import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.cutout_tales import pipeline
from app.cutout_tales.script_parser import NARRATOR, ScriptError, parse_script, story_json
from app.cutout_tales.spec_builder import Layout, build_spec, group_shots

SCRIPT = """Maya worked night shifts to save a thousand dollars. Then her boss called her in.
Crane: The vault is empty. And your name is on the log.
Leo [am_michael]: I had no choice.
Maya: Then why is it signed with my name?
Behind them, the door creaked open.
"""


def _timed(lines, length=2.5):
    out, t = [], 0.5
    for line in lines:
        out.append({**line, "t0": t, "t1": t + length, "speech_end": t + length - 0.3})
        t += length
    return [out]


def _covered(spec, timing):
    for part, lines in zip(spec["parts"], timing):
        expected = 0
        for shot in part["shots"]:
            assert shot["s"][0] == expected
            expected = shot["s"][1] + 1
        assert expected == len(lines)


def test_parser_assigns_voices_characters_and_splits_narration():
    lines, cast = parse_script(SCRIPT)
    assert [l["who"] for l in lines][:2] == [NARRATOR, NARRATOR]            # narration split into sentences
    assert lines[2] == {"who": "CRANE", "text": "The vault is empty. And your name is on the log."}  # dialogue stays whole
    assert cast["LEO"]["voice"] == "am_michael"                             # explicit voice honoured
    assert cast["MAYA"]["voice"][:2] == "af" and cast["CRANE"]["voice"][:2] in ("am", "bm")  # gender hint from names
    chars = [c["char"] for w, c in cast.items() if w != NARRATOR]
    assert len(set(chars)) == 3
    assert len({c["voice"] for c in cast.values()}) == len(cast)


def test_parser_pure_narration_gets_a_host_and_limits_are_enforced():
    _, cast = parse_script("Once upon a time there was a king. He ruled wisely for many years.")
    assert cast[NARRATOR]["char"] == "you"
    with pytest.raises(ScriptError):
        parse_script("   \n  ")
    many = "\n".join(f"Person{i}: hello there friend." for i in range(8))
    with pytest.raises(ScriptError):
        parse_script(many)


def test_story_json_has_a_voice_per_speaker_and_pauses():
    lines, cast = parse_script(SCRIPT)
    story = story_json(lines, cast, speed=1.1)
    assert set(story["cast"]) == set(cast) and story["lead_in"] == 0.5
    assert all(l["gap"] >= 0.3 for l in story["lines"])


def test_group_shots_never_merge_different_speakers_and_cover_everything():
    lines, _ = parse_script(SCRIPT)
    timing = _timed(lines, 1.0)[0]
    groups = group_shots(timing)
    assert groups[0][0] == 0 and groups[-1][1] == len(timing) - 1
    assert all(len({timing[i]["who"] for i in range(a, b + 1)}) == 1 for a, b in groups)


@pytest.mark.parametrize("orientation", ["vertical", "landscape"])
def test_heuristic_spec_places_cast_inside_the_frame_and_times_their_mouths(orientation):
    lines, cast = parse_script(SCRIPT)
    timing = _timed(lines)
    spec, planner = asyncio.run(build_spec(timing, "T", cast, orientation=orientation))
    assert planner == "heuristic" and spec["orientation"] == orientation
    _covered(spec, timing)
    layout = Layout(orientation)
    for shot in spec["parts"][0]["shots"]:
        assert 1 <= len(shot["chars"]) <= layout.max_chars
        lo, hi = (700, 1220) if orientation == "vertical" else (200, 1720)
        assert all(lo <= c["x"] <= hi for c in shot["chars"])
        assert len({o["y"] for o in shot["overlays"] if o["k"] == "tag"}) <= 1
    talking = [c for s in spec["parts"][0]["shots"] for c in s["chars"] if c["who"] == "CRANE" and c["talk"]]
    assert talking and all(a < b for c in talking for a, b in c["talk"])    # the speaker's mouth moves during their line


def test_llm_design_is_validated_and_positions_come_from_slots():
    lines, cast = parse_script(SCRIPT)
    timing = _timed(lines)

    async def llm(prompt: str) -> str:
        return json.dumps({"shots": [
            {"i": 1, "set": "castle", "mood": "gold", "poses": {"MAYA": "fly"},
             "overlays": [{"k": "bigword", "t": 0.2, "text": "X" * 200, "size": 999, "x": 99999, "y": -50}, {"k": "nope"}, "junk"]},
            {"i": 3, "set": "office", "mood": "night", "expressions": {"CRANE": "angry", "Crane": "nonsense"},
             "overlays": [{"k": "stamp", "t": 1, "text": "accused"}, {"k": "icon", "t": 1, "kind": "lock"}]},
        ]})

    spec, planner = asyncio.run(build_spec(timing, "T", cast, llm, orientation="vertical"))
    assert planner == "mixed"
    first = spec["parts"][0]["shots"][0]
    assert first["set"] == "plain" and first["mood"] == "gold"
    big = next(o for o in first["overlays"] if o["k"] == "bigword")
    assert big["size"] <= 90 and big["x"] == 960 and 0 < big["y"] < 1080 and len(big["text"]) <= 23
    third = spec["parts"][0]["shots"][2]
    assert next(c for c in third["chars"] if c["who"] == "CRANE")["expr"] == "angry"
    assert {o["k"] for o in third["overlays"]} == {"stamp", "icon"}


def test_llm_failure_falls_back_entirely():
    lines, cast = parse_script(SCRIPT)

    async def llm(prompt: str) -> str:
        raise RuntimeError("ollama down")

    _, planner = asyncio.run(build_spec(_timed(lines), "T", cast, llm))
    assert planner == "heuristic"


def _settings(tmp_path: Path):
    return SimpleNamespace(cutout_tales_output_dir=tmp_path / "jobs", cutout_tales_max_script_chars=500)


def test_job_ids_are_validated_and_jobs_round_trip(tmp_path):
    settings = _settings(tmp_path)
    with pytest.raises(pipeline.CutoutError):
        pipeline.job_dir(settings, "../etc")
    job = pipeline.create_job(settings, "  My video ", SCRIPT, speed=1.0, use_llm=False, music="calm", orientation="vertical")
    assert job["title"] == "My video" and job["status"] == "queued" and {s["name"] for s in job["speakers"]} >= {"Maya", "Crane", "Leo"}
    assert pipeline.read_job(settings, job["id"])["status"] == "failed"  # not active in this process: reads as interrupted
    assert [j["id"] for j in pipeline.list_jobs(settings)] == [job["id"]]
    pipeline.delete_job(settings, job["id"])
    assert pipeline.list_jobs(settings) == []


def test_create_job_rejects_empty_and_oversized_scripts(tmp_path):
    settings = _settings(tmp_path)
    with pytest.raises(pipeline.CutoutError):
        pipeline.create_job(settings, "t", "   ", speed=1.0, use_llm=False, music="none", orientation="vertical")
    with pytest.raises(pipeline.CutoutError):
        pipeline.create_job(settings, "t", "word " * 200, speed=1.0, use_llm=False, music="none", orientation="vertical")


def test_vault_template_ignores_the_script_and_pins_its_settings(tmp_path):
    settings = SimpleNamespace(cutout_tales_output_dir=tmp_path / "jobs", cutout_tales_max_script_chars=500,
                               cutout_tales_tool_dir=Path(__file__).resolve().parents[1] / "tools" / "growkaz_cutout")
    job = pipeline.create_job(settings, "", "", speed=1.3, use_llm=True, music="none", orientation="landscape", template="vault")
    assert job["template"] == "vault" and job["orientation"] == "vertical" and job["music"] == "suspense" and job["use_llm"] is False
    assert {s["name"] for s in job["speakers"]} == {"N", "Maya", "Crane", "Leo"}
    with pytest.raises(pipeline.CutoutError):
        pipeline.create_job(settings, "x", "", speed=1.0, use_llm=False, music="none", orientation="vertical", template="nope")


def _story_timing():
    rows = [("N", "Maya had saved a thousand dollars for a year."), ("N", "Then the manager called her into the office."),
            ("CRANE", "The vault is empty. And your name is on the log."), ("MAYA", "Then why is it signed with my name?"),
            ("N", "Nobody answered. Behind them, the door creaked open."), ("LEO", "You should have kept quiet, Maya!")]
    out, t = [], 0.5
    for who, text in rows:
        out.append({"t0": t, "t1": t + 2.6, "text": text, "who": who, "speech_end": t + 2.4})
        t += 2.95
    return [out]


def _story_cast():
    mk = lambda name, char, narrator=False: {"name": name, "char": char, "voice": "bm_george", "color": (1, 1, 1), "narrator": narrator}
    return {"N": mk("Narrator", None, True), "MAYA": mk("Maya", "friend2"), "CRANE": mk("Crane", "boss"), "LEO": mk("Leo", "friend1")}


def test_planner_uses_closeups_a_single_reveal_tension_and_the_closing_card():
    import asyncio

    spec, planner = asyncio.run(build_spec(_story_timing(), "The Vault", _story_cast(), None, orientation="vertical", ending="continued"))
    shots = [s for p in spec["parts"] for s in p["shots"]]
    assert planner == "heuristic"
    reveals = [s for s in shots if "reveal" in s]
    assert len(reveals) <= 1
    for s in reveals:
        assert s["cx"] == 1120 and s["dark"] > 0 and all(c["who"] != "LEO" for c in s["chars"])  # the entrant is only a silhouette
    assert any(c["s"] > 1.3 for s in shots for c in s["chars"]), "expected a close-up"
    assert all(len(s["chars"]) <= 2 for s in shots)
    last = shots[-1]
    assert [o["text"] for o in last["overlays"] if o["k"] == "stamp"] == ["TO BE CONTINUED"]


def test_check_script_reports_speakers_length_and_errors():
    from app.cutout_tales import options

    ok = options.check_script("Maya: Hello there, how are you today.\nCrane: I am fine, thank you very much.\nThe night went on.\nMaya: Goodbye now.", 5000)
    assert ok["ok"] and ok["lines"] == 4 and {s["name"] for s in ok["speakers"]} >= {"Maya", "Crane"} and ok["estimated_seconds"] > 5
    assert options.check_script("x" * 30, 10)["ok"] is False
    opts = options.story_options(5000)
    assert opts["limits"]["max_speakers"] == 5 and opts["voices"]["female"] and "closeup" not in str(opts["scenes"])


def test_closeups_never_use_wide_arm_poses():
    from app.cutout_tales.spec_builder import Layout, _chars

    shot = {"present": ["CRANE"], "kind": "closeup", "speakers": ["CRANE"], "tension": False, "index": 0, "t0": 0.0, "duration": 3.0,
            "lines": [{"who": "CRANE", "t0": 0.0, "t1": 2.0, "text": "Look at me!"}]}
    out = _chars(shot, _story_cast(), Layout("vertical"), poses={"CRANE": "point"})
    assert out[0]["pose"] == "hips" and out[0]["s"] > 1.3
