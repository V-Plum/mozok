"""Іконки трею за станом (AH-275): python app/scripts/tray_icons.py — пише app/src-tauri/icons/tray-*.png.

На 16 px окремих секцій не розгледіти, тож колір стану має весь знак; ядро темніше, щоб лишався впізнаваним.
Звичайний стан — звичайна іконка застосунку. Кольори однаково читаються на світлій і темній панелі завдань.
"""
import pathlib
from PIL import Image, ImageDraw

SECTIONS = ([(237.9, 40.4), (60.3, 143.0), (60.3, 348.1), (158.1, 291.6), (158.1, 199.5), (237.9, 153.4)],
            [(451.7, 348.1), (451.7, 143.0), (274.1, 40.4), (274.1, 153.4), (353.9, 199.5), (353.9, 291.6)],
            [(78.4, 379.4), (256.0, 482.0), (433.6, 379.4), (335.8, 322.9), (256.0, 369.0), (176.2, 322.9)])
CORE = [(256.0, 180.3), (190.4, 218.1), (190.4, 293.9), (256.0, 331.7), (321.6, 293.9), (321.6, 218.1)]
STATES = {"warn": ("#F0A020", "#A86400"), "crit": ("#E5383F", "#971C26"), "off": ("#8B93A0", "#5D6572")}   # секції, ядро
SIZE, K = 64, 8


def draw(part: str, core: str) -> Image.Image:
    n = SIZE * K
    im = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    at = lambda pts: [((x - 28) / 456 * n, (y - 33) / 456 * n) for x, y in pts]
    for pts in SECTIONS:
        d.polygon(at(pts), fill=part)
    d.polygon(at(CORE), fill=core)
    return im.resize((SIZE, SIZE), Image.LANCZOS)


if __name__ == "__main__":
    out = pathlib.Path(__file__).resolve().parents[1] / "src-tauri" / "icons"
    for name, colors in STATES.items():
        draw(*colors).save(out / f"tray-{name}.png", optimize=True)
        print(out / f"tray-{name}.png")
