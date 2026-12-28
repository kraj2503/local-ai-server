import bpy
import math
import random
from mathutils import Vector

# ---------------------------------------------------------
# HOME AI STORY STUDIO - HERO BOY V1
# Blender 5.x compatible, procedural reusable asset
# ---------------------------------------------------------

random.seed(24)

ROOT = "/home/raj/homeai-story-studio"

# Reset only this new Blender scene.
bpy.ops.object.select_all(action="SELECT")
bpy.ops.object.delete(use_global=False)

for datablocks in (bpy.data.materials,):
    pass

# ---------- Materials ----------

def material(name, color, roughness=0.65, metallic=0.0):
    m = bpy.data.materials.new(name)
    m.diffuse_color = (*color, 1)
    m.use_nodes = True
    bsdf = m.node_tree.nodes.get("Principled BSDF")
    bsdf.inputs["Base Color"].default_value = (*color, 1)
    bsdf.inputs["Roughness"].default_value = roughness
    bsdf.inputs["Metallic"].default_value = metallic
    return m

skin = material("Skin - warm peach", (0.82, 0.48, 0.34))
skin_light = material("Skin - highlight", (1.0, 0.68, 0.51))
hair = material("Hair - deep chestnut", (0.16, 0.045, 0.025))
hair_light = material("Hair - warm highlights", (0.29, 0.075, 0.035))
teal = material("Jacket - rich teal", (0.015, 0.34, 0.35))
teal_dark = material("Jacket - dark trim", (0.008, 0.12, 0.16))
shirt = material("Shirt - warm ivory", (0.88, 0.79, 0.66))
pants = material("Trousers - navy", (0.055, 0.10, 0.23))
shoe = material("Shoes - dark charcoal", (0.025, 0.035, 0.045))
black = material("Eyes and details", (0.035, 0.018, 0.025), 0.25)
white = material("Eye whites", (1.0, 0.91, 0.78), 0.25)
cyan = material("Goggle lenses - cyan", (0.05, 0.72, 0.83), 0.18, 0.15)
gold = material("Pendant - gold", (0.92, 0.48, 0.07), 0.25, 0.65)
grass = material("Grass - emerald", (0.045, 0.25, 0.075))
grass_light = material("Grass - bright", (0.12, 0.42, 0.09))
wood = material("Bench - warm wood", (0.30, 0.12, 0.045))
stone = material("Path - stone", (0.24, 0.27, 0.25))
building_a = material("Building - peach", (0.83, 0.25, 0.19))
building_b = material("Building - golden", (0.91, 0.52, 0.12))
building_c = material("Building - cream", (0.82, 0.69, 0.48))
window = material("Windows - blue glass", (0.10, 0.37, 0.53), 0.22, 0.1)
roof = material("Roof - green", (0.12, 0.31, 0.13))
flower_red = material("Flowers - coral", (0.95, 0.13, 0.19))
flower_yellow = material("Flowers - yellow", (1.0, 0.68, 0.06))

# ---------- Geometry helpers ----------

def cube(name, loc, scale, mat, bevel=0.06):
    bpy.ops.mesh.primitive_cube_add(size=1, location=loc)
    obj = bpy.context.object
    obj.name = name
    obj.dimensions = scale
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    if mat:
        obj.data.materials.append(mat)
    if bevel:
        mod = obj.modifiers.new("Soft rounded edges", "BEVEL")
        mod.width = bevel
        mod.segments = 3
        mod2 = obj.modifiers.new("Weighted corner normals", "WEIGHTED_NORMAL")
    return obj

def sphere(name, loc, scale, mat, segments=24):
    bpy.ops.mesh.primitive_uv_sphere_add(
        segments=segments, ring_count=16, location=loc
    )
    obj = bpy.context.object
    obj.name = name
    obj.scale = scale
    obj.data.materials.append(mat)
    bpy.ops.object.shade_smooth()
    return obj

def cylinder(name, loc, radius, depth, mat, vertices=24):
    bpy.ops.mesh.primitive_cylinder_add(
        vertices=vertices, radius=radius, depth=depth, location=loc
    )
    obj = bpy.context.object
    obj.name = name
    obj.data.materials.append(mat)
    bevel = obj.modifiers.new("Rounded edges", "BEVEL")
    bevel.width = 0.025
    bevel.segments = 2
    obj.modifiers.new("Weighted normals", "WEIGHTED_NORMAL")
    return obj

