"""AH-188 (more, owner 30.12): three more vector loops of the Mozok mark, for the app to pick at
random in the same places as pulse / orbit. CSS animations only (no SMIL): the app pauses them the
way it pauses pulse.svg (element.getAnimations()), they stop under prefers-reduced-motion, every loop
starts and ends on the static mark, the background is transparent.

    python make_vector_more.py      -> shimmer.svg, flip.svg, ripple.svg (+ copies in final/)

D  shimmer - «відблиск»: a band of light sweeps across the glossy mark; the core flashes as it passes.
E  flip    - «перевертання»: the modules turn over one after another like cards, each about its own
             axis of symmetry, then the core turns over; a shade crosses each at the edge-on moment.
F  ripple  - «сигнал»: the core sends out two hexagonal waves; each module lights up as a wave
             passes it.
"""
import math
import os

HERE = os.path.dirname(os.path.abspath(__file__))
_src = open(os.path.join(HERE, "make_vector.py"), encoding="utf-8").read()
exec(_src[:_src.index("# ----------------------------------------------------------------------------------------------")])
# (SEG, CORE, C, pts, centroid, REDUCE from make_vector.py)

LIGHT = {"#6CB6F8": "#B4DCFF", "#4A90E2": "#8EC0F8", "#68B4F8": "#B0DAFF", "#5FC998": "#A8F0CC"}
SHADE = {"#6CB6F8": "#3F7FBF", "#4A90E2": "#2F639E", "#68B4F8": "#3D7DBC", "#5FC998": "#3A8F66"}


def svg(css, body, defs=""):
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="-16 -16 544 544"><style>%s%s</style>%s'
            '<g stroke-width="8" stroke-linejoin="round">%s</g></svg>' % (css, REDUCE, defs, body))


def poly(pid, col, p, cls="m"):
    return '<polygon id="%s" class="%s" points="%s" fill="%s" stroke="%s"/>' % (pid, cls, pts(p), col, col)


ALL = [(c, p) for c, p in SEG] + [CORE]


# ---------------------------------------------------------------------------------------------- D
def shimmer():
    T = 3.6
    css = [# the band: still off the mark at 0-12% and 62-100%, crossing it in between
           "@keyframes mzs-sw{0%,12%{transform:translate(-430px,0) rotate(30deg)}62%,100%{transform:translate(430px,0) rotate(30deg)}}",
           "#mzs-band{transform-box:view-box;transform-origin:256px 256px;animation:mzs-sw %.1fs cubic-bezier(.5,0,.4,1) infinite}" % T,
           "@keyframes mzs-kf{0%%,30%%,48%%,100%%{fill:%s;stroke:%s}38%%{fill:%s;stroke:%s}}" % (CORE[0], CORE[0], LIGHT[CORE[0]], LIGHT[CORE[0]]),
           "#mzs-k{animation:mzs-kf %.1fs ease-in-out infinite}" % T]
    mask = "".join('<polygon points="%s" fill="#fff" stroke="#fff"/>' % pts(p) for _, p in ALL)
    defs = ('<defs><linearGradient id="mzs-g" x1="0" x2="1" y1="0" y2="0"><stop offset="0" stop-color="#fff" stop-opacity="0"/>'
            '<stop offset=".5" stop-color="#fff" stop-opacity=".75"/><stop offset="1" stop-color="#fff" stop-opacity="0"/></linearGradient>'
            '<mask id="mzs-mask" maskUnits="userSpaceOnUse" x="-16" y="-16" width="544" height="544">'
            '<g stroke-width="8" stroke-linejoin="round">%s</g></mask></defs>' % mask)
    body = "".join(poly("mzs-m%d" % i, c, p) for i, (c, p) in enumerate(SEG)) + poly("mzs-k", CORE[0], CORE[1], "k")
    body += ('<g mask="url(#mzs-mask)"><rect id="mzs-band" x="186" y="-200" width="140" height="912" fill="url(#mzs-g)" stroke="none"/></g>')
    return svg("".join(css), body, defs)


