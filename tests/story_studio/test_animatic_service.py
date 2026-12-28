import pytest

from app.story_studio.services.animatic_service import AnimaticError, _shot_rows, _wrap
from app.story_studio.services.image_generation_service import build_shot_prompt


def test_shot_rows_extracts_scene_and_shot_metadata():
    package = {
        "scenes": [{
            "scene_number": 1,
            "location": "Abandoned Observatory",
            "shots": [{
                "shot_number": 1,
                "duration_seconds": 5,
                "framing": "Wide Shot",
                "camera_motion": "Slow push in",
                "visual_action": "A blue portal pulses in the darkness.",
                "character_action": "Elara steps toward the portal.",
            }],
        }]
    }
    rows = _shot_rows(package)
    assert len(rows) == 1
    assert rows[0]["duration"] == 5
    assert rows[0]["location"] == "Abandoned Observatory"
    assert "blue portal" in rows[0]["visual_action"]


def test_shot_rows_rejects_invalid_duration():
    with pytest.raises(AnimaticError, match="duration"):
        _shot_rows({"scenes": [{"shots": [{"duration_seconds": 0}]}]})


def test_shot_rows_rejects_empty_storyboard():
    with pytest.raises(AnimaticError, match="No valid storyboard"):
        _shot_rows({"scenes": []})


def test_wrap_collapses_whitespace_and_wraps_text():
    result = _wrap("Elara   enters the hidden laboratory", 12)
    assert result.split() == ["Elara", "enters", "the", "hidden", "laboratory"]
    assert all(len(line) <= 12 for line in result.splitlines())


def test_build_shot_prompt_uses_storyboard_and_style():
    package = {
        "title": "The Last Observatory",
        "visual_style": "cinematic watercolor",
        "characters": [{"name": "Elara", "description": "short silver hair, red coat"}],
    }
    row = {
        "location": "Abandoned Observatory",
        "framing": "Wide shot",
        "visual_action": "A blue portal opens above the telescope.",
        "character_action": "Elara steps toward the portal.",
        "time_of_day": "night",
        "mood": "mysterious",
    }
    prompt = build_shot_prompt(package, row)
    assert "Abandoned Observatory" in prompt
    assert "blue portal" in prompt
    assert "cinematic watercolor" in prompt
    assert "Elara: short silver hair, red coat" in prompt
    assert "No lettering" in prompt