def look_at(obj, target):
    obj.rotation_euler = (Vector(target) - obj.location).to_track_quat("-Z", "Y").to_euler()

# ---------- Character collection ----------

hero_collection = bpy.data.collections.new("CHARACTER - HERO BOY V1")
bpy.context.scene.collection.children.link(hero_collection)

# Move subsequently created character objects into their own collection.
def move_to_hero(obj):
    for c in list(obj.users_collection):
        c.objects.unlink(obj)
    hero_collection.objects.link(obj)
    return obj

def part(name, loc, scale, mat, bevel=0.06):
    return move_to_hero(cube(name, loc, scale, mat, bevel))

def detail(name, loc, scale, mat):
    return move_to_hero(sphere(name, loc, scale, mat))

# Character faces toward negative Y.
# Shoes and legs
part("Left shoe", (-0.25, 0, 0.20), (0.43, 0.70, 0.30), shoe)
part("Right shoe", (0.25, 0, 0.20), (0.43, 0.70, 0.30), shoe)
part("Left leg", (-0.25, 0, 0.82), (0.48, 0.48, 1.12), pants)
part("Right leg", (0.25, 0, 0.82), (0.48, 0.48, 1.12), pants)

# Torso and shirt
part("Inner shirt", (0, 0, 2.02), (0.95, 0.48, 1.25), shirt, 0.10)
part("Jacket torso", (0, -0.005, 2.12), (1.34, 0.56, 1.30), teal, 0.11)

# Jacket front panels
part("Left jacket panel", (-0.39, -0.30, 2.13), (0.49, 0.075, 1.23), teal, 0.035)
part("Right jacket panel", (0.39, -0.30, 2.13), (0.49, 0.075, 1.23), teal, 0.035)
part("Left lapel", (-0.19, -0.365, 2.47), (0.22, 0.045, 0.49), teal_dark, 0.025).rotation_euler[1] = -0.20
part("Right lapel", (0.19, -0.365, 2.47), (0.22, 0.045, 0.49), teal_dark, 0.025).rotation_euler[1] = 0.20

# Arms, slightly angled outward
left_arm = part("Left sleeve", (-0.89, 0, 2.08), (0.49, 0.55, 1.10), teal, 0.10)
left_arm.rotation_euler[1] = -0.10
right_arm = part("Right sleeve", (0.89, 0, 2.08), (0.49, 0.55, 1.10), teal, 0.10)
right_arm.rotation_euler[1] = 0.10

part("Left hand", (-0.91, -0.015, 1.43), (0.43, 0.48, 0.36), skin, 0.09)
part("Right hand", (0.91, -0.015, 1.43), (0.43, 0.48, 0.36), skin, 0.09)

# Head and neck
part("Neck", (0, 0, 2.83), (0.36, 0.36, 0.28), skin, 0.04)
part("Head", (0, -0.015, 3.35), (1.20, 0.83, 1.05), skin, 0.16)

# Ears
detail("Left ear", (-0.62, -0.02, 3.36), (0.14, 0.19, 0.19), skin)
detail("Right ear", (0.62, -0.02, 3.36), (0.14, 0.19, 0.19), skin)

# Face: eyes, pupils and highlights
for x in (-0.245, 0.245):
    detail("Eye white", (x, -0.438, 3.43), (0.115, 0.045, 0.13), white)
    detail("Dark pupil", (x, -0.479, 3.425), (0.066, 0.028, 0.085), black)
    detail("Eye glint", (x - 0.018, -0.504, 3.46), (0.022, 0.012, 0.025), white)

# Eyebrows
for x, angle in ((-0.245, -0.10), (0.245, 0.10)):
    brow = part("Expressive eyebrow", (x, -0.472, 3.63), (0.22, 0.055, 0.055), hair, 0.025)
    brow.rotation_euler[1] = angle

