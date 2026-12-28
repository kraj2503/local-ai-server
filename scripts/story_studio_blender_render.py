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
from mathutils import Vector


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


def build_shot_timeline(shots, fps: int):
    """Assign contiguous, non-overlapping global frame ranges to storyboard shots."""
    cursor = 1
    timeline = []
    for shot in shots:
        frames = max(1, round(float(shot["duration"]) * fps))
        item = dict(shot)
        item["_frames"] = frames
        item["_start_frame"] = cursor
        item["_end_frame"] = cursor + frames - 1
        timeline.append(item)
        cursor += frames
    return timeline


def _camera_motion(camera, motion: str, start: int, end: int):
    text = (motion or "").lower()
    base_loc = camera.location.copy()
    base_rot = camera.rotation_euler.copy()
    camera.keyframe_insert(data_path="location", frame=start)
    camera.keyframe_insert(data_path="rotation_euler", frame=start)
    if any(k in text for k in ("push", "dolly in", "zoom in", "approach")):
        camera.location = base_loc + camera.rotation_euler.to_matrix() @ Vector((0, 0, -0.45))
    elif any(k in text for k in ("pull", "dolly out", "zoom out", "retreat")):
        camera.location = base_loc + camera.rotation_euler.to_matrix() @ Vector((0, 0, 0.45))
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


def _configure_camera(camera, shot, base_location, base_rotation, environment_collection):
    """Apply explicit target/framing metadata while retaining safe camera defaults."""
    camera.location = base_location.copy()
    camera.rotation_euler = base_rotation.copy()

    target = None
    object_name = str(shot.get("camera_target_object", "")).strip()
    if object_name:
        target = bpy.data.objects.get(object_name)
        if target is not None and environment_collection not in target.users_collection:
            target = None

    if target is not None:
        target_point = target.matrix_world.translation.copy()
    elif isinstance(shot.get("camera_target"), (list, tuple)) and len(shot["camera_target"]) == 3:
        target_point = Vector(tuple(float(v) for v in shot["camera_target"]))
    else:
        target_point = None

    if target_point is not None:
        offset = camera.location - target_point
        if offset.length < 0.001:
            offset = Vector((0.0, -8.0, 3.5))
        direction = offset.normalized()
        framing = str(shot.get("camera_framing", "")).lower()
        framing_scale = {
            "extreme_closeup": 0.38,
            "closeup": 0.58,
            "close_up": 0.58,
            "medium": 0.85,
            "wide": 1.25,
            "establishing": 1.55,
        }.get(framing, 1.0)
        distance = float(shot.get("camera_distance", offset.length * framing_scale))
        camera.location = target_point + direction * max(0.5, distance)
        direction_to_target = target_point - camera.location
        camera.rotation_euler = direction_to_target.to_track_quat("-Z", "Y").to_euler()

    if shot.get("camera_lens") is not None and camera.data and hasattr(camera.data, "lens"):
        camera.data.lens = float(shot["camera_lens"])


