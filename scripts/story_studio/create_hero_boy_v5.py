import bpy, os
from mathutils import Vector

ROOT = os.path.expanduser("~/homeai-story-studio")
SOURCE = ROOT + "/assets/source/hero.glb"
SCENE_OUT = ROOT + "/scenes/hero_boy_studio_v5.blend"
RENDER_OUT = ROOT + "/renders/hero_boy_v5.png"

# Fresh scene; import original rig and animation data.
bpy.ops.object.select_all(action="SELECT")
bpy.ops.object.delete(use_global=False)
bpy.ops.import_scene.gltf(filepath=SOURCE)

scene = bpy.context.scene
arm = bpy.data.objects["Armature"]
old_body = bpy.data.objects["Body"]
old_body.hide_render = True
old_body.hide_set(True)

# Hide unrelated imported objects without deleting them.
for name in ("Cube", "Icosphere"):
    obj = bpy.data.objects.get(name)
    if obj:
        obj.hide_render = True
        obj.hide_set(True)

def material(name, color, roughness=0.7, metallic=0):
    m = bpy.data.materials.new(name)
    m.diffuse_color = (*color, 1)
    m.use_nodes = True
    bsdf = m.node_tree.nodes.get("Principled BSDF")
    bsdf.inputs["Base Color"].default_value = (*color, 1)
    bsdf.inputs["Roughness"].default_value = roughness
    bsdf.inputs["Metallic"].default_value = metallic
    return m

navy = material("V5 | Midnight Navy", (0.025, 0.055, 0.13))
teal = material("V5 | Adventure Teal", (0.015, 0.34, 0.39))
blue = material("V5 | Cobalt", (0.035, 0.16, 0.48))
orange = material("V5 | Signal Orange", (1.0, 0.25, 0.045))
skin = material("V5 | Warm Sand", (0.78, 0.53, 0.34))
hair = material("V5 | Espresso Hair", (0.095, 0.045, 0.025))
hair_hi = material("V5 | Hair Highlights", (0.20, 0.09, 0.035))
white = material("V5 | Eye White", (0.96, 0.94, 0.86))
black = material("V5 | Deep Eyes", (0.012, 0.018, 0.03), 0.35)
sole = material("V5 | Sneaker Sole", (0.88, 0.90, 0.91))
grey = material("V5 | Cargo Graphite", (0.055, 0.075, 0.12))
cheek = material("V5 | Warm Cheeks", (0.85, 0.30, 0.25))

def cube(name, loc, dims, mat, bone, bevel=0.035):
    bpy.ops.mesh.primitive_cube_add(size=1, location=loc)
    o = bpy.context.object
    o.name = "V5_" + name
    o.dimensions = dims
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    o.data.materials.append(mat)

    if bevel:
        mod = o.modifiers.new("Soft block edges", "BEVEL")
        mod.width = bevel
        mod.segments = 2
        mod.affect = "EDGES"
        o.modifiers.new("Weighted corner normals", "WEIGHTED_NORMAL")

    vg = o.vertex_groups.new(name=bone)
    vg.add(list(range(len(o.data.vertices))), 1.0, "REPLACE")
    mod = o.modifiers.new("Hero skeleton", "ARMATURE")
    mod.object = arm
    o.parent = arm
    return o

# Head and hairstyle.
cube("Head", (0, 0, 1.43), (0.83, 0.72, 0.69), skin, "mixamorig:Head", 0.075)
cube("Hair_Cap", (0, 0.015, 1.79), (0.88, 0.77, 0.20), hair, "mixamorig:Head", 0.045)
cube("Hair_Back", (0, 0.29, 1.64), (0.84, 0.22, 0.43), hair, "mixamorig:Head", 0.035)
cube("Fringe_Left", (-0.22, -0.365, 1.69), (0.36, 0.12, 0.19), hair_hi, "mixamorig:Head", 0.025)
cube("Fringe_Center", (0.04, -0.385, 1.67), (0.36, 0.13, 0.16), hair, "mixamorig:Head", 0.025)
cube("Fringe_Right", (0.28, -0.34, 1.72), (0.23, 0.12, 0.15), hair_hi, "mixamorig:Head", 0.025)

# Face: front is negative Y.
for x in (-0.19, 0.19):
    cube("Eye_White", (x, -0.371, 1.47), (0.14, 0.045, 0.17), white, "mixamorig:Head", 0.018)
    cube("Eye_Pupil", (x, -0.401, 1.465), (0.075, 0.025, 0.11), black, "mixamorig:Head", 0.012)
    cube("Brow", (x, -0.395, 1.585), (0.16, 0.035, 0.035), hair, "mixamorig:Head", 0.012)

for x in (-0.29, 0.29):
    cube("Cheek", (x, -0.37, 1.34), (0.11, 0.025, 0.055), cheek, "mixamorig:Head", 0.012)

cube("Smile", (0, -0.383, 1.285), (0.22, 0.035, 0.045), orange, "mixamorig:Head", 0.012)
cube("Smile_Left", (-0.095, -0.383, 1.305), (0.035, 0.035, 0.055), orange, "mixamorig:Head", 0.008)
cube("Smile_Right", (0.095, -0.383, 1.305), (0.035, 0.035, 0.055), orange, "mixamorig:Head", 0.008)

