#!/usr/bin/env python3
"""Reusable procedural 3D environments for Home AI Story Studio.

Builds a lightweight, deterministic environment collection once per storyboard
scene.  Shot rendering reuses that collection, preserving location continuity.
"""
from __future__ import annotations

import hashlib
import math

import bpy
from mathutils import Vector


def _material(name, color, roughness=0.82, metallic=0.0):
    mat = bpy.data.materials.get(name)
    if mat is None:
        mat = bpy.data.materials.new(name)
        mat.diffuse_color = (*color, 1.0)
        mat.use_nodes = True
        bsdf = mat.node_tree.nodes.get("Principled BSDF")
        if bsdf:
            bsdf.inputs["Base Color"].default_value = (*color, 1.0)
            bsdf.inputs["Roughness"].default_value = roughness
            bsdf.inputs["Metallic"].default_value = metallic
    return mat


def _assign(obj, material):
    if obj.data and hasattr(obj.data, "materials"):
        obj.data.materials.append(material)
    return obj


def _cube(name, location, scale, material, bevel=0.0):
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=location)
    obj = bpy.context.object
    obj.name = name
    obj.dimensions = scale
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    if bevel:
        mod = obj.modifiers.new("Soft stylized edges", "BEVEL")
        mod.width = bevel
        mod.segments = 2
    return _assign(obj, material)


def _cylinder(name, location, radius, depth, material, vertices=8):
    bpy.ops.mesh.primitive_cylinder_add(
        vertices=vertices, radius=radius, depth=depth, location=location
    )
    obj = bpy.context.object
    obj.name = name
    return _assign(obj, material)


def _cone(name, location, radius, depth, material, vertices=7):
    bpy.ops.mesh.primitive_cone_add(
        vertices=vertices, radius1=radius, radius2=0.0,
        depth=depth, location=location
    )
    obj = bpy.context.object
    obj.name = name
    return _assign(obj, material)


def _tree(x, y, scale, trunk, leaf, prefix):
    _cylinder(f"{prefix}_trunk", (x, y, 0.65 * scale), 0.19 * scale,
              1.3 * scale, trunk, 7)
    _cone(f"{prefix}_canopy_lower", (x, y, 1.75 * scale), 1.0 * scale,
          1.8 * scale, leaf, 7)
    _cone(f"{prefix}_canopy_upper", (x, y, 2.55 * scale), 0.72 * scale,
          1.45 * scale, leaf, 7)


def _house(x, y, scale, wall, roof, prefix):
    _cube(f"{prefix}_walls", (x, y, 1.0 * scale),
          (2.8 * scale, 2.3 * scale, 2.0 * scale), wall, 0.08 * scale)
    # A simple pitched-looking roof made from two rotated blocks.
    left = _cube(f"{prefix}_roof_left", (x - 0.72 * scale, y, 2.18 * scale),
                 (1.55 * scale, 2.55 * scale, 0.24 * scale), roof, 0.04 * scale)
    right = _cube(f"{prefix}_roof_right", (x + 0.72 * scale, y, 2.18 * scale),
                  (1.55 * scale, 2.55 * scale, 0.24 * scale), roof, 0.04 * scale)
    left.rotation_euler[1] = math.radians(-27)
    right.rotation_euler[1] = math.radians(27)
    _cube(f"{prefix}_door", (x, y - 1.17 * scale, 0.72 * scale),
          (0.62 * scale, 0.08 * scale, 1.42 * scale),
          _material("HomeAI_Wood_Dark", (0.19, 0.105, 0.055)), 0.025)


def _world_tone(time_of_day, mood):
    time = time_of_day.lower()
    mood = mood.lower()
    if any(word in time for word in ("night", "midnight")):
        return (0.012, 0.025, 0.075, 1.0)
    if any(word in time for word in ("sunset", "dusk", "evening")):
        return (0.16, 0.065, 0.035, 1.0)
    if any(word in mood for word in ("mysterious", "ominous", "dark", "tense")):
        return (0.025, 0.035, 0.065, 1.0)
    return (0.055, 0.11, 0.16, 1.0)


