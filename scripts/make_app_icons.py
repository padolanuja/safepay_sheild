"""Make the installable-app icons from the app's own favicon (blue square, shield, white tick):

    python scripts/make_app_icons.py   ->  static/pwa/icon-192.png, icon-512.png, icon-maskable-512.png

The maskable icon keeps the shield inside the central safe zone, so Android can crop it to any shape.
Needs only Pillow (installed with matplotlib).
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "static" / "pwa"
BG, SHIELD, TICK = (26, 82, 118), (41, 128, 185), (255, 255, 255)   # #1A5276, #2980B9, white (favicon)


def bezier(p0, p1, p2, p3, n=24):
    return [tuple((1 - t) ** 3 * a + 3 * (1 - t) ** 2 * t * b + 3 * (1 - t) * t ** 2 * c + t ** 3 * d
                  for a, b, c, d in zip(p0, p1, p2, p3)) for t in (i / n for i in range(n + 1))]


# The favicon's shield on its 32 x 32 grid: M16 5 L7 9 V15 C7 20.6 10.8 25.4 16 27 C21.2 25.4 25 20.6 25 15 V9 Z
SHIELD_PTS = [(16, 5), (7, 9), (7, 15)] + bezier((7, 15), (7, 20.6), (10.8, 25.4), (16, 27)) \
    + bezier((16, 27), (21.2, 25.4), (25, 20.6), (25, 15)) + [(25, 9)]
TICK_PTS = [(12, 16), (15, 19), (20.5, 13)]


def draw(size: int, maskable: bool) -> Image.Image:
    s = 4 * size                                    # draw large, then downsample for smooth edges
    img = Image.new("RGB" if maskable else "RGBA", (s, s), BG if maskable else (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    if not maskable:
        d.rounded_rectangle((0, 0, s - 1, s - 1), radius=s * 8 // 32, fill=BG)
    # maskable: shield 60% tall, centred, so its corners stay inside the 80% safe-zone circle
    scale, off = (s * 0.6 / 22, s * (0.5 - 16 * 0.6 / 22)) if maskable else (s / 32, 0)
    pt = lambda x, y: (off + x * scale, off + y * scale)
    d.polygon([pt(x, y) for x, y in SHIELD_PTS], fill=SHIELD)
    d.line([pt(x, y) for x, y in TICK_PTS], fill=TICK, width=max(2, round(2.6 * scale)), joint="curve")
    for x, y in (TICK_PTS[0], TICK_PTS[-1]):        # round line caps
        r = 1.3 * scale
        cx, cy = pt(x, y)
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=TICK)
    return img.resize((size, size), Image.LANCZOS)


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    draw(192, False).save(OUT / "icon-192.png")
    draw(512, False).save(OUT / "icon-512.png")
    draw(512, True).save(OUT / "icon-maskable-512.png")
    print("wrote", ", ".join(p.name for p in sorted(OUT.glob("icon-*.png"))))