def _add_action_strip(animation_data, track, action, shot, fps):
    """Place a looping action in the global timeline using a dedicated NLA strip."""
    start = int(shot["_start_frame"])
    frames = int(shot["_frames"])
    action_start, action_end = map(float, action.frame_range)
    action_length = max(1.0, action_end - action_start)
    strip = track.strips.new(
        f"HomeAI_Shot_{int(shot['index']):03d}_{action.name}", start, action
    )
    strip.action_frame_start = action_start
    strip.action_frame_end = action_end
    strip.repeat = max(0.01, frames / action_length)
    strip.blend_type = "REPLACE"
    strip.extrapolation = "NOTHING"
    strip.influence = 1.0
    try:
        if getattr(action, "slots", None) and hasattr(strip, "action_slot"):
            strip.action_slot = action.slots[0]
    except (AttributeError, TypeError, RuntimeError) as exc:
        print(f"WARNING: could not assign NLA action slot for {action.name}: {exc}", flush=True)
    return strip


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

    script_dir = Path(__file__).resolve().parent
    if str(script_dir) not in sys.path:
        sys.path.insert(0, str(script_dir))
    from story_studio_scene_builder import build_environment, apply_environment_lighting
    from story_studio_character_blocking import (
        apply_character_blocking, apply_object_interaction
    )

    shots = manifest.get("shots") or []
    if not shots:
        raise RuntimeError("Manifest contains no shots.")
    timeline = build_shot_timeline(shots, scene.render.fps)
    scene.frame_start = timeline[0]["_start_frame"]
    scene.frame_end = timeline[-1]["_end_frame"]

    # Build one reusable environment per storyboard scene.
    environment_collections = {}
    for shot in timeline:
        scene_id = int(shot.get("scene_id", 1))
        if scene_id not in environment_collections:
            environment_collections[scene_id] = build_environment(
                scene=scene,
                scene_id=scene_id,
                location=str(shot.get("location", "Story scene")),
                time_of_day=str(shot.get("time_of_day", "unspecified")),
                mood=str(shot.get("mood", "")),
            )

    # Character actions live on NLA strips; blocking lives on a separate root
    # control, so neither system overwrites the other's animation channels.
    if armature.animation_data is None:
        armature.animation_data_create()
    animation_data = armature.animation_data
    animation_data.action = None
    for old_track in list(animation_data.nla_tracks):
        animation_data.nla_tracks.remove(old_track)
    action_track = animation_data.nla_tracks.new()
    action_track.name = "HomeAI Cinematic Shot Actions"

    # Clear only the camera's prior animation once. Every shot then contributes
    # keys to the same global camera timeline.
    camera.animation_data_clear()
    active_environment = None

    for shot in timeline:
        scene_id = int(shot.get("scene_id", 1))
        selected_environment = environment_collections[scene_id]
        if selected_environment != active_environment:
            for collection in environment_collections.values():
                collection.hide_render = collection != selected_environment
                collection.hide_viewport = collection != selected_environment
            active_environment = selected_environment

        scene["homeai_active_scene_id"] = scene_id
        apply_environment_lighting(
            scene,
            str(shot.get("time_of_day", "unspecified")),
            str(shot.get("mood", "")),
        )

        index = int(shot["index"])
        start = int(shot["_start_frame"])
        end = int(shot["_end_frame"])
        frames = int(shot["_frames"])
        action = _choose_action(str(shot.get("character_action", "")), actions)

        if action is not None:
            _add_action_strip(animation_data, action_track, action, shot, scene.render.fps)
        else:
            print(
                f"WARNING: no matching character action for shot {index}; "
                "rendering the rig's rest pose",
                flush=True,
            )

        apply_character_blocking(
            armature, shot.get("blocking") or {}, start=start, end=end
        )
        apply_object_interaction(
            scene,
            shot.get("interaction") or {},
            start=start,
            end=end,
            environment_collection=selected_environment,
        )

        _configure_camera(
            camera, shot, camera_base_location, camera_base_rotation,
            selected_environment,
        )
        _camera_motion(camera, str(shot.get("camera_motion", "")), start, end)

        out_dir = output_root / f"shot_{index:03d}"
        out_dir.mkdir(parents=True, exist_ok=True)
        for local_frame, global_frame in enumerate(range(start, end + 1), start=1):
            scene.frame_set(global_frame)
            bpy.context.view_layer.update()
            scene.render.filepath = str(out_dir / f"frame_{local_frame:06d}.png")
            bpy.ops.render.render(write_still=True)

        first_frame = out_dir / "frame_000001.png"
        if not first_frame.is_file():
            raise RuntimeError(
                f"Blender failed to render the first frame for shot {index}."
            )
        import shutil
        poster_dir = output_root.parent / f"shot_{index:03d}"
        poster_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(first_frame, poster_dir / "scene.png")
        print(
            f"Rendered shot {index}: frames {start}-{end} "
            f"({frames} local frames)",
            flush=True,
        )

    print(
        f"HOMEAI CINEMATIC RENDER COMPLETE: {len(timeline)} shots, "
        f"{scene.frame_start}-{scene.frame_end} global frames",
        flush=True,
    )


if __name__ == "__main__":
    main()
