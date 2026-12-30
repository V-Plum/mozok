"""AH-188: the Mozok mark animated, vector variants (no script needed: CSS / SMIL inside the SVG).

    python make_vector.py            -> pulse.svg, orbit.svg next to this file

The geometry is the static mark's (../icon/mozok.svg). Both loops start and end on the static
logo, stop under `prefers-reduced-motion: reduce`, sit on a transparent background.

A  pulse.svg  - «модулі по черзі»: each of the three modules in turn steps out from the core,
               swells a little and settles back; the core answers each one with a soft glow.
B  orbit.svg  - «морфінг»: the modules let go of the hexagon, round into three small hexagon
               nodes, orbit the core a third of a turn, and dock back as the hexagon (each in
               its neighbour's place - the same mark); the core turns with them.
"""
import math
import os

HERE = os.path.dirname(os.path.abspath(__file__))
SEG = [  # (colour, points) - as in mozok.svg
    ("#6CB6F8", [(237.9, 40.4), (60.3, 143.0), (60.3, 348.1), (158.1, 291.6), (158.1, 199.5), (237.9, 153.4)]),
    ("#4A90E2", [(451.7, 348.1), (451.7, 143.0), (274.1, 40.4), (274.1, 153.4), (353.9, 199.5), (353.9, 291.6)]),
    ("#68B4F8", [(78.4, 379.4), (256.0, 482.0), (433.6, 379.4), (335.8, 322.9), (256.0, 369.0), (176.2, 322.9)]),
]
CORE = ("#5FC998", [(256.0, 180.3), (190.4, 218.1), (190.4, 293.9), (256.0, 331.7), (321.6, 293.9), (321.6, 218.1)])
C = (256.0, 256.0)


def pts(p):
    return " ".join("%.1f,%.1f" % q for q in p)


def centroid(p):
    return (sum(x for x, _ in p) / len(p), sum(y for _, y in p) / len(p))


REDUCE = ""   # (no @media rule inside: inline it would stop every animation of the app; Mark.svelte stops the mark)


# ---------------------------------------------------------------------------------------------- A
def pulse():
    T = 3.6
    css = [".m,.k{transform-box:view-box}"]
    body = []
    for i, (col, p) in enumerate(SEG):
        cx, cy = centroid(p)
        dx, dy = (cx - C[0]) / 256 * 34, (cy - C[1]) / 256 * 34       # out from the core
        # its third of the loop: out and up 0..12%, back 12..30%, then still
        css.append("@keyframes m%d{0%%,%.1f%%,%.1f%%,100%%{transform:none}%.1f%%{transform:translate(%.1fpx,%.1fpx) scale(1.12)}}"
                   % (i, i * 100 / 3, i * 100 / 3 + 24, i * 100 / 3 + 9, dx, dy))
        css.append("#m%d{transform-origin:%.1fpx %.1fpx;animation:m%d %.1fs cubic-bezier(.45,0,.25,1) infinite}" % (i, cx, cy, i, T))
        body.append('<polygon id="m%d" class="m" points="%s" fill="%s" stroke="%s"/>' % (i, pts(p), col, col))
    beats = []
    for i in range(3):
        a = i * 100 / 3
        beats += ["%.1f%%{transform:none;filter:none}" % (a + 4), "%.1f%%{transform:scale(1.07);filter:brightness(1.15)}" % (a + 10),
                  "%.1f%%{transform:none;filter:none}" % (a + 22)]
    css.append("@keyframes k{0%%,100%%{transform:none;filter:none}%s}" % "".join(beats))
    css.append("#k{transform-origin:256px 256px;animation:k %.1fs ease-in-out infinite}" % T)
    body.append('<polygon id="k" class="k" points="%s" fill="%s" stroke="%s"/>' % (pts(CORE[1]), CORE[0], CORE[0]))
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="-16 -16 544 544"><style>%s%s</style>'
            '<g stroke-width="8" stroke-linejoin="round">%s</g></svg>' % ("".join(css), REDUCE, "".join(body)))


