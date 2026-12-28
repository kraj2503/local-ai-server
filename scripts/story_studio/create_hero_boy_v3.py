import bpy, math, random
from mathutils import Vector

ROOT = "/home/raj/homeai-story-studio"
random.seed(73)

# Completely independent V3 scene. Never loads V1 or V2.
bpy.ops.object.select_all(action="SELECT")
bpy.ops.object.delete(use_global=False)
for datablocks in (bpy.data.meshes, bpy.data.curves, bpy.data.materials, bpy.data.cameras, bpy.data.lights):
    pass

def mat(name, color, rough=0.55, metallic=0.0):
    m = bpy.data.materials.new(name)
    m.diffuse_color = (*color, 1)
    m.use_nodes = True
    p = m.node_tree.nodes.get("Principled BSDF")
    p.inputs["Base Color"].default_value = (*color, 1)
    p.inputs["Roughness"].default_value = rough
    p.inputs["Metallic"].default_value = metallic
    return m

SKIN = mat("V3 | warm porcelain skin", (0.88, 0.62, 0.49))

HAIR = mat("V3 | deep chestnut", (0.12, 0.035, 0.022), 0.42)
HAIR2 = mat("V3 | chestnut highlights", (0.25, 0.075, 0.042), 0.4)
HAIR3 = mat("V3 | warm hair accents", (0.38, 0.12, 0.065), 0.4)
TEAL = mat("V3 | jacket teal", (0.018, 0.30, 0.31), 0.72)
TEAL2 = mat("V3 | jacket raised panels", (0.045, 0.43, 0.43), 0.65)
DARKTEAL = mat("V3 | jacket piping", (0.008, 0.12, 0.15))
SHIRT = mat("V3 | shirt", (0.91, 0.82, 0.70))
PANTS = mat("V3 | trousers", (0.075, 0.13, 0.27))
SHOE = mat("V3 | shoes", (0.035, 0.045, 0.06))
WHITE = mat("V3 | eye whites", (1.0, 0.94, 0.84), 0.25)
IRIS = mat("V3 | dark irises", (0.16, 0.10, 0.075), 0.25)
BLACK = mat("V3 | pupils", (0.018, 0.012, 0.018), 0.2)
CYAN = mat("V3 | goggle glass", (0.08, 0.72, 0.82), 0.18, 0.18)
GOLD = mat("V3 | brushed brass", (0.86, 0.48, 0.10), 0.28, 0.65)
GROUND = mat("V3 | park grass", (0.09, 0.27, 0.10))
PATH = mat("V3 | warm stone path", (0.42, 0.39, 0.32))
CORAL = mat("V3 | coral building", (0.72, 0.25, 0.20))
OCHRE = mat("V3 | ochre building", (0.87, 0.57, 0.27))
CREAM = mat("V3 | cream building", (0.86, 0.73, 0.56))
GLASS = mat("V3 | blue window glass", (0.12, 0.40, 0.54), 0.25)
FRAME = mat("V3 | window frames", (0.95, 0.78, 0.53))
LEAF = mat("V3 | foliage", (0.10, 0.34, 0.12))
FLOWER = mat("V3 | flower pink", (0.95, 0.18, 0.34))

def bevel_cube(name, loc, dims, material, bevel=0.08, segments=5):
    bpy.ops.mesh.primitive_cube_add(size=1, location=loc)
    o = bpy.context.object
    o.name = name
    o.dimensions = dims
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    o.data.materials.append(material)
    if bevel:
        b=o.modifiers.new("Hand-softened silhouette","BEVEL")
        b.width=bevel; b.segments=segments
        o.modifiers.new("Corner normals","WEIGHTED_NORMAL")
    return o

def uv(name, loc, scale, material, seg=32, rings=20):
    bpy.ops.mesh.primitive_uv_sphere_add(segments=seg, ring_count=rings, location=loc)
    o=bpy.context.object; o.name=name; o.scale=scale; o.data.materials.append(material)
    bpy.ops.object.shade_smooth()
    return o

