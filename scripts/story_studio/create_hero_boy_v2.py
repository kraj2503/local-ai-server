import bpy
import math
import random
from mathutils import Vector

ROOT = "/home/raj/homeai-story-studio"
SOURCE = ROOT + "/scenes/hero_boy_studio_v1.blend"

random.seed(42)

# Always start from V1 so repeated runs never duplicate enhancements.
bpy.ops.wm.open_mainfile(filepath=SOURCE)

scene = bpy.context.scene

def mat(name, color, roughness=0.5, metallic=0):
    m = bpy.data.materials.get(name)
    if m:
        return m
    m = bpy.data.materials.new(name)
    m.diffuse_color = (*color, 1)
    m.use_nodes = True
    bsdf = m.node_tree.nodes.get("Principled BSDF")
    bsdf.inputs["Base Color"].default_value = (*color, 1)
    bsdf.inputs["Roughness"].default_value = roughness
    bsdf.inputs["Metallic"].default_value = metallic
    return m

def cube(name, loc, scale, material, bevel=0.035):
    bpy.ops.mesh.primitive_cube_add(size=1, location=loc)
    o = bpy.context.object
    o.name = name
    o.dimensions = scale
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    o.data.materials.append(material)
    if bevel:
        b = o.modifiers.new("Soft edges", "BEVEL")
        b.width = bevel
        b.segments = 4
        o.modifiers.new("Weighted normals", "WEIGHTED_NORMAL")
    return o

def sphere(name, loc, scale, material):
    bpy.ops.mesh.primitive_uv_sphere_add(
        segments=32, ring_count=20, location=loc
    )
    o = bpy.context.object
    o.name = name
    o.scale = scale
    o.data.materials.append(material)
    bpy.ops.object.shade_smooth()
    return o

def cylinder(name, loc, radius, depth, material):
    bpy.ops.mesh.primitive_cylinder_add(
        vertices=32, radius=radius, depth=depth, location=loc
    )
    o = bpy.context.object
    o.name = name
    o.data.materials.append(material)
    b = o.modifiers.new("Soft edges", "BEVEL")
    b.width = 0.02
    b.segments = 3
    return o

def collection(name):
    c = bpy.data.collections.get(name)
    if c is None:
        c = bpy.data.collections.new(name)
        scene.collection.children.link(c)
    return c

def organize(obj, coll):
    for c in list(obj.users_collection):
        c.objects.unlink(obj)
    coll.objects.link(obj)
    return obj

hero = collection("CHARACTER - HERO BOY V2 DETAILS")
town = collection("TOWN - V2 ARCHITECTURE")
details = collection("PARK - V2 DETAILS")

# Materials
hair = mat("V2 - chestnut hair", (0.19, 0.055, 0.035), 0.48)
hair_hi = mat("V2 - hair highlights", (0.34, 0.105, 0.065), 0.42)
teal = mat("V2 - jacket stitching", (0.025, 0.20, 0.21))
teal_light = mat("V2 - jacket highlights", (0.08, 0.49, 0.48))
gold = mat("V2 - brushed gold", (0.95, 0.54, 0.12), 0.28, 0.65)
dark = mat("V2 - dark details", (0.025, 0.055, 0.065))
glass = mat("V2 - window glass", (0.12, 0.43, 0.58), 0.23)
window_frame = mat("V2 - window frames", (0.88, 0.77, 0.59))
cream = mat("V2 - building cream", (0.93, 0.68, 0.43))
coral = mat("V2 - building coral", (0.72, 0.22, 0.19))
green = mat("V2 - rooftop green", (0.14, 0.32, 0.16))
wood = mat("V2 - wood detail", (0.34, 0.15, 0.065))
grass = mat("V2 - lush grass", (0.10, 0.36, 0.10))
pink = mat("V2 - flowers pink", (0.96, 0.18, 0.32))
yellow = mat("V2 - flowers yellow", (1.0, 0.70, 0.12))

# -------------------------------------------------
# CHARACTER DETAIL
# -------------------------------------------------

