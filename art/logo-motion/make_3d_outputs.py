"""AH-188: the installer's outputs of variant C from make_3d.py's PNG frames.

    blender -b -P make_3d_outputs.py -- <frames_dir> <out_dir> [<name>.webm]

Writes into <out_dir>:
  mozok_spin_3d.webm      VP9 with alpha, 512 px, 30 fps, 4 s loop (WebView2 plays it transparent)
(the animated WebP and the still: make_3d_outputs_pil.py, plain Python with Pillow)
"""
import os
import sys

import bpy

A = sys.argv[sys.argv.index("--") + 1:]
SRC, OUT = os.path.abspath(A[0]), os.path.abspath(A[1])
NAME = A[2] if len(A) > 2 else "mozok_spin_3d.webm"          # (the other 3D loops: mozok_domino_3d.webm, ...)
os.makedirs(OUT, exist_ok=True)
files = sorted(f for f in os.listdir(SRC) if f.startswith("f_") and f.endswith(".png"))

sc = bpy.context.scene
sc.render.resolution_x = sc.render.resolution_y = 512
sc.render.fps = 30
sc.frame_start, sc.frame_end = 1, len(files)
sc.render.film_transparent = True
sc.view_settings.view_transform = "Standard"
sc.sequence_editor_create()
st = sc.sequence_editor.strips.new_image("frames", os.path.join(SRC, files[0]), 1, 1) if hasattr(sc.sequence_editor, "strips") \
    else sc.sequence_editor.sequences.new_image("frames", os.path.join(SRC, files[0]), 1, 1)
for f in files[1:]:
    st.elements.append(f)
st.frame_final_duration = len(files)
st.blend_type = "ALPHA_OVER"
sc.render.use_sequencer = True
ims = sc.render.image_settings
try:
    ims.media_type = "VIDEO"
except Exception:
    pass
ims.file_format = "FFMPEG"
sc.render.ffmpeg.format = "WEBM"
sc.render.ffmpeg.codec = "WEBM"
ims.color_mode = "RGBA"
sc.render.ffmpeg.constant_rate_factor = "HIGH"
sc.render.filepath = os.path.join(OUT, NAME)
sc.render.use_file_extension = False
bpy.ops.render.render(animation=True)
print("webm", os.path.getsize(sc.render.filepath))