def tapered_lock(name, start, end, radius, material, sides=8):
    # Custom tapered curved-ish hair clump built from a mesh, not a sphere.
    a=Vector(start); b=Vector(end)
    axis=(b-a).normalized()
    ref=Vector((0,1,0))
    if abs(axis.dot(ref)) > 0.92: ref=Vector((1,0,0))
    u=axis.cross(ref).normalized(); v=axis.cross(u).normalized()
    verts=[]; faces=[]
    for t, r in ((0.0, radius*0.68),(0.45,radius),(0.82,radius*0.72),(1.0,0.025)):
        center=a.lerp(b,t)
        for j in range(sides):
            ang=2*math.pi*j/sides
            p=center + r*(math.cos(ang)*u + math.sin(ang)*v)
            verts.append(tuple(p))
    for ring in range(3):
        for j in range(sides):
            a0=ring*sides+j; a1=ring*sides+(j+1)%sides
            faces.append((a0,a1,a1+sides,a0+sides))
    faces.append(tuple(range(3*sides,4*sides)))
    mesh=bpy.data.meshes.new(name+"Mesh"); mesh.from_pydata(verts,[],faces); mesh.materials.append(material)
    obj=bpy.data.objects.new(name,mesh); bpy.context.collection.objects.link(obj)
    for p in mesh.polygons:p.use_smooth=True
    bevel=obj.modifiers.new("Soft hair edges","BEVEL"); bevel.width=0.025; bevel.segments=3
    obj.modifiers.new("Hair normals","WEIGHTED_NORMAL")
    return obj

# Character: approximately 4.3 units tall, facing camera (-Y).
# Legs and shoes
for x, side in [(-0.255,"L"),(0.255,"R")]:
    bevel_cube("V3 "+side+" trouser leg",(x,0,0.82),(0.47,0.52,1.12),PANTS,0.09)
    bevel_cube("V3 "+side+" shoe",(x,-0.09,0.19),(0.52,0.76,0.32),SHOE,0.09)

# Torso: shaped silhouette with distinct shirt and jacket.
bevel_cube("V3 inner shirt",(0,0,2.03),(0.92,0.49,1.22),SHIRT,0.10)
bevel_cube("V3 jacket body",(0,-0.015,2.08),(1.34,0.60,1.30),TEAL,0.13)
# Jacket side panels and hem
for x in (-0.48,0.48):
    bevel_cube("V3 jacket side panel",(x,-0.326,2.08),(0.28,0.055,1.15),TEAL2,0.045)
bevel_cube("V3 jacket hem",(0,-0.34,1.49),(1.25,0.07,0.12),DARKTEAL,0.035)

# Distinct diagonal lapels as custom rotated panels.
for x, angle in [(-0.22,-0.23),(0.22,0.23)]:
    p=bevel_cube("V3 sculpted lapel",(x,-0.365,2.43),(0.25,0.075,0.66),TEAL2,0.055)
    p.rotation_euler[1]=angle
# Collar
for x, angle in [(-0.20,-0.18),(0.20,0.18)]:
    p=bevel_cube("V3 raised collar",(x,-0.30,2.69),(0.31,0.16,0.20),TEAL2,0.06)
    p.rotation_euler[1]=angle
# Zipper and pockets
bevel_cube("V3 zipper",(0,-0.385,2.03),(0.025,0.025,0.82),GOLD,0.01)
for x in (-0.43,0.43):
    bevel_cube("V3 pocket",(x,-0.385,1.91),(0.29,0.065,0.27),TEAL,0.045)
    bevel_cube("V3 pocket flap",(x,-0.425,2.06),(0.32,0.055,0.075),TEAL2,0.025)

# Sleeves, cuffs and hands
for x, side, angle in [(-0.88,"L",-0.09),(0.88,"R",0.09)]:
    sleeve=bevel_cube("V3 "+side+" tailored sleeve",(x,0,2.05),(0.48,0.56,1.08),TEAL2,0.13)
    sleeve.rotation_euler[1]=angle
    bevel_cube("V3 "+side+" cuff",(x,-0.015,1.53),(0.49,0.58,0.13),DARKTEAL,0.045)
    bevel_cube("V3 "+side+" hand",(x,-0.015,1.30),(0.39,0.43,0.34),SKIN,0.09)

# Neck and custom head silhouette
bevel_cube("V3 neck",(0,0,2.78),(0.40,0.39,0.32),SKIN,0.07)
head=bevel_cube("V3 custom head",(0,-0.015,3.38),(1.22,0.88,1.04),SKIN,0.19,8)
# Ears
for x in (-0.64,0.64):
    uv("V3 ear",(x,-0.005,3.38),(0.16,0.19,0.22),SKIN)

