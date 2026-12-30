"""Static pictures of the NSIS installer pages from the still 3D mark (AH-188).

    python art/installer.py     # -> app/src-tauri/installer/{sidebar,header}.bmp

164x314 on the first/last page, 150x57 in the header. The first page is animated on top of
sidebar.bmp by app/src-tauri/installer/hooks.nsh; its frames come from embed.py.
"""
import pathlib
from PIL import Image

here = pathlib.Path(__file__).parent
out = here.parent / "app" / "src-tauri" / "installer"
MARK_AT, MARK_H = (82, 157), 118


def backdrop(size=(164, 314), top=(16, 26, 44), bottom=(24, 44, 78)):
    img = Image.new("RGBA", size)
    for y in range(size[1]):
        k = y / (size[1] - 1)
        img.paste(tuple(round(a + (b - a) * k) for a, b in zip(top, bottom)) + (255,), (0, y, size[0], y + 1))
    return img


def main():
    out.mkdir(parents=True, exist_ok=True)
    mark = Image.open(here / "logo-motion" / "final" / "mozok_3d_still.png").convert("RGBA")
    mark = mark.crop(mark.getbbox())
    for name, img, h, at in (("sidebar", backdrop(), MARK_H, MARK_AT),
                             ("header", backdrop((150, 57), (255,) * 3, (255,) * 3), 43, (118, 28.5))):
        m = mark.resize((round(mark.width * h / mark.height), h), Image.LANCZOS)
        img.alpha_composite(m, (round(at[0] - m.width / 2), round(at[1] - h / 2)))
        img.convert("RGB").save(out / f"{name}.bmp")


if __name__ == "__main__":
    main()