# Swept hair locks: elongated forms with varied angles,
# designed to create a connected hairstyle rather than spheres.
hair_locks = [
    (-0.43, -0.35, 4.02, 0.27, 0.25, 0.17, -0.35),
    (-0.20, -0.40, 4.10, 0.29, 0.26, 0.19, -0.18),
    ( 0.08, -0.40, 4.12, 0.30, 0.27, 0.18,  0.10),
    ( 0.35, -0.35, 4.04, 0.28, 0.25, 0.17,  0.32),
    ( 0.51, -0.24, 3.96, 0.20, 0.25, 0.15,  0.48),
    (-0.52, -0.20, 3.94, 0.19, 0.24, 0.15, -0.48),
]

for i, (x,y,z,sx,sy,sz,angle) in enumerate(hair_locks):
    o = sphere(
        "V2 swept hair lock %02d" % i,
        (x,y,z),
        (sx,sy,sz),
        hair_hi if i in (1,3) else hair
    )
    o.rotation_euler[1] = angle
    organize(o, hero)

# Sideburns
for x in (-0.53, 0.53):
    o = cube("V2 hair sideburn", (x,-0.25,3.72),
             (0.16,0.26,0.35), hair, 0.07)
    organize(o, hero)

# Jacket front details: zipper, piping, pockets and buttons.
o = cube("V2 jacket centre zipper", (0,-0.373,2.16),
         (0.035,0.025,0.87), gold, 0.012)
organize(o, hero)

for x in (-0.39, 0.39):
    o = cube("V2 jacket pocket", (x,-0.389,1.95),
             (0.28,0.035,0.25), teal, 0.025)
    organize(o, hero)

    o = cube("V2 jacket pocket flap", (x,-0.415,2.09),
             (0.31,0.035,0.07), teal_light, 0.018)
    organize(o, hero)

# Stitching along lapels and cuffs.
for x in (-0.17, 0.17):
    o = cube("V2 lapel seam", (x,-0.402,2.45),
             (0.025,0.025,0.43), teal_light, 0.01)
    o.rotation_euler[1] = -0.20 if x < 0 else 0.20
    organize(o, hero)

# Gold jacket buttons
for z in (2.37, 2.14, 1.91):
    o = sphere("V2 jacket button", (0.12,-0.405,z),
               (0.035,0.025,0.035), gold)
    organize(o, hero)

# Neckline detail
o = cube("V2 collar", (0,-0.31,2.70),
         (0.56,0.12,0.12), teal_light, 0.035)
organize(o, hero)

# Goggle side rivets
for x in (-0.59, 0.59):
    o = sphere("V2 goggle rivet", (x,-0.12,3.84),
               (0.045,0.045,0.045), gold)
    organize(o, hero)

# -------------------------------------------------
# ARCHITECTURE DETAIL
# -------------------------------------------------

# Add balcony-like details to the existing background buildings.
for bx, facade_y, width in [
    (-5.0,4.33,2.0), (-2.8,4.33,2.0),
    (2.8,4.33,2.0), (5.0,4.33,2.0)
]:
    for row in (1.6, 3.0, 4.4):
        for col in (-0.55, 0.55):
            x = bx + col
            # Window sill
            o = cube("V2 architectural window sill",
                     (x,facade_y-0.04,row-0.34),
                     (0.53,0.11,0.07), window_frame)
            organize(o,town)

            # Vertical window divider
            o = cube("V2 window mullion",
                     (x,facade_y-0.055,row),
                     (0.035,0.045,0.57), window_frame)
            organize(o,town)

# Roof cornices
for bx in (-5.0,-2.8,2.8,5.0):
    o = cube("V2 roof cornice",(bx,4.30,6.0),
             (2.18,0.12,0.12),green)
    organize(o,town)

# Distant skyline: fills the empty sky with a layered town silhouette.
skyline_colors = [coral, cream, green]
for i in range(9):
    x = -10 + i*2.5
    height = random.uniform(5.5,9.0)
    width = random.uniform(1.5,2.1)
    y = 11.0
    o = cube("V2 distant skyline building",
             (x,y,height/2),
             (width,1.0,height),
             skyline_colors[i%3],0.06)
    organize(o,town)

    # A few distant windows
    for z in (1.1,2.5,3.9,5.3):
        if z < height-0.4:
            o = cube("V2 distant window",
                     (x,y-0.53,z),
                     (0.28,0.035,0.42),glass,0.015)
            organize(o,town)