# Facial geometry placed on front surface.
for x in (-0.255,0.255):
    uv("V3 eye socket",(x,-0.466,3.45),(0.145,0.052,0.17),SHIRT)
    uv("V3 eye white",(x,-0.505,3.45),(0.105,0.045,0.13),WHITE)
    uv("V3 iris",(x,-0.542,3.445),(0.060,0.025,0.079),IRIS)
    uv("V3 pupil",(x,-0.561,3.445),(0.031,0.015,0.047),BLACK)
    uv("V3 eye sparkle",(x-0.018,-0.575,3.48),(0.018,0.012,0.021),WHITE)
    brow=bevel_cube("V3 expressive brow",(x,-0.50,3.69),(0.23,0.065,0.055),HAIR,0.025)
    brow.rotation_euler[1]=(-0.08 if x<0 else 0.08)
uv("V3 nose",(0,-0.51,3.29),(0.075,0.065,0.08),SKIN)
bevel_cube("V3 small mouth",(0,-0.506,3.13),(0.17,0.035,0.045),BLACK,0.018)

# Sculpted hairstyle: cap plus tapered locks swept sideways and backward.
uv("V3 hair base",(0,0.025,3.91),(0.66,0.48,0.29),HAIR)
# Hairline fringe pieces sweep across forehead, with pointed ends.
fringe=[
    ((-0.55,-0.27,3.99),(-0.24,-0.52,3.83),0.15,HAIR2),
    ((-0.32,-0.30,4.08),(0.02,-0.55,3.88),0.17,HAIR3),
    ((-0.06,-0.30,4.10),(0.29,-0.52,3.88),0.17,HAIR2),
    ((0.22,-0.27,4.07),(0.53,-0.45,3.91),0.15,HAIR3),
    ((0.43,-0.16,4.00),(0.63,-0.31,3.84),0.12,HAIR),
]
for i,(a,b,r,m) in enumerate(fringe):
    tapered_lock("V3 swept fringe %02d"%i,a,b,r,m)
# Crown locks flow backwards over head; layered, pointed forms.
for i in range(7):
    x=-0.48+i*0.16
    tapered_lock("V3 crown lock %02d"%i,
       (x,0.16,4.04+0.035*math.sin(i)),
       (x+0.10,0.48,3.91+0.025*math.sin(i)),
       0.13, HAIR2 if i%2 else HAIR)
# Side locks
for x in (-0.55,0.55):
    tapered_lock("V3 temple lock",(x,-0.10,3.96),(x*1.03,-0.30,3.61),0.12,HAIR2)

# Goggles: clearly separate frames and lenses.
for x in (-0.29,0.29):
    bpy.ops.mesh.primitive_torus_add(major_radius=0.155,minor_radius=0.043,
       major_segments=40,minor_segments=12,location=(x,-0.525,3.83))
    frame=bpy.context.object; frame.name="V3 goggle frame"; frame.data.materials.append(GOLD)
    uv("V3 cyan lens",(x,-0.525,3.83),(0.132,0.035,0.132),CYAN)
bevel_cube("V3 goggle bridge",(0,-0.535,3.83),(0.15,0.065,0.055),GOLD,0.02)
for x in (-0.59,0.59):
    bevel_cube("V3 goggle side arm",(x,-0.25,3.83),(0.13,0.38,0.07),DARKTEAL,0.025)

# Pendant and wrist accents
bpy.ops.mesh.primitive_torus_add(major_radius=0.095,minor_radius=0.025,
    major_segments=32,minor_segments=10,location=(0,-0.405,2.18))
bpy.context.object.name="V3 pendant ring"; bpy.context.object.data.materials.append(GOLD)
uv("V3 pendant jewel",(0,-0.425,2.18),(0.055,0.025,0.055),GOLD)

# Environment: designed town street, more depth and architectural rhythm.
bevel_cube("V3 park base",(0,3,-0.28),(25,25,0.5),GROUND,0.0)
bevel_cube("V3 paved plaza",(0,-0.5,-0.005),(8.5,9.0,0.13),PATH,0.06)

def building(x,y,w,h,material,idx):
    bevel_cube("V3 town building %d"%idx,(x,y,h/2-0.05),(w,1.5,h),material,0.07)
    # Roof parapet
    bevel_cube("V3 roof cap %d"%idx,(x,y,h+0.03),(w+0.18,1.62,0.18),LEAF,0.045)
    cols=max(2,int(w/0.48))
    rows=max(3,int(h/1.15))
    for row in range(rows):
        z=0.75+row*1.08
        if z>h-0.35: continue
        for col in range(cols):
            wx=x-w/2+0.32+col*(w-0.64)/max(1,cols-1)
            bevel_cube("V3 framed window",(wx,y-0.765,z),(0.27,0.045,0.43),GLASS,0.025)
            # Window ledge
            bevel_cube("V3 window ledge",(wx,y-0.80,z-0.25),(0.36,0.09,0.055),FRAME,0.018)
    # Ground-floor shopfront
    bevel_cube("V3 storefront awning",(x,y-0.82,1.0),(w*0.88,0.15,0.16),GOLD,0.035)

