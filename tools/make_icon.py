"""Draws assets/IsoTechDryblock.ico (same design as the window icon). Needs Pillow.

    python tools/make_icon.py
"""
import os

from PIL import Image, ImageDraw


def draw(size: int) -> Image.Image:
    s = size / 64.0
    im = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle([8 * s, 4 * s, 56 * s, 60 * s], radius=8 * s, fill="#1f5fbf")
    for x in (20, 32, 44):
        d.ellipse([(x - 4) * s, 12 * s, (x + 4) * s, 20 * s], fill="#ffffff")
    d.rectangle([14 * s, 40 * s, 50 * s, 50 * s], fill="#e8590c")
    return im


if __name__ == "__main__":
    out = os.path.join(os.path.dirname(__file__), "..", "assets", "IsoTechDryblock.ico")
    big = draw(256)
    big.save(out, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128),
                         (256, 256)])
    print("wrote", os.path.abspath(out))
