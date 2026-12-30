"""AH-246 (owner 30.12: «щось не лише з анімацією руху, а і зі зміною кольорів»): three vector loops of
the Mozok mark that change colour. CSS animations only (paused through getAnimations, stopped under
prefers-reduced-motion), own id prefixes, every loop starts and ends on the static mark in its brand
colours. The changing colour is the theme's accent: `var(--accent, #4A90E2)` (inline in the app it
follows the theme; standalone it falls back to the brand blue).

    python make_vector_color.py      -> chase.svg, swap.svg, neon.svg (+ final/mozok_*.svg)

I  chase - «естафета»: the core takes the accent colour, and the core's green runs round the
           modules one after another, then all three flash green together and everything settles.
J  swap  - «обмін»: the core and the modules trade colours - the modules turn green (each its own
           shade), the core the accent - hold, and trade back; the core breathes as they swap.
K  neon  - «неон»: the fills fade to glass, the outlines glow in the accent with a bright spark
           running round each, then the colour pours back in.
"""
import os

HERE = os.path.dirname(os.path.abspath(__file__))
_src = open(os.path.join(HERE, "make_vector.py"), encoding="utf-8").read()
exec(_src[:_src.index("# ----------------------------------------------------------------------------------------------")])
ACC = "var(--accent, #4A90E2)"
GREEN = CORE[0]
GREENS = ["#74D7AA", "#4BB384", "#6FD4A6"]          # the modules' greens: their shading kept (light, dark, light)


def svg(css, body):
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="-16 -16 544 544"><style>%s%s</style>'
            '<g stroke-width="8" stroke-linejoin="round">%s</g></svg>' % (css, REDUCE, body))


def poly(pid, col, p, extra=""):
    return '<polygon id="%s" points="%s" fill="%s" stroke="%s"%s/>' % (pid, pts(p), col, col, extra)


def paint(c):
    return "fill:%s;stroke:%s" % (c, c)


# ---------------------------------------------------------------------------------------------- I
def chase():
    T = 4.0
    css, body = [], []
    for i, (col, p) in enumerate(SEG):
        a = 14 + i * 16                                        # its turn to carry the green
        css.append("@keyframes mzc-m%d{0%%,%.0f%%,%.0f%%,64%%,80%%,100%%{%s}%.0f%%,72%%{%s}}"
                   % (i, a, a + 16, paint(col), a + 7, paint(GREENS[i])))
        css.append("#mzc-m%d{animation:mzc-m%d %.1fs ease-in-out infinite}" % (i, i, T))
        body.append(poly("mzc-m%d" % i, col, p))
    css.append("@keyframes mzc-k{0%%,6%%,84%%,100%%{%s}14%%,76%%{%s}}" % (paint(GREEN), paint(ACC)))
    css.append("#mzc-k{animation:mzc-k %.1fs ease-in-out infinite}" % T)
    body.append(poly("mzc-k", GREEN, CORE[1]))
    return svg("".join(css), "".join(body)), T


# ---------------------------------------------------------------------------------------------- J
def swap():
    T = 4.4
    css, body = [], []
    for i, (col, p) in enumerate(SEG):
        a = 14 + i * 4
        css.append("@keyframes mzx-m%d{0%%,%.0f%%,%.0f%%,100%%{%s}%.0f%%,%.0f%%{%s}}"
                   % (i, a, 66 + i * 4, paint(col), a + 14, 52 + i * 4, paint(GREENS[i])))
        css.append("#mzx-m%d{animation:mzx-m%d %.1fs ease-in-out infinite}" % (i, i, T))
        body.append(poly("mzx-m%d" % i, col, p))
    css.append("@keyframes mzx-k{0%%,14%%,78%%,100%%{%s;transform:none}26%%{%s;transform:scale(.9)}34%%,58%%{%s;transform:none}"
               "68%%{%s;transform:scale(.9)}}" % (paint(GREEN), paint(ACC), paint(ACC), paint(GREEN)))
    css.append("#mzx-k{transform-box:view-box;transform-origin:256px 256px;animation:mzx-k %.1fs ease-in-out infinite}" % T)
    body.append(poly("mzx-k", GREEN, CORE[1]))
    return svg("".join(css), "".join(body)), T


# ---------------------------------------------------------------------------------------------- K
def neon():
    T = 5.0
    css, body, sparks = [], [], []
    parts = [(c, p, "mzn-m%d" % i) for i, (c, p) in enumerate(SEG)] + [(GREEN, CORE[1], "mzn-k")]
    for i, (col, p, pid) in enumerate(parts):
        glow = ACC if i < 3 else GREEN
        css.append("@keyframes %s{0%%,12%%,86%%,100%%{fill-opacity:1;stroke:%s}26%%,70%%{fill-opacity:.12;stroke:%s}}" % (pid, col, glow))
        css.append("#%s{animation:%s %.1fs ease-in-out infinite}" % (pid, pid, T))
        body.append(poly(pid, col, p))
        # the spark: a short bright dash running round the outline while it glows
        sid = pid + "s"
        css.append("@keyframes %s{0%%,22%%{stroke-dashoffset:0;opacity:0}28%%{opacity:1}66%%{opacity:1}72%%,100%%{stroke-dashoffset:-200;opacity:0}}" % sid)
        css.append("#%s{fill:none;stroke:#fff;stroke-width:9;stroke-dasharray:14 86;stroke-linecap:round;"
                   "animation:%s %.1fs linear infinite}" % (sid, sid, T))
        d = "M" + " L".join("%.1f,%.1f" % q for q in p) + " Z"     # (a <path>: older Safari honours pathLength only there)
        sparks.append('<path id="%s" d="%s" pathLength="100" opacity="0"/>' % (sid, d))
    return svg("".join(css), "".join(body) + "".join(sparks)), T


os.makedirs(os.path.join(HERE, "final"), exist_ok=True)
for name, fn in (("chase", chase), ("swap", swap), ("neon", neon)):
    s, T = fn()
    open(os.path.join(HERE, name + ".svg"), "w", encoding="utf-8").write(s)
    open(os.path.join(HERE, "final", "mozok_%s.svg" % name), "w", encoding="utf-8").write(s)
    print(name, len(s), "bytes, loop %.1f s" % T)