# Hoodie torso and details.
cube("Hoodie_Body", (0, 0, 0.83), (0.77, 0.43, 0.53), teal, "mixamorig:Spine1", 0.055)
cube("Hood", (0, 0.22, 1.02), (0.42, 0.17, 0.25), blue, "mixamorig:Spine2", 0.04)
cube("Hoodie_Pocket", (0, -0.226, 0.72), (0.34, 0.035, 0.14), blue, "mixamorig:Spine1", 0.018)
cube("Zipper", (0, -0.225, 0.86), (0.025, 0.025, 0.31), orange, "mixamorig:Spine1", 0.008)
cube("Chest_Emblem", (0.17, -0.25, 0.94), (0.10, 0.035, 0.10), orange, "mixamorig:Spine1", 0.018)

# Arms and articulated hands.
for side, sign in (("Left", 1), ("Right", -1)):
    cube(side+"_Sleeve", (sign*0.47, 0, 0.91), (0.25, 0.40, 0.39),
         blue, "mixamorig:"+side+"Arm", 0.045)
    cube(side+"_Cuff", (sign*0.47, 0, 0.70), (0.25, 0.39, 0.09),
         orange, "mixamorig:"+side+"ForeArm", 0.018)
    cube(side+"_Forearm", (sign*0.47, 0, 0.615), (0.21, 0.32, 0.18),
         teal, "mixamorig:"+side+"ForeArm", 0.025)
    cube(side+"_Hand", (sign*0.47, -0.015, 0.49), (0.20, 0.23, 0.17),
         skin, "mixamorig:"+side+"Hand", 0.025)
    cube(side+"_Wrist_Band", (sign*0.47, -0.02, 0.565), (0.215, 0.25, 0.045),
         orange, "mixamorig:"+side+"Hand", 0.012)

# Cargo trousers and legs.
cube("Waist", (0, 0, 0.52), (0.69, 0.39, 0.16), navy, "mixamorig:Hips", 0.025)

for side, sign in (("Left", 1), ("Right", -1)):
    cube(side+"_Cargo_Thigh", (sign*0.18, 0, 0.405), (0.31, 0.37, 0.23),
         grey, "mixamorig:"+side+"UpLeg", 0.035)
    cube(side+"_Knee", (sign*0.18, -0.195, 0.31), (0.15, 0.035, 0.10),
         navy, "mixamorig:"+side+"UpLeg", 0.015)
    cube(side+"_Shin", (sign*0.18, 0, 0.17), (0.29, 0.34, 0.26),
         navy, "mixamorig:"+side+"Leg", 0.035)
    cube(side+"_Cargo_Pocket", (sign*0.18, -0.19, 0.42), (0.12, 0.035, 0.12),
         blue, "mixamorig:"+side+"UpLeg", 0.012)
    cube(side+"_Sneaker", (sign*0.18, -0.12, 0.055), (0.34, 0.53, 0.15),
         white, "mixamorig:"+side+"Foot", 0.035)
    cube(side+"_Sole", (sign*0.18, -0.12, -0.005), (0.35, 0.54, 0.055),
         sole, "mixamorig:"+side+"Foot", 0.018)
    cube(side+"_Shoe_Tongue", (sign*0.18, -0.28, 0.13), (0.12, 0.08, 0.055),
         orange, "mixamorig:"+side+"Foot", 0.012)

# Studio floor and camera.
floor_mat = material("V5 | Studio Floor", (0.045, 0.065, 0.095))
bpy.ops.mesh.primitive_plane_add(size=200, location=(0, 0, -0.04))
floor = bpy.context.object
floor.name = "V5_Studio_Floor"
floor.data.materials.append(floor_mat)

target = Vector((0, 0, 0.90))
bpy.ops.object.camera_add(location=(2.5, -5.5, 2.35))
camera = bpy.context.object
camera.name = "V5_Camera"
camera.rotation_euler = (target-camera.location).to_track_quat("-Z", "Y").to_euler()
camera.data.type = "ORTHO"
camera.data.ortho_scale = 2.45
scene.camera = camera

def light(name, loc, power, size, color):
    bpy.ops.object.light_add(type="AREA", location=loc)
    o = bpy.context.object
    o.name = name
    o.data.energy = power
    o.data.shape = "DISK"
    o.data.size = size
    o.data.color = color
    o.rotation_euler = (target-o.location).to_track_quat("-Z", "Y").to_euler()

light("V5_Key", (-3, -4, 5), 500, 4, (1.0, 0.82, 0.68))
light("V5_Fill", (4, -2, 2.5), 300, 3, (0.65, 0.82, 1.0))
light("V5_Rim", (0, 3, 4), 550, 2.5, (0.45, 0.75, 1.0))

scene.render.engine = "BLENDER_EEVEE"
scene.eevee.taa_render_samples = 64
scene.render.resolution_x = 1024
scene.render.resolution_y = 1024
scene.render.resolution_percentage = 100
scene.render.image_settings.file_format = "PNG"
scene.render.filepath = RENDER_OUT
scene.view_settings.view_transform = "AgX"
scene.world.color = (0.12, 0.12, 0.12)

# Keep the original animation actions in the file.
scene.frame_start = 0
scene.frame_end = 48
scene.frame_set(0)

bpy.ops.wm.save_as_mainfile(filepath=SCENE_OUT)
bpy.ops.render.render(write_still=True)

print("V5 SCENE:", SCENE_OUT)
print("V5 RENDER:", RENDER_OUT)
print("V5 PARTS:", len([o for o in scene.objects if o.name.startswith("V5_")]))
print("ACTIONS:", [a.name for a in bpy.data.actions])
