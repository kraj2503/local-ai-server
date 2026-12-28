import bpy
import os
from mathutils import Vector

ROOT = os.path.expanduser("~/homeai-story-studio")
SOURCE = os.path.join(ROOT, "assets/source/hero.glb")
SCENE_OUT = os.path.join(ROOT, "scenes/hero_boy_studio_v4.blend")
RENDER_OUT = os.path.join(ROOT, "renders/hero_boy_v4.png")

# Start with a clean scene and import the original GLB.
bpy.ops.object.select_all(action="SELECT")
bpy.ops.object.delete(use_global=False)
bpy.ops.import_scene.gltf(filepath=SOURCE)

scene = bpy.context.scene

# Keep the source objects, but exclude suspected export artifacts from this preview.
for obj in scene.objects:
    if obj.name in {"Cube", "Icosphere"}:
        obj.hide_render = True

body = bpy.data.objects.get("Body")
if body is None:
    raise RuntimeError("Hero Body mesh was not imported.")

# Calculate the actual world-space bounds of the character.
corners = [
    body.matrix_world @ Vector(corner)
    for corner in body.bound_box
]
mins = Vector((
    min(v.x for v in corners),
    min(v.y for v in corners),
    min(v.z for v in corners),
))
maxs = Vector((
    max(v.x for v in corners),
    max(v.y for v in corners),
    max(v.z for v in corners),
))
center = (mins + maxs) / 2
height = maxs.z - mins.z

print("Hero bounds:", tuple(round(v, 3) for v in mins),
      "to", tuple(round(v, 3) for v in maxs))
print("Hero height:", round(height, 3))

# Ground plane.
bpy.ops.mesh.primitive_plane_add(
    size=max(height * 8, 8),
    location=(center.x, center.y, mins.z - 0.025),
)
floor = bpy.context.object
floor.name = "V4_Studio_Floor"

floor_mat = bpy.data.materials.new("V4_Matte_Backdrop")
floor_mat.diffuse_color = (0.055, 0.075, 0.11, 1)
floor_mat.use_nodes = True
floor_mat.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (
    0.055, 0.075, 0.11, 1
)
floor_mat.node_tree.nodes["Principled BSDF"].inputs["Roughness"].default_value = 0.85
floor.data.materials.append(floor_mat)

# Camera: front three-quarter view.
bpy.ops.object.camera_add(
    location=center + Vector((height * 1.7, -height * 3.0, height * 0.65))
)
camera = bpy.context.object
camera.name = "V4_Preview_Camera"
direction = center - camera.location
camera.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
camera.data.type = "ORTHO"
camera.data.ortho_scale = height * 2.35
scene.camera = camera

# Studio lighting.
def area_light(name, location, energy, size, color, target):
    bpy.ops.object.light_add(type="AREA", location=location)
    light = bpy.context.object
    light.name = name
    light.data.energy = energy
    light.data.shape = "DISK"
    light.data.size = size
    light.data.color = color
    light.rotation_euler = (Vector(target) - light.location).to_track_quat(
        "-Z", "Y"
    ).to_euler()
    return light

area_light(
    "V4_Key",
    center + Vector((-height * 2, -height * 2, height * 2.5)),
    450, height * 1.4, (1.0, 0.82, 0.68), center
)
area_light(
    "V4_Fill",
    center + Vector((height * 2, -height, height)),
    250, height * 1.5, (0.65, 0.78, 1.0), center
)
area_light(
    "V4_Rim",
    center + Vector((0, height * 2, height * 1.8)),
    500, height, (0.55, 0.72, 1.0), center
)

# Render configuration.
scene.render.engine = "BLENDER_EEVEE"
scene.eevee.taa_render_samples = 64
scene.render.resolution_x = 1024
scene.render.resolution_y = 1024
scene.render.resolution_percentage = 100
scene.render.image_settings.file_format = "PNG"
scene.render.filepath = RENDER_OUT
scene.render.film_transparent = False

scene.world.color = (0.12, 0.12, 0.12)
scene.view_settings.view_transform = "AgX"

# Save a separate editable V4 scene and render its preview.
bpy.ops.wm.save_as_mainfile(filepath=SCENE_OUT)
bpy.ops.render.render(write_still=True)

print("V4 SCENE:", SCENE_OUT)
print("V4 RENDER:", RENDER_OUT)
