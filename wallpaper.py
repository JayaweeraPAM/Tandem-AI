"""Wallpaper system for the web UI.

The wallpaper (the bundled Dune image, a picked image, or none) is blurred ONCE in Python and used as the page
background; dim and glass are applied by CSS. "Reduce effects" skips the wallpaper and blur entirely.

Settings live in settings.design["wallpaper"]; the image itself is copied into the app's user-data folder (so it
survives the original moving) and downscaled to <= 1920 px wide. Only the PATH is stored/exported, never pixels."""
from __future__ import annotations

import math
import shutil
from pathlib import Path
from typing import Dict, Optional, Tuple

from PIL import Image, ImageDraw, ImageFilter

import paths

WALLPAPER_DIR = paths.SETTINGS_DIR / "wallpapers"
MAX_W = 1920
RENDER_MAX_W = 1280                       # the on-screen backdrop is rendered at most this wide, then scaled
BLEED = 20                                # px of image beyond every edge, so blur edges are never visible

DEFAULT_PRESET = "Dune"                   # the bundled image wallpaper; the app's look is tuned to it
NONE = "none"                             # preset value for "no wallpaper" (empty means "use the default")
ASSET_DIR = Path(__file__).resolve().parent / "assets" / "wallpapers"
DEFAULTS = {"path": "", "preset": "", "blur": 18, "dim": 0.55, "panel_alpha": 0.62, "panel_blur": 16,
            "reduce_effects": False, "rev": 0}
LIMITS = {"blur": (0, 40), "dim": (0.0, 0.9), "panel_alpha": (0.2, 0.9), "panel_blur": (0, 30)}

# the one bundled wallpaper (assets/wallpapers); "look" = the blur/dim it is designed for
PRESETS: Dict[str, dict] = {
    "Dune": {"file": "dune.jpg", "look": {"blur": 8, "dim": 0.36}},
}


def clamp(name: str, v) -> float:
    lo, hi = LIMITS[name]
    try:
        v = float(v)
    except (TypeError, ValueError):
        v = DEFAULTS[name]
    return max(lo, min(hi, v))


def normalize(cfg: Optional[dict]) -> dict:
    out = dict(DEFAULTS)
    if isinstance(cfg, dict):
        out.update({k: cfg[k] for k in DEFAULTS if k in cfg})
    for k in LIMITS:
        out[k] = clamp(k, out[k])
    out["blur"], out["panel_blur"] = int(out["blur"]), int(out["panel_blur"])
    out["reduce_effects"] = bool(out["reduce_effects"])
    out["path"] = str(out["path"] or "")
    out["preset"] = str(out["preset"] or "") if out["preset"] in PRESETS or out["preset"] == NONE else ""
    if out["preset"] == NONE:                                   # the user removed the wallpaper on purpose
        out["path"] = ""
    elif not out["path"] and not out["preset"]:                 # nothing chosen: the default wallpaper and its look
        out["preset"] = DEFAULT_PRESET
        for k, v in PRESETS[DEFAULT_PRESET].get("look", {}).items():
            if out[k] == DEFAULTS[k]:                           # only values the user never changed
                out[k] = v
    out["rev"] = int(out["rev"] or 0)
    return out


# ── image sources ─────────────────────────────────────────────────────────────────────────────
def make_preset(name: str, size: Optional[Tuple[int, int]] = None) -> Image.Image:
    """The preset at `size` (cover-cropped); with no size it comes back at its native resolution.
    A missing asset gives a plain dark-amber gradient, never an error."""
    p = PRESETS[name]
    try:
        with Image.open(ASSET_DIR / p["file"]) as im:
            img = im.convert("RGB")
        return cover(img, size) if size else img
    except OSError:
        w, h = size or (1600, 900)
        img = Image.new("RGB", (w, h))
        px = ImageDraw.Draw(img)
        for y in range(h):
            t = y / max(1, h - 1)
            px.line([(0, y), (w, y)], fill=tuple(round(a + (b - a) * t) for a, b in zip((22, 18, 14), (150, 100, 40))))
        return img


def thumbnail(cfg: dict, size: Tuple[int, int] = (200, 112)) -> Optional[Image.Image]:
    """Small preview with the current blur/dim applied (what the backdrop will look like)."""
    base = load_source(cfg)
    if base is None:
        return None
    return render(base, size, cfg, scale=size[0] / 1280)


def load_source(cfg: dict) -> Optional[Image.Image]:
    """The un-blurred source: the stored file, or the preset. None when there is no (readable) wallpaper."""
    cfg = normalize(cfg)
    if cfg["path"]:
        p = Path(cfg["path"])
        if p.is_file():
            try:
                with Image.open(p) as im:
                    return im.convert("RGB")
            except Exception:
                return None                      # a corrupt/missing file falls back to no wallpaper, no error
        return None
    if cfg["preset"] in PRESETS:
        return make_preset(cfg["preset"])
    return None                                  # preset "none": no wallpaper


def import_image(src: str, rev: int) -> str:
    """Copy `src` into the user-data folder, downscaled to MAX_W. Returns the stored path (cache-busted by rev)."""
    WALLPAPER_DIR.mkdir(parents=True, exist_ok=True)
    with Image.open(src) as im:
        im = im.convert("RGB")
        if im.width > MAX_W:
            im = im.resize((MAX_W, round(im.height * MAX_W / im.width)), Image.LANCZOS)
        dest = WALLPAPER_DIR / f"wallpaper-{rev}.jpg"
        im.save(dest, "JPEG", quality=88, optimize=True)
    for old in WALLPAPER_DIR.glob("wallpaper-*.jpg"):             # keep only the current one
        if old != dest:
            try:
                old.unlink()
            except OSError:
                pass
    return str(dest)


