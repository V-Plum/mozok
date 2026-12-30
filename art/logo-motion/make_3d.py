"""AH-188 variant C: the Mozok mark in 3D (Blender 5.2, Eevee).

    blender -b -P make_3d.py -- <frames_dir> [--res 512] [--frames 120]

The mark's geometry (../icon/mozok.svg) extruded into bevelled glossy tiles. The loop (4 s at 30 fps):
the mark faces us (frame 1 = the static logo), turns a full turn about its vertical axis while the
three modules float apart in depth and the core lights up, and comes back flat to the logo. Frames
are PNG with a transparent background - keep them outside C:\\AIHome (they are rebuilt from this
script); make_preview.py turns them into the small animated preview.
"""
import math
import os
import sys

import bpy
import bmesh
from mathutils import Vector

A = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
OUT = os.path.abspath(A[0]) if A else os.path.abspath("frames_3d")
RES = int(A[A.index("--res") + 1]) if "--res" in A else 512
NF = int(A[A.index("--frames") + 1]) if "--frames" in A else 120
os.makedirs(OUT, exist_ok=True)

SEG = [("#6CB6F8", [(237.9, 40.4), (60.3, 143.0), (60.3, 348.1), (158.1, 291.6), (158.1, 199.5), (237.9, 153.4)]),
       ("#4A90E2", [(451.7, 348.1), (451.7, 143.0), (274.1, 40.4), (274.1, 153.4), (353.9, 199.5), (353.9, 291.6)]),
       ("#68B4F8", [(78.4, 379.4), (256.0, 482.0), (433.6, 379.4), (335.8, 322.9), (256.0, 369.0), (176.2, 322.9)])]
CORE = ("#5FC998", [(256.0, 180.3), (190.4, 218.1), (190.4, 293.9), (256.0, 331.7), (321.6, 293.9), (321.6, 218.1)])
S = 1 / 100.0                                       # 512 svg units -> 5.12 m


def lin(hexc):
    c = [int(hexc[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    return tuple(x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in c)


bpy.ops.wm.read_factory_settings(use_empty=True)
SC = bpy.context.scene
SC.render.engine = "BLENDER_EEVEE"
SC.render.film_transparent = True
SC.render.resolution_x = SC.render.resolution_y = RES
SC.view_settings.view_transform = "Standard"
SC.render.image_settings.file_format = "PNG"
SC.render.image_settings.color_mode = "RGBA"
SC.frame_start, SC.frame_end = 1, NF
SC.render.fps = 30
try:
    SC.eevee.taa_render_samples = 32
except Exception:
    pass
W = bpy.data.worlds.new("w")
SC.world = W
W.use_nodes = True
W.node_tree.nodes["Background"].inputs[0].default_value = (0.75, 0.80, 0.88, 1)
W.node_tree.nodes["Background"].inputs[1].default_value = 0.35
for rot, e in (((50, 0, -35), 2.6), ((-60, 0, 160), 1.2)):
    l = bpy.data.lights.new("sun", "SUN")
    l.energy = e
    o = bpy.data.objects.new("sun", l)
    SC.collection.objects.link(o)
    o.rotation_euler = [math.radians(a) for a in rot]

cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
SC.collection.objects.link(cam)
SC.camera = cam
cam.data.type = "ORTHO"
cam.data.ortho_scale = 5.9
cam.location = (0, -20, 0)
cam.rotation_euler = (math.radians(90), 0, 0)


def material(name, hexc, emit=0.0):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    b = m.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = (*lin(hexc), 1)
    b.inputs["Roughness"].default_value = 0.28
    b.inputs["Coat Weight"].default_value = 0.6
    b.inputs["Coat Roughness"].default_value = 0.08
    b.inputs["Emission Color"].default_value = (*lin(hexc), 1)
    b.inputs["Emission Strength"].default_value = emit
    return m


def tile(name, poly, depth, mat):
    """The polygon (svg coords, y down) as a bevelled prism in the x-z plane, centred on the mark's centre."""
    bm = bmesh.new()
    vs = [bm.verts.new(((x - 256) * S, 0.0, (256 - y) * S)) for x, y in poly]
    f = bm.faces.new(vs)
    if f.normal.y > 0:
        f.normal_flip()
    ext = bmesh.ops.extrude_face_region(bm, geom=[f])
    for v in [e for e in ext["geom"] if isinstance(e, bmesh.types.BMVert)]:
        v.co.y += depth
    for v in bm.verts:
        v.co.y -= depth / 2
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    me.materials.append(mat)
    o = bpy.data.objects.new(name, me)
    SC.collection.objects.link(o)
    bv = o.modifiers.new("bevel", "BEVEL")
    bv.width = 0.07
    bv.segments = 4
    bv.limit_method = "ANGLE"
    o.modifiers.new("wn", "WEIGHTED_NORMAL")
    for p in me.polygons:
        p.use_smooth = True
    return o


root = bpy.data.objects.new("mark", None)
SC.collection.objects.link(root)
mods = []
for i, (c, p) in enumerate(SEG):
    o = tile("module_%d" % i, p, 0.55, material("m%d" % i, c))
    o.parent = root
    mods.append(o)
core_mat = material("core", CORE[0])
core = tile("core", CORE[1], 0.75, core_mat)
core.parent = root


def ease(t):
    t = max(0.0, min(1.0, t))
    return t * t * (3 - 2 * t)


# keyframes, frame by frame (exact, the loop closes on the static logo)
emit = core_mat.node_tree.nodes["Principled BSDF"].inputs["Emission Strength"]
for f in range(1, NF + 1):
    t = (f - 1) / NF                                    # 0 .. <1: frame NF+1 would be frame 1 again
    spin = ease((t - 0.10) / 0.75)                      # still, a full turn, still
    tilt = 0.32 * math.sin(math.pi * spin)            # (leans towards us mid-turn: never a thin edge)
    root.rotation_euler = (tilt, 0.0, 2 * math.pi * spin)
    root.keyframe_insert("rotation_euler", frame=f)
    apart = math.sin(math.pi * ease((t - 0.10) / 0.75)) # 0 -> 1 -> 0 over the turn
    for i, o in enumerate(mods):
        cx = sum(x for x, _ in SEG[i][1]) / 6 - 256
        cy = 256 - sum(y for _, y in SEG[i][1]) / 6
        lag = math.sin(math.pi * ease((t - 0.10 - 0.04 * i) / 0.75))
        o.location = (cx * S * 0.22 * lag, (-0.6 + 0.6 * i) * lag, cy * S * 0.22 * lag)
        o.keyframe_insert("location", frame=f)
    emit.default_value = 0.7 * apart
    emit.keyframe_insert("default_value", frame=f)
for o in [root, core] + mods:
    if o.animation_data and o.animation_data.action:
        try:
            for fc in o.animation_data.action.fcurves:
                for k in fc.keyframe_points:
                    k.interpolation = "LINEAR"
        except Exception:
            pass

SC.render.filepath = os.path.join(OUT, "f_")
bpy.ops.render.render(animation=True)
print("frames", OUT, NF)
