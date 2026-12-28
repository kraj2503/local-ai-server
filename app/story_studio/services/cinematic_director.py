"""Deterministic cinematic shot planning for vertical Story Studio shorts.

The director enriches authored storyboard shots; it does not rewrite story content.
"""
from __future__ import annotations

from typing import Any

PROFILES = (
    {"name": "establishing", "angle": "wide", "lens_mm": 28, "distance": 1.35, "height": 0.65, "x": 0.0},
    {"name": "tracking_side", "angle": "side", "lens_mm": 40, "distance": 0.95, "height": 0.15, "x": 1.15},
    {"name": "close_reaction", "angle": "close", "lens_mm": 70, "distance": 0.72, "height": 0.35, "x": -0.25},
    {"name": "over_shoulder", "angle": "over_shoulder", "lens_mm": 50, "distance": 1.0, "height": 0.25, "x": 0.55},
    {"name": "low_hero", "angle": "low", "lens_mm": 35, "distance": 1.05, "height": -0.45, "x": -0.35},
    {"name": "high_reveal", "angle": "high", "lens_mm": 32, "distance": 1.25, "height": 1.1, "x": 0.2},
    {"name": "detail_insert", "angle": "detail", "lens_mm": 85, "distance": 0.58, "height": 0.1, "x": 0.0},
)

def _intent(row: dict[str, Any]) -> str:
    text = " ".join(str(row.get(k, "")) for k in ("framing", "visual_action", "character_action", "camera_motion")).lower()
    if any(w in text for w in ("discover", "notice", "surprise", "react", "fear", "shock")):
        return "close_reaction"
    if any(w in text for w in ("look at", "see", "reveals", "reveal", "portal", "object", "mysterious")):
        return "over_shoulder"
    if any(w in text for w in ("hand", "touch", "key", "letter", "button", "opens", "pick up")):
        return "detail_insert"
    if any(w in text for w in ("run", "chase", "walk", "travel", "approach")):
        return "tracking_side"
    if any(w in text for w in ("tower", "giant", "enormous", "heroic", "victory")):
        return "low_hero"
    if any(w in text for w in ("landscape", "arrives", "enters", "establish")):
        return "establishing"
    return ""

def direct_shots(rows: list[dict[str, Any]], aspect_ratio: str = "9:16") -> list[dict[str, Any]]:
    """Return copied shot rows with varied, story-aware camera profiles."""
    result = []
    previous_by_scene: dict[int, str] = {}
    cursor_by_scene: dict[int, int] = {}
    for index, original in enumerate(rows):
        row = dict(original)
        scene_id = int(row.get("scene", 1))
        preferred = _intent(row)
        candidates = [p for p in PROFILES if p["name"] != previous_by_scene.get(scene_id)]
        if preferred:
            selected = next((p for p in candidates if p["name"] == preferred), None)
        else:
            selected = None
        if selected is None:
            cursor = cursor_by_scene.get(scene_id, 0)
            selected = candidates[cursor % len(candidates)]
            cursor_by_scene[scene_id] = cursor + 1
        profile = dict(selected)
        profile["aspect_ratio"] = aspect_ratio
        row["camera_profile"] = profile
        row["shot_type"] = profile["name"]
        previous_by_scene[scene_id] = profile["name"]
        result.append(row)
    return result