# ---------------------------------------------------------------------------------------------- B
def hex_node(c, r, rot):
    return [(c[0] + r * math.cos(rot + k * math.pi / 3), c[1] + r * math.sin(rot + k * math.pi / 3)) for k in range(6)]


def rot(p, a):
    s, co = math.sin(a), math.cos(a)
    return (C[0] + (p[0] - C[0]) * co - (p[1] - C[1]) * s, C[1] + (p[0] - C[0]) * s + (p[1] - C[1]) * co)


def ease(t):
    return t * t * (3 - 2 * t)


def orbit():
    T = 4.8
    N = 72                                                      # keyframes
    body = []
    for i, (col, p) in enumerate(SEG):
        cx, cy = centroid(p)
        ang0 = math.atan2(cy - C[1], cx - C[0])
        R = math.hypot(cx - C[0], cy - C[1]) * 1.05
        # where each point of the module goes as a node: the node's 6 corners in the order of the module's points
        node = hex_node((C[0] + R * math.cos(ang0), C[1] + R * math.sin(ang0)), 58, ang0 + math.pi / 6)
        # the module's 6 points matched to the node's corners by angle about the centroid
        order = sorted(range(6), key=lambda k: math.atan2(p[k][1] - cy, p[k][0] - cx))
        nsorted = sorted(node, key=lambda q: math.atan2(q[1] - cy, q[0] - cx))
        target = [None] * 6
        for j, k in enumerate(order):
            target[k] = nsorted[j]
        # the module it docks as: the next one, a third of a turn on (the same shape turned)
        vals = []
        for f in range(N + 1):
            t = f / N
            # 0-.15 still; .15-.35 round into a node; .35-.70 orbit 120 deg; .70-.90 dock; .90-1 still
            if t < 0.15:
                m, a = 0.0, 0.0
            elif t < 0.35:
                m, a = ease((t - 0.15) / 0.2), 0.0
            elif t < 0.70:
                m, a = 1.0, ease((t - 0.35) / 0.35) * 2 * math.pi / 3
            elif t < 0.90:
                m, a = 1.0 - ease((t - 0.70) / 0.2), 2 * math.pi / 3
            else:
                m, a = 0.0, 2 * math.pi / 3
            q = [rot((p[k][0] + (target[k][0] - p[k][0]) * m, p[k][1] + (target[k][1] - p[k][1]) * m), a) for k in range(6)]
            vals.append(pts(q))
        # a third of a turn on, the module lies exactly in its neighbour's place (the mark is 3-fold symmetric): it takes
        # that place's colour on the way, so when the loop wraps (each back to its own place) the picture doesn't change
        nxt = SEG[(i + 1) % 3][0]
        anim = ('<animate attributeName="points" dur="%.1fs" repeatCount="indefinite" calcMode="linear" values="%s"/>'
                % (T, ";".join(vals)))
        for attr in ("fill", "stroke"):
            anim += ('<animate attributeName="%s" dur="%.1fs" repeatCount="indefinite" keyTimes="0;0.35;0.7;1" values="%s;%s;%s;%s"/>'
                     % (attr, T, col, col, nxt, nxt))
        body.append('<polygon points="%s" fill="%s" stroke="%s">%s</polygon>' % (pts(p), col, col, anim))
    # the core turns 120 deg with the orbit (a hexagon: looks the same at the end) and breathes
    body.append('<g><polygon points="%s" fill="%s" stroke="%s"/><animateTransform attributeName="transform" type="rotate" dur="%.1fs" '
                'repeatCount="indefinite" calcMode="spline" keyTimes="0;0.35;0.7;1" keySplines="0 0 1 1;.45 0 .55 1;0 0 1 1" '
                'values="0 256 256;0 256 256;120 256 256;120 256 256"/></g>' % (pts(CORE[1]), CORE[0], CORE[0], T))
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="-16 -16 544 544"><style>%s</style>'
            '<g stroke-width="8" stroke-linejoin="round">%s</g></svg>' % (REDUCE, "".join(body)))


open(os.path.join(HERE, "pulse.svg"), "w", encoding="utf-8").write(pulse())
open(os.path.join(HERE, "orbit.svg"), "w", encoding="utf-8").write(orbit())
print("ok")
