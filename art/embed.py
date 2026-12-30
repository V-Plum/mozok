"""Prepare the animated marks for the app and the installer (AH-188).

    python art/embed.py [frames_dir]

  * app/src/lib/assets/mozok_{orbit,pulse}.svg - inline copies: their <style> must not touch the rest of the page
  * app/static/mozok_spin_3d.webm, mozok_3d_still.png
  * app/src-tauri/installer/frames/NN.bmp - the 3D turn for the first installer page (needs the rendered PNG
    frames, see logo-motion/README.md); same background and place as installer/sidebar.bmp
"""
import pathlib
import re
import shutil
import sys
from PIL import Image

here = pathlib.Path(__file__).parent
src, app = here / "logo-motion", here.parent / "app"
assets = app / "src" / "lib" / "assets"

orbit = (src / "final" / "mozok_orbit.svg").read_text(encoding="utf-8")
(assets / "mozok_orbit.svg").write_text(re.sub(r"<style>.*?</style>", "", orbit, flags=re.S), encoding="utf-8")

svg = (src / "pulse.svg").read_text(encoding="utf-8")
css = re.search(r"<style>(.*?)</style>", svg, re.S).group(1)
css = css[:css.index("@media")]                                       # паузу робить застосунок (Mark.svelte)
css = re.sub(r"@keyframes (\w+)", r"@keyframes mozok-\1", css)
css = re.sub(r"animation:(\w+)", r"animation:mozok-\1", css)
css = re.sub(r"#(\w+)\{", r".mozok-mark #\1{", css).replace(".m,.k{", ".mozok-mark .m,.mozok-mark .k{")
(assets / "mozok_pulse.svg").write_text(re.sub(r"<style>.*?</style>", lambda _: f"<style>{css}</style>", svg, flags=re.S), encoding="utf-8")

for n in ("mozok_spin_3d.webm", "mozok_3d_still.png"):
    shutil.copyfile(src / "final" / n, app / "static" / n)

if len(sys.argv) > 1:
    from installer import MARK_AT, MARK_H, backdrop
    pngs = sorted(pathlib.Path(sys.argv[1]).glob("*.png"))[::2]       # 120 кадрів по 30 fps → 60 по 15
    first = Image.open(pngs[0]).convert("RGBA").getbbox()
    k = MARK_H / (first[3] - first[1])
    cx, cy = (first[0] + first[2]) / 2 * k, (first[1] + first[3]) / 2 * k
    out = app / "src-tauri" / "installer" / "frames"
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    for i, p in enumerate(pngs):
        f = Image.open(p).convert("RGBA")
        f = f.resize((round(f.width * k), round(f.height * k)), Image.LANCZOS)
        img = backdrop()
        layer = Image.new("RGBA", img.size)
        layer.paste(f, (round(MARK_AT[0] - cx), round(MARK_AT[1] - cy)))
        img.alpha_composite(layer)
        img.convert("RGB").save(out / f"{i:02d}.bmp")
    print(len(pngs), "frames")