# ---------------------------------------------------------------------------------------------- E
def flip():
    T = 4.4
    css = []
    body = []
    parts = [(c, p, "mzf-m%d" % i) for i, (c, p) in enumerate(SEG)] + [(CORE[0], CORE[1], "mzf-k")]
    for i, (col, p, pid) in enumerate(parts):
        cx, cy = centroid(p)
        a = math.degrees(math.atan2(cy - C[1], cx - C[0])) if i < 3 else 0.0   # the axis of symmetry (radial); the core: horizontal
        t0 = 8 + i * 17                                                       # its turn starts here (%)
        d = 22 if i < 3 else 26                                               # and lasts
        k = []
        for j in range(9):                                                    # scale across the axis: cos 0..180 deg
            s = math.cos(math.pi * j / 8)
            k.append("%.1f%%{transform:rotate(%.1fdeg) scaleY(%.3f) rotate(%.1fdeg)}" % (t0 + d * j / 8, a, s, -a))
        css.append("@keyframes %s{0%%{transform:rotate(%.1fdeg) scaleY(1) rotate(%.1fdeg)}%s100%%{transform:rotate(%.1fdeg) scaleY(-1) rotate(%.1fdeg)}}"
                   % (pid, a, -a, "".join(k), a, -a))
        css.append("@keyframes %sc{0%%,%.1f%%,%.1f%%,100%%{fill:%s;stroke:%s}%.1f%%{fill:%s;stroke:%s}}"
                   % (pid, t0, t0 + d, col, col, t0 + d / 2, SHADE[col], SHADE[col]))
        css.append("#%s{transform-box:view-box;transform-origin:%.1fpx %.1fpx;animation:%s %.1fs linear infinite,%sc %.1fs ease-in-out infinite}"
                   % (pid, cx, cy, pid, T, pid, T))
        body.append(poly(pid, col, p, "m" if i < 3 else "k"))
    return svg("".join(css), "".join(body))


# ---------------------------------------------------------------------------------------------- F
def ripple():
    T = 4.0
    css = ["#mzr-w0,#mzr-w1{transform-box:view-box;transform-origin:256px 256px;fill:none;stroke:#5FC998}"]
    body = []
    # the waves: the core's outline growing out to past the mark, fading
    for w in range(2):
        t0 = 6 + w * 22
        css.append("@keyframes mzr-w%d{0%%,%.1f%%{transform:scale(1);opacity:0}%.1f%%{transform:scale(1.05);opacity:.9}%.1f%%,100%%{transform:scale(3.4);opacity:0}}"
                   % (w, t0, t0 + 2, t0 + 40))
        css.append("#mzr-w%d{animation:mzr-w%d %.1fs cubic-bezier(.2,.6,.4,1) infinite}" % (w, w, T))
    for i, (col, p) in enumerate(SEG):
        cx, cy = centroid(p)
        # the wave reaches a module's middle at ~ scale 1.75 (ease-out): ~12% after it starts
        hits = []
        for w in range(2):
            t = 6 + w * 22 + 10
            hits.append((t - 4, t, t + 10))
        frames = "".join("%.1f%%{fill:%s;stroke:%s}%.1f%%{fill:%s;stroke:%s}%.1f%%{fill:%s;stroke:%s}"
                         % (a, col, col, b, LIGHT[col], LIGHT[col], c_, col, col) for a, b, c_ in hits)
        css.append("@keyframes mzr-m%d{0%%,100%%{fill:%s;stroke:%s}%s}" % (i, col, col, frames))
        css.append("#mzr-m%d{animation:mzr-m%d %.1fs ease-in-out infinite}" % (i, i, T))
        body.append(poly("mzr-m%d" % i, col, p))
    css.append("@keyframes mzr-k{0%%,100%%,4%%,14%%,26%%,36%%{fill:%s;stroke:%s}7%%,29%%{fill:%s;stroke:%s}}"
               % (CORE[0], CORE[0], LIGHT[CORE[0]], LIGHT[CORE[0]]))
    css.append("#mzr-k{animation:mzr-k %.1fs ease-in-out infinite}" % T)
    body.append(poly("mzr-k", CORE[0], CORE[1], "k"))
    waves = "".join('<polygon id="mzr-w%d" points="%s" stroke-width="10" opacity="0"/>' % (w, pts(CORE[1])) for w in range(2))
    return svg("".join(css), waves + "".join(body))


os.makedirs(os.path.join(HERE, "final"), exist_ok=True)
for name, fn, T in (("shimmer", shimmer, 3.6), ("flip", flip, 4.4), ("ripple", ripple, 4.0)):
    s = fn()
    open(os.path.join(HERE, name + ".svg"), "w", encoding="utf-8").write(s)
    open(os.path.join(HERE, "final", "mozok_%s.svg" % name), "w", encoding="utf-8").write(s)
    print(name, len(s), "bytes, loop %.1f s" % T)
