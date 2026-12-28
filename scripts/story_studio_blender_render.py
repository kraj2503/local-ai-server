#!/usr/bin/env python3
"""Render Story Studio shot frame sequences from the configured Blender scene.

Run by animatic_service.py inside Blender's background Python environment.
"""
from __future__ import annotations
import json
import math
import sys
from pathlib import Path

import bpy


def _args_manifest() -> Path:
    args = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    if len(args) != 1:
        raise RuntimeError("Expected one manifest path after --")
    return Path(args[0]).resolve()


def _choose_action(text: str, actions):
    value = (text or "").lower()
    rules = (
        (("run", "running", "sprint", "chase"), "run"),
        (("walk", "walking", "approach", "leave", "travel"), "walk"),
        (("jump", "leap", "hop"), "jump"),
        (("wave", "hello", "goodbye", "signal"), "wave"),
        (("cheer", "celebrate", "victory"), "cheer"),
        (("dance", "dancing"), "dance"),
        (("punch", "fight", "strike", "attack"), "punch"),
        (("fall", "collapse", "trip"), "fall"),
        (("die", "death", "defeat"), "death"),
    )
    for words, action_name in rules:
        if any(word in value for word in words):
            match = next((a for a in actions if a.name.lower() == action_name), None)
            if match:
                return match
    return next((a for a in actions if a.name.lower() == "idle"), None)


def _camera_motion(camera, motion: str, start: int, end: int):
    text = (motion or "").lower()
    base_loc = camera.location.copy()
    base_rot = camera.rotation_euler.copy()
    camera.keyframe_insert(data_path="location", frame=start)
    camera.keyframe_insert(data_path="rotation_euler", frame=start)
    if any(k in text for k in ("push", "dolly in", "zoom in", "approach")):
        camera.location = base_loc + camera.rotation_euler.to_matrix() @ __import__("mathutils").Vector((0, 0, -0.45))
    elif any(k in text for k in ("pull", "dolly out", "zoom out", "retreat")):
        camera.location = base_loc + camera.rotation_euler.to_matrix() @ __import__("mathutils").Vector((0, 0, 0.45))
    elif any(k in text for k in ("pan left", "track left")):
        camera.location.x -= 0.35
    elif any(k in text for k in ("pan right", "track right")):
        camera.location.x += 0.35
    elif "tilt up" in text:
        camera.rotation_euler.x -= math.radians(3)
    elif "tilt down" in text:
        camera.rotation_euler.x += math.radians(3)
    camera.keyframe_insert(data_path="location", frame=end)
    camera.keyframe_insert(data_path="rotation_euler", frame=end)


def main():
    manifest = json.loads(_args_manifest().read_text(encoding="utf-8"))
    scene_path = Path(manifest["scene"]).resolve()
    if not scene_path.is_file():
        raise RuntimeError(f"Scene does not exist: {scene_path}")
    scene = bpy.context.scene
    scene.render.resolution_x, scene.render.resolution_y = map(int, manifest["resolution"])
    scene.render.resolution_percentage = 100
    scene.render.fps = int(manifest.get("fps", 24))
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"
    scene.render.film_transparent = False
    camera = scene.camera or bpy.data.objects.get("V5_Camera")
    if camera is None:
        raise RuntimeError("The Hero Boy scene has no active camera or V5_Camera.")
    scene.camera = camera
    armatures = [obj for obj in scene.objects if obj.type == "ARMATURE"]
    if not armatures:
        raise RuntimeError("The Blender scene contains no armature.")
    armature = armatures[0]
    camera_base_location = camera.location.copy()
    camera_base_rotation = camera.rotation_euler.copy()
    actions = list(bpy.data.actions)
    output_root = Path(manifest["output_root"]).resolve()
    output_root.mkdir(parents=True, exist_ok=True)
    for shot in manifest["shots"]:
        index = int(shot["index"])
        frames = max(1, round(float(shot["duration"]) * scene.render.fps))
        start, end = 1, frames
        if armature.animation_data is None:
            armature.animation_data_create()
        action = _choose_action(str(shot.get("character_action", "")), actions)
        if action is not None:
            armature.animation_data.action = action
            try:
                if action.slots and hasattr(armature.animation_data, "action_slot"):
                    armature.animation_data.action_slot = action.slots[0]
            except Exception:
                pass
        else:
            print("WARNING: no matching character action; rendering scene pose", flush=True)
        # Loop short character actions over the shot duration.
        if action is not None:
            action_start, action_end = map(float, action.frame_range)
            action_len = max(1.0, action_end - action_start)
            for fc in list(armature.animation_data.action.fcurves) if hasattr(armature.animation_data.action, "fcurves") else []:
                for kp in fc.keyframe_points:
                    kp.interpolation = "BEZIER"
            scene.frame_set(int(action_start))
        # Restore camera baseline and apply requested camera choreography.
        camera.animation_data_clear()
        camera.location = camera_base_location.copy()
        camera.rotation_euler = camera_base_rotation.copy()
        _camera_motion(camera, str(shot.get("camera_motion", "")), start, end)
        out_dir = output_root / f"shot_{index:03d}"
        out_dir.mkdir(parents=True, exist_ok=True)
        scene.render.filepath = str(out_dir / "frame_")
        for frame in range(start, end + 1):
            if action is not None:
                action_start, action_end = map(float, action.frame_range)
                action_len = max(1.0, action_end - action_start)
                scene.frame_set(int(action_start + ((frame - 1) % action_len)))
            else:
                scene.frame_set(frame)
            bpy.context.view_layer.update()
            scene.render.filepath = str(out_dir / f"frame_{frame:06d}.png")
            bpy.ops.render.render(write_still=True)
        first_frame = out_dir / "frame_000001.png"
        if first_frame.is_file():
            import shutil
            shutil.copy2(first_frame, output_root.parent / f"shot_{index:03d}" / "scene.png")
        print(f"Rendered shot {index}: {frames} frames", flush=True)


if __name__ == "__main__":
    main()