building(-5.0,5.0,2.7,7.0,CORAL,1)
building(-2.0,5.8,2.6,8.2,OCHRE,2)
building(2.0,6.0,2.7,7.3,CREAM,3)
building(5.0,5.0,2.8,8.0,CORAL,4)

# Park bench in foreground, shifted out of character silhouette.
for x in (-1.35,1.35):
    bevel_cube("V3 bench leg",(x,1.1,0.30),(0.13,0.15,0.58),SHOE,0.035)
bevel_cube("V3 bench seat",(0,1.1,0.64),(3.0,0.55,0.17),HAIR2,0.06)
bevel_cube("V3 bench back",(0,1.36,1.04),(3.0,0.14,0.72),HAIR2,0.06)

# Trees and flowerbeds
for x,y in [(-4.3,0.9),(4.5,1.2)]:
    bpy.ops.mesh.primitive_cylinder_add(vertices=16,radius=0.17,depth=2.0,location=(x,y,1.0))
    bpy.context.object.name="V3 tree trunk"
    bpy.context.object.data.materials.append(HAIR2)
    uv("V3 leafy canopy",(x,y,2.55),(0.9,0.85,1.0),LEAF)
    uv("V3 leafy canopy highlight",(x-0.35,y-0.1,2.75),(0.52,0.55,0.58),mat("V3 foliage highlight",(0.18,0.43,0.16)))

for i in range(95):
    x=random.uniform(-6.2,6.2); y=random.uniform(-4.0,3.0)
    if abs(x)<1.2 and y<0.5: continue
    uv("V3 flower",(x,y,0.13),(0.065,0.065,0.065),FLOWER if i%2 else GOLD,16,10)

# Lighting and camera
world=bpy.data.worlds.new("V3 mauve sunset world") if not bpy.data.worlds else bpy.data.worlds[0]
scene=bpy.context.scene; scene.world=world; world.use_nodes=True
world.node_tree.nodes["Background"].inputs["Color"].default_value=(0.30,0.22,0.29,1)
world.node_tree.nodes["Background"].inputs["Strength"].default_value=0.48

def area(name,loc,energy,color,size,target):
    bpy.ops.object.light_add(type="AREA",location=loc)
    o=bpy.context.object; o.name=name; o.data.energy=energy; o.data.color=color
    o.data.shape="DISK"; o.data.size=size
    o.rotation_euler=(Vector(target)-o.location).to_track_quat("-Z","Y").to_euler()
area("V3 large warm key",(-4,-6,8),1550,(1.0,0.72,0.53),5.5,(0,0,2.4))
area("V3 cool fill",(4,-4,5),800,(0.57,0.78,1.0),4.0,(0,0,2.6))
area("V3 sunset rim",(1,4,7),1900,(1.0,0.43,0.23),3.5,(0,0,2.7))

bpy.ops.object.camera_add(location=(3.0,-10.8,4.65))
cam=bpy.context.object; cam.name="V3 cinematic portrait camera"
target=Vector((0,1.1,2.35))
cam.rotation_euler=(target-cam.location).to_track_quat("-Z","Y").to_euler()
cam.data.lens=55
scene.camera=cam

scene.render.engine="BLENDER_EEVEE"
scene.render.resolution_x=720
scene.render.resolution_y=1280
scene.render.resolution_percentage=100
scene.render.image_settings.file_format="PNG"
scene.render.image_settings.color_mode="RGBA"
scene.render.image_settings.compression=10
scene.view_settings.view_transform="AgX"
if hasattr(scene,"eevee") and hasattr(scene.eevee,"taa_render_samples"):
    scene.eevee.taa_render_samples=128
scene.render.filepath=ROOT+"/renders/hero_boy_v3.png"

# Save independent character and scene files.
bpy.ops.wm.save_as_mainfile(filepath=ROOT+"/scenes/hero_boy_studio_v3.blend")
bpy.ops.render.render(write_still=True)
print("HOME AI STORY STUDIO - HERO BOY V3 COMPLETE")
print("Scene:",ROOT+"/scenes/hero_boy_studio_v3.blend")
print("Preview:",ROOT+"/renders/hero_boy_v3.png")
