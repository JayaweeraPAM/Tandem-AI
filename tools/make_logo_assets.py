"""Builds assets/generated/ (PNGs + app.ico) from assets/logo.jpg. Re-run after replacing the logo:
    python tools/make_logo_assets.py

The source jpg has its checkerboard "transparency" baked into the pixels, so a flood fill cannot
work. The logo is a saturated blue rounded square on grey/white, so: find its bounds by colour
saturation, crop to a square, and apply a rounded-corner mask (approach: crop + rounded mask).
The original file is never modified."""
import colorsys
import sys
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "assets" / "logo.jpg"
OUT = ROOT / "assets" / "generated"
SIZES = [16, 20, 24, 32, 48, 64, 128, 256]
MIN_SOURCE = 256
RADIUS_FRAC = 0.235        # corner radius / side, matched to the artwork


def bounds(img: Image.Image):
    """Bounding box of the strongly saturated (blue) pixels."""
    hsv = img.convert("HSV")
    sat = hsv.split()[1].point(lambda v: 255 if v > 70 else 0)
    sat = sat.filter(ImageFilter.MedianFilter(5))
    return sat.getbbox()


def build():
    if not SRC.is_file():
        sys.exit(f"missing {SRC}")
    img = Image.open(SRC).convert("RGB")
    box = bounds(img)
    if not box:
        sys.exit("could not find the logo in the image")
    l, t, r, b = box
    side = max(r - l, b - t)
    cx, cy = (l + r) // 2, (t + b) // 2
    crop = img.crop((cx - side // 2, cy - side // 2, cx - side // 2 + side, cy - side // 2 + side))
    if side < MIN_SOURCE:
        print(f"WARNING: the logo is only {side}px wide; supply at least {MIN_SOURCE}px (ideally 1024px).")
    S = 1024                                        # work large, then downsample for clean edges
    big = crop.resize((S, S), Image.LANCZOS).convert("RGBA")
    mask = Image.new("L", (S * 2, S * 2), 0)
    ImageDraw.Draw(mask).rounded_rectangle((2, 2, S * 2 - 3, S * 2 - 3), radius=int(S * 2 * RADIUS_FRAC), fill=255)
    mask = mask.resize((S, S), Image.LANCZOS)
    big.putalpha(ImageChops.multiply(big.split()[3], mask))
    OUT.mkdir(parents=True, exist_ok=True)
    big.save(OUT / "logo_full.png")
    for n in SIZES:
        big.resize((n, n), Image.LANCZOS).save(OUT / f"logo_{n}.png")
    big.save(OUT / "app.ico", sizes=[(n, n) for n in SIZES])
    print(f"logo found at {box} ({side}px); wrote {len(SIZES)} PNGs + app.ico to {OUT}")


if __name__ == "__main__":
    build()
