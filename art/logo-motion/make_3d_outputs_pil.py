"""AH-188: the animated WebP and the still of variant C from make_3d.py's frames (Pillow).

    python make_3d_outputs_pil.py <frames_dir> <out_dir>

  mozok_spin_3d.webp   animated WebP, 320 px, 30 fps, loop (transparent)
  mozok_3d_still.png   the first frame, 512 px (the static logo in 3D: an installer page, the video's poster)
"""
import os
import sys

from PIL import Image

SRC, OUT = sys.argv[1], sys.argv[2]
os.makedirs(OUT, exist_ok=True)
files = sorted(f for f in os.listdir(SRC) if f.startswith("f_") and f.endswith(".png"))
fr = [Image.open(os.path.join(SRC, f)).convert("RGBA") for f in files]
fr[0].save(os.path.join(OUT, "mozok_3d_still.png"), optimize=True)
sm = [f.resize((320, 320), Image.LANCZOS) for f in fr]
sm[0].save(os.path.join(OUT, "mozok_spin_3d.webp"), save_all=True, append_images=sm[1:], duration=33, loop=0, quality=80, method=6)
for n in ("mozok_3d_still.png", "mozok_spin_3d.webp"):
    print(n, os.path.getsize(os.path.join(OUT, n)))
