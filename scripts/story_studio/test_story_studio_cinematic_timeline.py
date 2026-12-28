#!/usr/bin/env python3
"""Blender integration checks for global cinematic timelines and scoped props."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import bpy
from story_studio_scene_builder import build_environment
from story_studio_character_blocking import (
    apply_character_blocking,
    apply_object_interaction,
)
from story_studio_blender_render import build_shot_timeline, _add_action_strip


def main():
    shots = [
        {"index": 1, "duration": 1.5},
        {"index": 2, "duration": 1.0},
        {"index": 3, "duration": 1.0},
        {"index": 4, "duration": 1.5},
    ]
    timeline = build_shot_timeline(shots, 24)
    expected = [(1, 36), (37, 60), (61, 84), (85, 120)]
    actual = [(s["_start_frame"], s["_end_frame"]) for s in timeline]
    assert actual == expected, f"unexpected global timeline: {actual}"

    scene = bpy.context.scene
    env_a = build_environment(
        scene=scene, scene_id=991, location="ancient observatory",
        time_of_day="night", mood="mysterious",
    )
    env_b = build_environment(
        scene=scene, scene_id=992, location="ancient observatory",
        time_of_day="night", mood="mysterious",
    )
    hinge_a = next(o for o in env_a.objects if o.get("homeai_interaction_target") == "observatory_door")
    hinge_b = next(o for o in env_b.objects if o.get("homeai_interaction_target") == "observatory_door")

    resolved = apply_object_interaction(
        scene, {"target": "observatory_door", "type": "open", "angle_degrees": 100},
        start=61, end=84, environment_collection=env_b,
    )
    assert resolved == hinge_b, "semantic target resolved outside the active environment"
    assert hinge_b.animation_data and hinge_b.animation_data.action
    assert not hinge_a.animation_data, "inactive environment door was animated"

    armature = next(o for o in scene.objects if o.type == "ARMATURE")
    root = apply_character_blocking(
        armature,
        {
            "start_position": [0.0, 0.0, 0.0],
            "end_position": [0.0, 3.7, 0.0],
            "start_yaw_degrees": 180,
            "end_yaw_degrees": 180,
        },
        start=1, end=36,
    )
    assert root is not None and armature.parent == root
    assert root.animation_data and root.animation_data.action

    # Verify the renderer can place a character action on a global NLA strip.
    if armature.animation_data is None:
        armature.animation_data_create()
    armature.animation_data.action = None
    for track in list(armature.animation_data.nla_tracks):
        armature.animation_data.nla_tracks.remove(track)
    track = armature.animation_data.nla_tracks.new()
    action = next((a for a in bpy.data.actions if a.name.lower() == "walk"), None)
    assert action is not None, "Hero Boy walk action is missing"
    strip = _add_action_strip(armature.animation_data, track, action, timeline[0], 24)
    assert strip is not None and strip.action == action
    print("HOMEAI CINEMATIC TIMELINE TEST PASSED", flush=True)


if __name__ == "__main__":
    main()
