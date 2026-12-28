import bpy
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from story_studio_scene_builder import build_environment
from story_studio_character_blocking import (
    apply_character_reach,
    apply_character_blocking,
    apply_object_interaction,
)

scene = bpy.context.scene

armature = next(
    (o for o in scene.objects if o.type == "ARMATURE"),
    None,
)
assert armature is not None, "Hero Boy armature missing"

hand = armature.pose.bones.get("mixamorig:RightHand")
assert hand is not None, "Mixamo RightHand missing"

collection = build_environment(
    scene=scene,
    scene_id=992,
    location="ancient observatory",
    time_of_day="night",
    mood="mysterious",
)

handle_name = "HomeAI_Environment_Scene_992_observatory_door_handle"
hinge_name = "HomeAI_Environment_Scene_992_observatory_door_hinge"

handle = bpy.data.objects.get(handle_name)
hinge = bpy.data.objects.get(hinge_name)

assert handle is not None, "Observatory handle missing"
assert hinge is not None, "Observatory hinge missing"

# Use the actual handle origin as the contact point.
bpy.context.view_layer.update()
contact_point = handle.matrix_world.translation.copy()

reach_target = apply_character_reach(
    armature,
    {
        "hand_bone": "mixamorig:RightHand",
        "target": list(contact_point),
        "target_object": handle_name,
        "chain_count": 3,
        "contact_influence": 1.0,
    },
    start=1,
    contact=12,
    end=60,
    environment_collection=collection,
)

assert reach_target is not None
assert reach_target.parent == handle

ik = next(
    (c for c in hand.constraints if c.type == "IK" and c.target == reach_target),
    None,
)
assert ik is not None, "Hand IK constraint missing"

# Open the door while the hand remains attached to its handle.
apply_object_interaction(
    scene,
    {
        "target": "observatory_door",
        "type": "open",
        "angle_degrees": 25,
    },
    start=12,
    end=48,
    environment_collection=collection,
)


# Position Hero Boy immediately in front of the observatory door.
apply_character_blocking(
    armature,
    {
        "start_position": [1.338, 5.235, 0.0],
        "end_position": [1.338, 5.235, 0.0],
        "start_yaw_degrees": 180.0,
        "end_yaw_degrees": 180.0,
    },
    start=1,
    end=48,
)


print("=== OBSERVATORY REACH EVALUATION ===")

for frame in (1, 12, 24, 36, 48):
    scene.frame_set(frame)
    bpy.context.view_layer.update()

    depsgraph = bpy.context.evaluated_depsgraph_get()
    evaluated = armature.evaluated_get(depsgraph)
    evaluated_hand = evaluated.pose.bones["mixamorig:RightHand"]

    hand_head = evaluated.matrix_world @ evaluated_hand.head
    hand_tail = evaluated.matrix_world @ evaluated_hand.tail

    evaluated_target = reach_target.evaluated_get(depsgraph)
    target_position = evaluated_target.matrix_world.translation.copy()

    head_distance = (hand_head - target_position).length
    tail_distance = (hand_tail - target_position).length

    print(
        f"Frame {frame}: "
        f"IK={ik.influence:.2f}, "
        f"head={tuple(round(v, 3) for v in hand_head)}, "
        f"tail={tuple(round(v, 3) for v in hand_tail)}, "
        f"target={tuple(round(v, 3) for v in target_position)}, "
        f"head_distance={head_distance:.4f}, "
        f"tail_distance={tail_distance:.4f}, "
        f"hinge={hinge.rotation_euler.z:.3f}"
    )

print("=== LIVE IK CONFIGURATION ===")
print("Chain count:", ik.chain_count)
print("Use stretch:", ik.use_stretch)
print("Use tail:", ik.use_tail)
print("Iterations:", ik.iterations)
print("Pole target:", ik.pole_target.name if ik.pole_target else None)

print("=== STRUCTURAL CHECKS ===")
print("Hand bone:", hand.name)
print("IK target parent:", reach_target.parent.name)
print("Target follows handle:", reach_target.parent == handle)
print("Door hinge:", hinge.name)

print("OBSERVATORY REACH STRUCTURAL TEST PASSED")
