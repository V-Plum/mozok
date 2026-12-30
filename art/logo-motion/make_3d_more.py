"""AH-188 (more, owner 30.12): two more 3D loops of the Mozok mark (Blender 5.2, Eevee), the same
tiles, materials and light as make_3d.py; frame 1 and the frame after the last = the static mark.

    blender -b -P make_3d_more.py -- <frames_dir> --variant domino|assemble|colorwave [--res 512] [--frames 120]

domino   - «доміно»: the modules flip over one after another about their own axes of symmetry
           (each lifts towards us while it turns, showing the tile's thickness), then the core
           flips; the mark leans a little so the depth reads.
assemble - «збирання»: the modules tumble away from the core into the space around it, hang for a
           moment, then fly back one by one and click into place; the core glows at each click.
colorwave - «хвиля кольору» (owner 30.12: colour, not only motion): the core lights up and its green
           washes over the modules one after another as they rise towards us, then ebbs back.
"""
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
_src = open(os.path.join(HERE, "make_3d.py"), encoding="utf-8").read()
exec(compile(_src[:_src.index("# keyframes, frame by frame")], os.path.join(HERE, "make_3d.py"), "exec"))
from mathutils import Matrix, Quaternion  # noqa: E402

VAR = A[A.index("--variant") + 1] if "--variant" in A else "domino"
WAVE = ["#74D7AA", "#4BB384", "#6FD4A6"]              # colorwave: the core's greens, the modules' shading kept
emit = core_mat.node_tree.nodes["Principled BSDF"].inputs["Emission Strength"]
parts = mods + [core]
cent = []
for i, o in enumerate(parts):
    poly = SEG[i][1] if i < 3 else CORE[1]
    cx = sum(x for x, _ in poly) / 6 - 256
    cz = 256 - sum(y for _, y in poly) / 6
    cent.append(Vector((cx * S, 0.0, cz * S)))
for o in parts + [root]:
    o.rotation_mode = "QUATERNION"


def place(o, M):
    o.matrix_basis = M
    o.keyframe_insert("location", frame=F)
    o.keyframe_insert("rotation_quaternion", frame=F)


def about(c, q, lift=Vector()):
    """A turn q about the point c, then moved by lift."""
    return Matrix.Translation(c + lift) @ q.to_matrix().to_4x4() @ Matrix.Translation(-c)


def bump(x):
    return math.sin(math.pi * max(0.0, min(1.0, x)))


for F in range(1, NF + 1):
    t = (F - 1) / NF
    if VAR == "domino":
        lean = 0.20 * bump((t - 0.05) / 0.85)
        place(root, Quaternion((1, 0, 0), lean).to_matrix().to_4x4() @ Matrix.Identity(4))
        glow = 0.0
        for i, o in enumerate(parts):
            t0, d = 0.08 + 0.17 * i, (0.24 if i < 3 else 0.28)
            u = ease((t - t0) / d)
            if i < 3:
                axis = cent[i].normalized()                  # the radial axis: the module's axis of symmetry
            else:
                axis = Vector((0, 0, 1))                     # the core turns about the vertical
            q = Quaternion(axis, math.pi * u)
            lift = Vector((0, -0.9 * bump(u), 0))            # towards the camera while it turns
            place(o, about(cent[i], q, lift))
            if i == 3:
                glow = bump(u)
        emit.default_value = 0.8 * glow
    elif VAR == "colorwave":
        place(root, Quaternion((1, 0, 0), 0.22 * bump((t - 0.05) / 0.9)).to_matrix().to_4x4())
        g = bump((t - 0.08) / 0.26)                        # the core lights up first
        emit.default_value = 1.1 * g
        for i, o in enumerate(mods):
            u = bump((t - (0.22 + 0.14 * i)) / 0.40)        # then the colour washes over each module in turn
            base, wave = Vector(lin(SEG[i][0])), Vector(lin(WAVE[i]))
            col = base.lerp(wave, u)
            bs = o.data.materials[0].node_tree.nodes["Principled BSDF"]
            bs.inputs["Base Color"].default_value = (*col, 1)
            bs.inputs["Base Color"].keyframe_insert("default_value", frame=F)
            bs.inputs["Emission Color"].default_value = (*col, 1)
            bs.inputs["Emission Color"].keyframe_insert("default_value", frame=F)
            bs.inputs["Emission Strength"].default_value = 0.45 * u
            bs.inputs["Emission Strength"].keyframe_insert("default_value", frame=F)
            place(o, Matrix.Translation(cent[i].normalized() * 0.10 * u + Vector((0, -0.5 * u, 0))))
        place(core, Matrix.Translation(Vector((0, -0.3 * g, 0))))
    else:  # assemble
        place(root, Quaternion((0, 0, 1), 0.35 * bump((t - 0.05) / 0.9)).to_matrix().to_4x4())
        glow = 0.0
        for i, o in enumerate(mods):
            out = ease((t - 0.08) / 0.22)                    # away: 0.08 .. 0.30
            back = ease((t - (0.46 + 0.10 * i)) / 0.16)       # back one by one: 0.46.. 0.82
            k = out * (1.0 - back)
            d = cent[i].normalized()
            pos = d * 1.05 * k + Vector((0, (-1.2 + 1.2 * i) * k, 0))
            # overshoot at the click: a small push in and out
            settle = t - (0.62 + 0.10 * i)
            if 0 <= settle < 0.08:
                pos += -d * 0.12 * math.sin(math.pi * settle / 0.08)
                glow = max(glow, math.sin(math.pi * settle / 0.08))
            spin = Quaternion(Vector((d.z, 0.6, -d.x)).normalized(), 2 * math.pi * k * (0.6 + 0.15 * i))
            place(o, about(cent[i], spin, pos))
        place(core, Matrix.Identity(4))
        emit.default_value = 0.9 * glow
    emit.keyframe_insert("default_value", frame=F)

SC.render.filepath = os.path.join(OUT, "f_")
bpy.ops.render.render(animation=True)
print("frames", VAR, OUT, NF)