# Small nose and mouth
detail("Nose", (0, -0.485, 3.29), (0.065, 0.055, 0.075), skin_light)
mouth = part("Mouth", (0, -0.462, 3.12), (0.17, 0.035, 0.045), black, 0.02)

# Hair cap and separate sculptural locks
part("Hair cap", (0, 0.025, 3.89), (1.24, 0.88, 0.36), hair, 0.15)
for i, (x, z, size) in enumerate([
    (-0.48, 4.00, 0.25), (-0.25, 4.10, 0.27),
    (0.02, 4.12, 0.28), (0.30, 4.08, 0.27),
    (0.51, 3.98, 0.23), (-0.12, 3.96, 0.23)
]):
    lock = detail(
        f"Hair sculpted lock {i+1}",
        (x, -0.08, z),
        (size, 0.40, size * 0.75),
        hair_light if i in (1, 3) else hair
    )
    lock.rotation_euler[1] = random.uniform(-0.35, 0.35)

# Goggles across forehead
for x in (-0.29, 0.29):
    # Frame ring
    bpy.ops.mesh.primitive_torus_add(
        major_radius=0.17, minor_radius=0.045,
        major_segments=32, minor_segments=12,
        location=(x, -0.475, 3.84),
    )
    frame = move_to_hero(bpy.context.object)
    frame.name = "Goggle frame"
    frame.data.materials.append(teal_dark)
    # Lens
    lens = detail("Cyan goggle lens", (x, -0.485, 3.84), (0.145, 0.045, 0.145), cyan)

# Goggle bridge and side straps
part("Goggle bridge", (0, -0.49, 3.84), (0.18, 0.06, 0.055), teal_dark, 0.025)
part("Goggle left strap", (-0.58, -0.02, 3.84), (0.18, 0.08, 0.09), teal_dark)
part("Goggle right strap", (0.58, -0.02, 3.84), (0.18, 0.08, 0.09), teal_dark)

# Wrist bands and pendant
part("Left wrist band", (-0.91, -0.02, 1.59), (0.47, 0.52, 0.10), shoe, 0.025)
part("Right wrist band", (0.91, -0.02, 1.59), (0.47, 0.52, 0.10), shoe, 0.025)
cylinder("Pendant outer gold", (0, -0.40, 2.18), 0.13, 0.055, gold)
cylinder("Pendant centre", (0, -0.438, 2.18), 0.075, 0.02, shirt)

# ---------- Environment collection ----------

env = bpy.data.collections.new("ENVIRONMENT - TOWN PARK")
bpy.context.scene.collection.children.link(env)

def move_to_env(obj):
    for c in list(obj.users_collection):
        c.objects.unlink(obj)
    env.objects.link(obj)
    return obj

def env_cube(name, loc, scale, mat, bevel=0.03):
    return move_to_env(cube(name, loc, scale, mat, bevel))

# Ground and path
env_cube("Park ground", (0, 1, -0.22), (24, 24, 0.4), grass, 0.0)
env_cube("Stone walkway", (0, -1.0, -0.005), (5.0, 7.0, 0.12), stone, 0.03)

# Buildings behind the character
for i, x in enumerate((-5.0, -2.8, 2.8, 5.0)):
    height = (5.7, 6.8, 6.4, 5.5)[i]
    facade = (building_a, building_b, building_c, building_a)[i]
    env_cube(f"Town building {i+1}", (x, 5.0, height/2 - 0.1),
             (2.0, 1.2, height), facade, 0.045)
    # Rows of windows
    for row in range(4):
        for col in range(3):
            wx = x - 0.62 + col * 0.62
            wz = 0.75 + row * 1.12
            if wz < height - 0.3:
                env_cube("Blue glass window", (wx, 4.375, wz),
                         (0.35, 0.045, 0.58), window, 0.025)
    env_cube("Green roof", (x, 5.0, height + 0.08),
             (2.2, 1.35, 0.20), roof, 0.04)

# Park bench behind foreground
for x in (-1.2, 1.2):
    env_cube("Bench leg", (x, -0.2, 0.25), (0.12, 0.12, 0.55), shoe)
env_cube("Bench seat", (0, -0.2, 0.58), (2.8, 0.48, 0.16), wood)
env_cube("Bench back", (0, 0.0, 1.02), (2.8, 0.14, 0.72), wood)

