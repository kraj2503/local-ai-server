# Run: blender -b <hero_boy_scene.blend> --python test_story_studio_character_reach.py
import bpy
import sys
from pathlib import Path

script_dir = Path(__file__).resolve().parent
sys.path.insert(0, str(script_dir))
from story_studio_character_blocking import apply_character_reach

armature = next((o for o in bpy.context.scene.objects if o.type == "ARMATURE"), None)
assert armature is not None, "No armature in scene"
assert armature.pose.bones.get("mixamorig:RightHand") is not None, "RightHand bone missing"

collection = bpy.data.collections.new("HomeAI_Reach_Test")
bpy.context.scene.collection.children.link(collection)
target = bpy.data.objects.new("HomeAI_Test_Handle", None)
target.location = (0.0, -1.0, 1.2)
collection.objects.link(target)

result = apply_character_reach(
    armature,
    {"hand_bone": "mixamorig:RightHand", "target": [0.0, -1.0, 1.2],
     "target_object": "HomeAI_Test_Handle", "contact_influence": 1.0},
    start=1, contact=12, end=24, environment_collection=collection,
)
assert result is not None
assert any(c.type == "IK" and c.target == result
           for c in armature.pose.bones["mixamorig:RightHand"].constraints)
assert result.parent == target
print("HOMEAI CHARACTER REACH TEST PASSED")
