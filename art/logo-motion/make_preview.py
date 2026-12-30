"""AH-188: preview.html - every variant of the animated mark side by side (160 / 64 / 32 px, dark and
light). The SVGs are inlined without their reduced-motion rule so they move in the browser even
when the system asks for less motion (the app decides that itself); the 3D loops are the videos.

    python make_preview.py
"""
import os

HERE = os.path.dirname(os.path.abspath(__file__))
REDUCE = "@media (prefers-reduced-motion: reduce){*{animation:none!important}}"
V = [
    ("vector", "B · Орбіта", "final/mozok_orbit.svg", "Модулі стають вузлами, обертаються на третину кола довкола ядра й складаються назад. 4,8 с. Уже в програмі."),
    ("vector", "A · Пульс", "pulse.svg", "Модулі по черзі виходять від ядра й повертаються, ядро відповідає світінням. 3,6 с. Уже в програмі."),
    ("vector", "D · Відблиск", "final/mozok_shimmer.svg", "Смуга світла пробігає по глянцевому знаку, ядро спалахує, коли вона проходить. 3,6 с."),
    ("vector", "E · Перевертання", "final/mozok_flip.svg", "Модулі по черзі перевертаються, як картки, кожен довкола своєї осі; останнім — ядро. 4,4 с."),
    ("vector", "F · Сигнал", "final/mozok_ripple.svg", "Ядро посилає дві шестикутні хвилі; модуль світлішає, коли хвиля його проходить. 4 с."),
    ("vector", "I · Естафета (колір)", "final/mozok_chase.svg", "Ядро бере колір акценту, а його зелений біжить по модулях по черзі; потім спалах усіма трьома. 4 с."),
    ("vector", "J · Обмін (колір)", "final/mozok_swap.svg", "Ядро й модулі міняються кольорами: модулі зеленіють, ядро — акцент; потім назад. 4,4 с."),
    ("vector", "K · Неон (колір)", "final/mozok_neon.svg", "Заливка тане до скла, контури світяться акцентом, по кожному біжить іскра; колір повертається. 5 с."),
    ("video", "C · 3D-оберт", "final/mozok_spin_3d.webm", "Об'ємний знак робить оберт, модулі розходяться в глибину. 4 с. Уже в програмі."),
    ("video", "G · 3D-доміно", "final/mozok_domino_3d.webm", "Модулі по черзі перевертаються як плитки, піднімаючись до нас; потім ядро. 4 с."),
    ("video", "L · 3D-хвиля кольору", "final/mozok_colorwave_3d.webm", "Ядро спалахує, і його зелений хвилею проходить модулями, що піднімаються до нас; потім відступає. 4 с."),
    ("video", "H · 3D-збирання", "final/mozok_assemble_3d.webm", "Модулі розлітаються й кружляють довкола ядра, потім по одному з клацанням стають на місце. 4 с."),
]
rows = []
for kind, title, path, note in V:
    if kind == "vector":
        src = open(os.path.join(HERE, path), encoding="utf-8").read().replace(REDUCE, "")
        item = lambda s, src=src: '<div style="width:%dpx;height:%dpx">%s</div>' % (s, s, src.replace("<svg ", '<svg width="%d" height="%d" ' % (s, s), 1))
    else:
        item = lambda s, path=path: '<video src="%s" width="%d" height="%d" autoplay loop muted playsinline></video>' % (path, s, s)
    cells = "".join('<div class="bg %s">%s</div>' % (c, "".join(item(s) for s in (160, 64, 32))) for c in ("dark", "light"))
    rows.append('<div class="v"><div class="cap"><b>%s</b><small>%s</small></div>%s</div>' % (title, note, cells))
html = """<!doctype html><meta charset="utf-8"><title>Mozok — анімований знак (AH-188)</title>
<style>body{margin:0;font:15px/1.4 system-ui,sans-serif;background:#eef0f3;color:#222}
h1{font-size:20px;margin:20px 24px 4px}p.n{margin:0 24px 16px;color:#555}h2{font-size:16px;margin:18px 24px 8px;color:#444}
.v{display:flex;margin:0 24px 16px;border-radius:12px;overflow:hidden;box-shadow:0 1px 4px #0002}
.cap{width:240px;flex:none;padding:14px 16px;background:#fff}.cap b{font-size:16px}.cap small{display:block;color:#666;margin-top:6px}
.bg{flex:1;display:flex;align-items:center;justify-content:space-around;padding:12px}.dark{background:#1d2127}.light{background:#f6f7f9}
video{display:block}</style>
<h1>Mozok — анімований знак: усі варіанти</h1>
<p class="n">Кожен цикл починається й закінчується статичним знаком; тло прозоре. Векторні — для «Огляду», 3D — для першого екрана.</p>
<h2>Векторні</h2>%s<h2>3D</h2>%s""" % ("".join(r for r, k in zip(rows, V) if k[0] == "vector"), "".join(r for r, k in zip(rows, V) if k[0] == "video"))
open(os.path.join(HERE, "preview.html"), "w", encoding="utf-8").write(html)
print("preview.html", len(html))