# Stylized trees
for x, y, height in ((-4.0, 1.2, 2.8), (4.0, 1.5, 3.1)):
    cylinder("Tree trunk", (x, y, height/2), 0.20, height, wood)
    sphere("Tree canopy", (x, y, height + 0.75), (1.0, 0.85, 1.0), grass_light)

# Flower beds
for i in range(75):
    x = random.uniform(-5.8, 5.8)
    y = random.uniform(-4.5, 2.5)
    if abs(x) < 1.3 and y < 0.5:
        continue
    z = 0.04
    flower_mat = flower_red if i % 2 else flower_yellow
    sphere("Park flower", (x, y, z + 0.10), (0.065, 0.065, 0.065), flower_mat, 12)

# Grass blades as tiny stylized tufts
for i in range(100):
    x = random.uniform(-7, 7)
    y = random.uniform(-5, 4)
    if abs(x) < 1.5 and y < 0.5:
        continue
    blade = env_cube("Grass tuft", (x, y, 0.07),
                     (0.035, 0.035, random.uniform(0.12, 0.25)),
                     grass_light, 0.01)
    blade.rotation_euler[1] = random.uniform(-0.3, 0.3)

# ---------- Lighting and camera ----------

world = bpy.context.scene.world
world.color = (0.18, 0.18, 0.18)
world.use_nodes = True
world.node_tree.nodes["Background"].inputs["Color"].default_value = (0.30, 0.20, 0.27, 1)
world.node_tree.nodes["Background"].inputs["Strength"].default_value = 0.45

bpy.ops.object.light_add(type="AREA", location=(-4, -5, 8))
key = bpy.context.object
key.name = "Large soft key light"
key.data.energy = 1100
key.data.shape = "DISK"
key.data.size = 5.0
look_at(key, (0, 0, 2.2))

bpy.ops.object.light_add(type="AREA", location=(4, 2, 6))
fill = bpy.context.object
fill.name = "Warm rim light"
fill.data.energy = 1500
fill.data.color = (1.0, 0.48, 0.22)
fill.data.size = 4
look_at(fill, (0, 0, 2.5))

bpy.ops.object.light_add(type="AREA", location=(0, -4, 4))
face_light = bpy.context.object
face_light.name = "Face fill"
face_light.data.energy = 250
face_light.data.size = 3
look_at(face_light, (0, 0, 3.2))

bpy.ops.object.camera_add(location=(4.0, -11.8, 5.0))
camera = bpy.context.object
camera.name = "Hero portrait camera"
look_at(camera, (0, 0.6, 2.15))
camera.data.lens = 48
bpy.context.scene.camera = camera

# ---------- Render configuration ----------

scene = bpy.context.scene
scene.render.engine = "BLENDER_EEVEE"
scene.render.resolution_x = 720
scene.render.resolution_y = 1280
scene.render.resolution_percentage = 100
scene.render.image_settings.file_format = "PNG"
scene.render.image_settings.color_mode = "RGBA"
scene.render.film_transparent = False

if hasattr(scene, "eevee"):
    if hasattr(scene.eevee, "taa_render_samples"):
        scene.eevee.taa_render_samples = 96

scene.view_settings.view_transform = "AgX"
scene.render.image_settings.compression = 15

# Organize and save.
scene.render.filepath = ROOT + "/renders/hero_boy_v1.png"

# Hide helper lights/camera from viewport overlays only; they remain renderable.
bpy.ops.object.select_all(action="DESELECT")

bpy.ops.wm.save_as_mainfile(
    filepath=ROOT + "/characters/hero_boy_v1.blend"
)

bpy.ops.render.render(write_still=True)

bpy.ops.wm.save_as_mainfile(
    filepath=ROOT + "/scenes/hero_boy_studio_v1.blend"
)

print("HOME AI STORY STUDIO: HERO BOY V1 COMPLETE")
print("Character:", ROOT + "/characters/hero_boy_v1.blend")
print("Scene:", ROOT + "/scenes/hero_boy_studio_v1.blend")
print("Preview:", ROOT + "/renders/hero_boy_v1.png")
