#!/usr/bin/env python3
"""Blender-side smoke test for the generated observatory door and hinge."""
from __future__ import annotations

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))


import bpy
from story_studio_scene_builder import build_environment
from story_studio_character_blocking import apply_object_interaction


def main():
    scene = bpy.context.scene
    collection = build_environment(
        scene=scene,
        scene_id=991,
        location="ancient observatory",
        time_of_day="night",
        mood="mysterious",
    )
    hinge_name = "HomeAI_Environment_Scene_991_observatory_door_hinge"
    door_name = "HomeAI_Environment_Scene_991_observatory_door"
    handle_name = "HomeAI_Environment_Scene_991_observatory_door_handle"
    hinge = bpy.data.objects.get(hinge_name)
    door = bpy.data.objects.get(door_name)
    handle = bpy.data.objects.get(handle_name)
    assert hinge is not None, "observatory hinge was not created"
    assert door is not None and door.parent == hinge, "door is not parented to hinge"
    assert handle is not None and handle.parent == door, "handle is not parented to door"
    assert collection.name == "HomeAI_Environment_Scene_991"

    scene["homeai_active_scene_id"] = 991
    apply_object_interaction(
        scene, {"target": "observatory_door", "type": "open", "angle_degrees": 100},
        start=1, end=24, environment_collection=collection,
    )
    apply_object_interaction(
        scene, {"target": "observatory_door", "type": "close", "angle_degrees": 100},
        start=25, end=48, environment_collection=collection,
    )
    assert hinge.animation_data and hinge.animation_data.action, "door has no animation action"
    scene.frame_set(24)
    bpy.context.view_layer.update()
    assert abs(float(hinge.rotation_euler.z)) > 1.0, "door did not reach open pose"
    scene.frame_set(48)
    bpy.context.view_layer.update()
    assert abs(float(hinge.rotation_euler.z)) < 0.001, "door did not return to closed pose"
    print("OBSERVATORY DOOR TEST PASSED", flush=True)


if __name__ == "__main__":
    main()