def remove_stored() -> None:
    shutil.rmtree(WALLPAPER_DIR, ignore_errors=True)


# ── rendering ───────────────────────────────────────────────────────────────────────────────
def cover(img: Image.Image, size: Tuple[int, int]) -> Image.Image:
    w, h = size
    s = max(w / img.width, h / img.height)
    big = img.resize((max(w, math.ceil(img.width * s)), max(h, math.ceil(img.height * s))), Image.LANCZOS)
    x, y = (big.width - w) // 2, (big.height - h) // 2
    return big.crop((x, y, x + w, y + h))


def render(base: Image.Image, size: Tuple[int, int], cfg: dict, scale: float = 1.0) -> Image.Image:
    """Blur + dim `base` to `size`. Rendered BLEED px larger on every side and cropped (no visible blur edges)."""
    cfg = normalize(cfg)
    w, h = size
    bleed = max(2, round(BLEED * scale))
    big = cover(base, (w + 2 * bleed, h + 2 * bleed))
    if cfg["blur"]:
        big = big.filter(ImageFilter.GaussianBlur(cfg["blur"] * scale))
    out = big.crop((bleed, bleed, bleed + w, bleed + h))
    if cfg["dim"]:
        out = Image.blend(out, Image.new("RGB", out.size, (0, 0, 0)), cfg["dim"])
    return out


def avg_color(img: Image.Image, box: Tuple[int, int, int, int]) -> Tuple[int, int, int]:
    x0, y0, x1, y1 = (max(0, int(v)) for v in box)
    x1, y1 = min(img.width, max(x1, x0 + 1)), min(img.height, max(y1, y0 + 1))
    region = img.crop((x0, y0, x1, y1)).resize((1, 1), Image.BOX)
    return region.getpixel((0, 0))


# ── colour tokens ──────────────────────────────────────────────────────────────────────────────
def hex_to_rgb(c: str) -> Tuple[int, int, int]:
    c = c.lstrip("#")
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))


def rgb_to_hex(c) -> str:
    return "#%02x%02x%02x" % tuple(max(0, min(255, int(round(v)))) for v in c)


def glass(base_hex: str, wall_rgb: Tuple[int, int, int], alpha: float) -> str:
    """A panel colour: `alpha` of the theme colour over the wallpaper's local colour (alpha 1.0 = solid theme)."""
    b = hex_to_rgb(base_hex)
    return rgb_to_hex(tuple(b[i] * alpha + wall_rgb[i] * (1 - alpha) for i in range(3)))


def contrast_ok(text_hex: str, bg_hex: str, need: float = 4.5) -> bool:
    def lum(c):
        def ch(v):
            v /= 255
            return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
        r, g, b = c
        return 0.2126 * ch(r) + 0.7152 * ch(g) + 0.0722 * ch(b)
    a, b = lum(hex_to_rgb(text_hex)), lum(hex_to_rgb(bg_hex))
    hi, lo = max(a, b), min(a, b)
    return (hi + 0.05) / (lo + 0.05) >= need


# ── web UI backdrop: blurred ONCE in Python, then used as the page background ─────────────────────────────────
def luminance_of(img: Image.Image) -> float:
    """Mean relative luminance 0..1 of an image (small downscale, fast)."""
    small = img.convert("L").resize((32, 18), Image.BOX)
    px = list(small.getdata())
    return sum(px) / (255.0 * len(px))


def adaptive_dim(base_dim: float, lum: float) -> float:
    """Brighter wallpapers get more dim so text on glass stays readable (never below the user's setting)."""
    return round(max(base_dim, min(0.85, base_dim + (lum - 0.30) * 0.9)), 3)


def web_backdrop(cfg: dict, size=(1920, 1080), quality: int = 82) -> Optional[dict]:
    """Pre-blurred backdrop for the web UI: {"data_url", "dim", "luminance"}; None without a wallpaper.
    Blur + vignette + a 2.5% monochrome grain (prevents banding in dark gradients). Dim is applied by CSS so the
    slider stays live without re-encoding."""
    import base64
    import io
    cfg = normalize(cfg)
    if cfg["reduce_effects"]:
        return None
    base = load_source(cfg)
    if base is None:
        return None
    w, h = size
    img = render(base, (w, h), {**cfg, "dim": 0.0})
    lum = luminance_of(img)
    # vignette: darken the edges a little
    vig = Image.new("L", (w // 8, h // 8), 0)
    d = ImageDraw.Draw(vig)
    for k in range(40):
        t = k / 40
        d.ellipse([-w // 8 * (0.15 - t * 0.15), -h // 8 * (0.15 - t * 0.15),
                   w // 8 * (1.15 - t * 0.15), h // 8 * (1.15 - t * 0.15)], fill=int(255 * t))
    vig = vig.resize((w, h), Image.BILINEAR).filter(ImageFilter.GaussianBlur(40))
    dark = Image.new("RGB", (w, h), (0, 0, 0))
    img = Image.composite(img, Image.blend(img, dark, 0.35), vig)
    noise = Image.effect_noise((w, h), 64).convert("RGB")
    img = Image.blend(img, noise, 0.025)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=quality, optimize=True, progressive=True)
    return {"data_url": "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii"),
            "dim": adaptive_dim(cfg["dim"], lum), "luminance": round(lum, 3)}
