#!/usr/bin/env python3
"""Spatial blocking and prop interaction helpers for Story Studio."""
from __future__ import annotations

import math
import bpy
from mathutils import Vector


def _vec3(value, default):
    try:
        if isinstance(value, (list, tuple)) and len(value) == 3:
            return Vector(tuple(float(v) for v in value))
    except (TypeError, ValueError):
        pass
    return Vector(default)


def _character_root_control(armature):
    """Create a transform parent so blocking never overwrites the rig action."""
    stored_name = armature.get("homeai_root_control")
    root = bpy.data.objects.get(stored_name) if stored_name else None
    if root is not None:
        return root

    world_matrix = armature.matrix_world.copy()
    root = bpy.data.objects.new(f"{armature.name}_HomeAI_Root", None)
    root.empty_display_type = "SPHERE"
    root.empty_display_size = 0.18
    root.matrix_world = world_matrix
    collections = list(armature.users_collection)
    (collections[0] if collections else bpy.context.scene.collection).objects.link(root)

    armature.parent = root
    armature.matrix_parent_inverse = root.matrix_world.inverted()
    armature.matrix_world = world_matrix
    armature["homeai_root_control"] = root.name
    return root


def apply_character_blocking(armature, blocking, *, start: int, end: int):
    """Keyframe a separate root control, leaving pose/action animation intact."""
    if not isinstance(blocking, dict) or not blocking:
        return None

    root = _character_root_control(armature)
    origin = root.location.copy()
    start_pos = _vec3(blocking.get("start_position"), tuple(origin))
    end_pos = _vec3(blocking.get("end_position"), tuple(start_pos))
    start_yaw = math.radians(float(blocking.get("start_yaw_degrees", 0.0)))
    end_yaw = math.radians(float(
        blocking.get("end_yaw_degrees", blocking.get("start_yaw_degrees", 0.0))
    ))

    for frame, position, yaw in (
        (start, start_pos, start_yaw),
        (end, end_pos, end_yaw),
    ):
        root.location = position
        root.rotation_euler.z = yaw
        root.keyframe_insert(data_path="location", frame=frame, group="HomeAI Blocking")
        root.keyframe_insert(
            data_path="rotation_euler", frame=frame, group="HomeAI Blocking"
        )
    root.update_tag()
    return root


def _resolve_interaction_target(target_name, environment_collection=None):
    def in_scope(obj):
        return (
            environment_collection is None
            or environment_collection in obj.users_collection
        )

    exact = bpy.data.objects.get(target_name)
    if exact is not None and in_scope(exact):
        return exact

    matches = [
        obj for obj in bpy.data.objects
        if in_scope(obj)
        and obj.get("homeai_interaction_target") == target_name
    ]
    if not matches:
        return None
    if len(matches) > 1:
        raise RuntimeError(
            f"Ambiguous interaction target {target_name!r} in "
            f"{environment_collection.name if environment_collection else 'scene'}"
        )
    return matches[0]


def apply_object_interaction(
    scene, interaction, *, start: int, end: int, environment_collection=None
):
    """Animate a scoped object resolved by exact name or semantic interaction ID."""
    if not isinstance(interaction, dict) or not interaction:
        return None

    target_name = str(interaction.get("target", "")).strip()
    action = str(interaction.get("type", "")).lower()
    if not target_name or action not in {
        "open", "close", "activate", "deactivate", "rotate"
    }:
        return None

    target = _resolve_interaction_target(target_name, environment_collection)
    if target is None:
        raise RuntimeError(
            f"Interaction target {target_name!r} not found in "
            f"{environment_collection.name if environment_collection else 'scene'}"
        )

    axis = str(interaction.get("axis", "z")).lower()
    index = {"x": 0, "y": 1, "z": 2}.get(axis, 2)
    angle = math.radians(float(interaction.get("angle_degrees", 85.0)))

    if "homeai_rest_rotation" not in target:
        target["homeai_rest_rotation"] = list(target.rotation_euler)
    if "homeai_rest_scale" not in target:
        target["homeai_rest_scale"] = list(target.scale)

    rest_rotation = list(target["homeai_rest_rotation"])
    rest_scale = list(target["homeai_rest_scale"])
    closed_rotation = rest_rotation.copy()
    open_rotation = rest_rotation.copy()
    open_rotation[index] += angle

    if action in {"open", "rotate"}:
        start_rotation, end_rotation = closed_rotation, open_rotation
        start_scale = end_scale = rest_scale
    elif action == "close":
        start_rotation, end_rotation = open_rotation, closed_rotation
        start_scale = end_scale = rest_scale
    elif action == "activate":
        start_rotation = end_rotation = closed_rotation
        start_scale = rest_scale
        end_scale = [
            value * float(interaction.get("activation_scale", 1.08))
            for value in rest_scale
        ]
    else:
        start_rotation = end_rotation = closed_rotation
        start_scale = [
            value * float(interaction.get("activation_scale", 1.08))
            for value in rest_scale
        ]
        end_scale = rest_scale

    for frame, rotation, scale in (
        (start, start_rotation, start_scale),
        (end, end_rotation, end_scale),
    ):
        target.rotation_euler = rotation
        target.keyframe_insert(
            data_path="rotation_euler", frame=frame, group="HomeAI Interaction"
        )
        target.scale = scale
        target.keyframe_insert(
            data_path="scale", frame=frame, group="HomeAI Interaction"
        )
    target.update_tag()
    return target