def apply_environment_lighting(scene, time_of_day, mood):
    """Apply per-story-scene world tone while reusing the shared world."""
    world = scene.world
    if world is None:
        world = bpy.data.worlds.new("HomeAI_Story_World")
        scene.world = world
    world.use_nodes = True
    background = world.node_tree.nodes.get("Background")
    if background:
        background.inputs["Color"].default_value = _world_tone(
            time_of_day, mood
        )
        background.inputs["Strength"].default_value = 0.35


def build_environment(*, scene, scene_id, location, time_of_day, mood):
    """Create and return the collection shared by every shot in one scene."""
    name = f"HomeAI_Environment_Scene_{int(scene_id):03d}"
    existing = bpy.data.collections.get(name)
    if existing:
        return existing

    collection = bpy.data.collections.new(name)
    scene.collection.children.link(collection)
    # Link newly-created operators' objects into this collection only.
    before = set(bpy.data.objects.keys())

    ground = _material("HomeAI_Environment_Ground", (0.16, 0.24, 0.20))
    path_mat = _material("HomeAI_Environment_Path", (0.38, 0.31, 0.23))
    trunk = _material("HomeAI_Environment_Bark", (0.20, 0.105, 0.055))
    leaf = _material("HomeAI_Environment_Leaf", (0.12, 0.32, 0.19))
    rock = _material("HomeAI_Environment_Rock", (0.28, 0.32, 0.36))
    wall = _material("HomeAI_Environment_Wall", (0.67, 0.48, 0.30))
    roof = _material("HomeAI_Environment_Roof", (0.25, 0.12, 0.10))
    stone = _material("HomeAI_Environment_Stone", (0.40, 0.43, 0.47))
    gold = _material("HomeAI_Environment_Gold", (0.95, 0.58, 0.16), metallic=0.25)

    # Ground sits just below the character's expected feet and forms a coherent set.
    _cube(f"{name}_ground", (0.0, 3.0, -0.16), (28.0, 24.0, 0.25), ground)
    _cube(f"{name}_path", (0.0, 1.0, -0.015), (2.8, 18.0, 0.08), path_mat)

    location_text = location.lower()
    seed = int(hashlib.sha256(f"{scene_id}:{location}".encode()).hexdigest()[:8], 16)
    # Deterministic low-poly trees frame the background without covering the hero.
    if any(w in location_text for w in ("forest", "wood", "jungle", "garden", "park")):
        for i in range(10):
            x = (-1 if i % 2 == 0 else 1) * (3.2 + (i // 2) * 1.35)
            y = 3.5 + (i // 2) * 1.15
            _tree(x, y, 0.85 + (i % 3) * 0.12, trunk, leaf, f"{name}_tree_{i}")
    elif any(w in location_text for w in ("village", "town", "street", "market", "house")):
        _house(-5.0, 6.0, 1.0, wall, roof, f"{name}_house_left")
        _house(5.0, 7.0, 0.85, wall, roof, f"{name}_house_right")
        for x in (-8.0, 8.0):
            _tree(x, 3.8, 0.8, trunk, leaf, f"{name}_tree_{x}")
    elif any(w in location_text for w in ("castle", "palace", "fortress")):
        _cube(f"{name}_castle_keep", (0, 8, 2.0), (5.5, 3.0, 4.0), stone, 0.12)
        for x in (-3.2, 3.2):
            _cube(f"{name}_tower_{x}", (x, 7.5, 2.7), (1.5, 3.0, 5.4), stone, 0.08)
            _cone(f"{name}_spire_{x}", (x, 7.5, 5.8), 1.15, 1.8, roof, 8)
    elif any(w in location_text for w in ("ruin", "temple", "observatory", "ancient")):
        for x in (-4.0, -2.0, 2.0, 4.0):
            _cylinder(f"{name}_column_{x}", (x, 6.0, 1.5), 0.38, 3.0, stone, 8)
        _cube(f"{name}_lintel", (0, 6.0, 3.15), (9.0, 1.0, 0.55), stone, 0.08)

        # A real, reusable hinged entrance. The empty is the interaction target;
        # the door leaf and its handle are children so the leaf swings around
        # the left hinge instead of rotating around its own centre.
        wood = _material("HomeAI_Observatory_Door_Wood", (0.105, 0.055, 0.032))
        trim = _material("HomeAI_Observatory_Door_Trim", (0.30, 0.19, 0.095), metallic=0.12)
        hinge = bpy.data.objects.new(f"{name}_observatory_door_hinge", None)
        scene.collection.objects.link(hinge)
        hinge.location = (-1.78, 5.42, 1.42)
        hinge.empty_display_type = "PLAIN_AXES"
        hinge.empty_display_size = 0.28
        hinge["homeai_interaction_kind"] = "hinged_door"
        hinge["homeai_interaction_target"] = "observatory_door"
        hinge["homeai_closed_rotation"] = [0.0, 0.0, 0.0]

        door = _cube(f"{name}_observatory_door", (0.0, 5.42, 1.42),
                     (3.56, 0.18, 2.84), wood, 0.055)
        door.parent = hinge
        door.matrix_parent_inverse = hinge.matrix_world.inverted()
        door["homeai_interaction_target"] = hinge.name

        # Raised inset panels and horizontal rails add readable door detail.
        for panel_index, z in enumerate((0.72, 2.05), start=1):
            panel = _cube(f"{name}_observatory_door_panel_{panel_index}",
                          (0.0, 5.315, z), (1.30, 0.035, 0.92), trim, 0.035)
            panel.parent = door
            panel.matrix_parent_inverse = door.matrix_world.inverted()
        handle = _cylinder(f"{name}_observatory_door_handle",
                           (1.42, 5.285, 1.42), 0.075, 0.12, gold, 12)
        handle.rotation_euler.x = math.radians(90)
        handle.parent = door
        handle.matrix_parent_inverse = door.matrix_world.inverted()

        # Small stone jambs visually frame the moving leaf.
        for x in (-1.92, 1.92):
            _cube(f"{name}_observatory_door_jamb_{'L' if x < 0 else 'R'}",
                  (x, 5.48, 1.45), (0.22, 0.42, 2.95), stone, 0.045)

        _cylinder(f"{name}_landmark", (0, 8.0, 1.3), 0.75, 2.6, gold, 8)
    else:
        # Neutral story set: rocks, trees and a distant landmark.
        for i, x in enumerate((-6.0, -4.0, 4.0, 6.0)):
            _tree(x, 5.5 + (i % 2), 0.72, trunk, leaf, f"{name}_tree_{i}")
        for i, x in enumerate((-3.0, 3.0)):
            bpy.ops.mesh.primitive_ico_sphere_add(
                subdivisions=1, radius=0.8, location=(x, 2.8, 0.45)
            )
            obj = bpy.context.object
            obj.name = f"{name}_rock_{i}"
            obj.scale = (1.2, 0.8, 0.7)
            _assign(obj, rock)

    # Scene lighting and world tone are adjusted conservatively; preserve existing lights.
    world = scene.world
    if world is None:
        world = bpy.data.worlds.new("HomeAI_Story_World")
        scene.world = world
    world.use_nodes = True
    background = world.node_tree.nodes.get("Background")
    if background:
        background.inputs["Color"].default_value = _world_tone(time_of_day, mood)
        background.inputs["Strength"].default_value = 0.35

    # Move only newly-created objects into the environment collection.
    created = [bpy.data.objects[key] for key in set(bpy.data.objects.keys()) - before]
    for obj in created:
        for users_collection in list(obj.users_collection):
            users_collection.objects.unlink(obj)
        collection.objects.link(obj)
    return collection