# Streetlights on either side of the park.
for x in (-5.5,5.5):
    o = cylinder("V2 streetlight pole",(x,0.0,1.6),
                 0.07,3.2,dark)
    organize(o,town)
    o = cube("V2 streetlight arm",(x+0.25,0,3.12),
             (0.55,0.08,0.08),dark)
    organize(o,town)
    o = sphere("V2 streetlight lamp",(x+0.48,0,3.05),
               (0.15,0.15,0.12),gold)
    organize(o,town)

# -------------------------------------------------
# PARK DETAIL
# -------------------------------------------------

# Flower clusters around path edges.
for i in range(110):
    x = random.uniform(-6.5,6.5)
    y = random.uniform(-5.5,3.5)

    if abs(x) < 1.65 and y < 0.0:
        continue

    flower_mat = pink if i%2 else yellow
    o = sphere("V2 flower cluster",
               (x,y,0.12),
               (0.075,0.075,0.07),flower_mat)
    organize(o,details)

# Additional tree foliage behind the character.
for x,y in [(-5.1,2.0),(5.0,2.3)]:
    for dx,dz in [(-0.35,0),(0.3,0.1),(0,0.45)]:
        o = sphere("V2 tree foliage",
                   (x+dx,y,3.0+dz),
                   (0.75,0.7,0.85),grass)
        organize(o,details)

# -------------------------------------------------
# CAMERA AND LIGHTING
# -------------------------------------------------

camera = scene.camera
camera.location = (3.0,-10.7,4.55)
target = Vector((0.0,0.5,2.25))
camera.rotation_euler = (
    target-Vector(camera.location)
).to_track_quat("-Z","Y").to_euler()
camera.data.lens = 54

# Warm cinematic key light
def area_light(name, location, energy, color, size, target):
    bpy.ops.object.light_add(type="AREA",location=location)
    light = bpy.context.object
    light.name = name
    light.data.energy = energy
    light.data.color = color
    light.data.shape = "DISK"
    light.data.size = size
    light.rotation_euler = (
        Vector(target)-light.location
    ).to_track_quat("-Z","Y").to_euler()
    return light

area_light("V2 warm sunset key",(-4,-5,8),1450,
           (1.0,0.70,0.48),5.0,(0,0,2.5))
area_light("V2 cool fill",(4,-4,5),650,
           (0.55,0.78,1.0),4.0,(0,0,2.4))
area_light("V2 golden rim",(1,4,7),1700,
           (1.0,0.45,0.22),3.5,(0,0,2.5))

# World colour
world = scene.world
world.use_nodes = True
world.node_tree.nodes["Background"].inputs["Color"].default_value = (
    0.34,0.22,0.28,1
)
world.node_tree.nodes["Background"].inputs["Strength"].default_value = 0.55

# Render quality
scene.render.engine = "BLENDER_EEVEE"
scene.render.resolution_x = 720
scene.render.resolution_y = 1280
scene.render.resolution_percentage = 100

if hasattr(scene,"eevee"):
    if hasattr(scene.eevee,"taa_render_samples"):
        scene.eevee.taa_render_samples = 128

scene.view_settings.view_transform = "AgX"
scene.render.image_settings.file_format = "PNG"
scene.render.image_settings.color_mode = "RGBA"
scene.render.image_settings.compression = 10

scene.render.filepath = ROOT + "/renders/hero_boy_v2.png"

# Enable contact shadows where supported.
for obj in scene.objects:
    if obj.type == "LIGHT" and hasattr(obj.data,"use_shadow"):
        obj.data.use_shadow = True

# Save and render.
bpy.ops.wm.save_as_mainfile(
    filepath=ROOT + "/scenes/hero_boy_studio_v2.blend"
)

bpy.ops.render.render(write_still=True)

print("======================================")
print("HOME AI STORY STUDIO - HERO BOY V2")
print("======================================")
print("Scene:",ROOT+"/scenes/hero_boy_studio_v2.blend")
print("Preview:",ROOT+"/renders/hero_boy_v2.png")
print("Enhancements complete.")
