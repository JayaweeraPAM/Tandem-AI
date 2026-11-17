"""Wallpaper + glass system for the Tk UI.

Tk has no backdrop-filter, so "glass" is built from three layers:
  1. a full-window wallpaper image, blurred and dimmed in code (rendered LARGER than the window and cropped, so the
     blur never shows dark edges: the same effect as a -20px inset),
  2. gutters between floating panels (the 8px grid) that show that wallpaper,
  3. panels tinted from the wallpaper under them: panel colour = theme colour blended with the local average colour
     of the blurred wallpaper at `panel_alpha`. Low alpha = more wallpaper colour; 1.0 = the solid theme colour.
"Reduce effects" skips the wallpaper and blur entirely and uses the solid theme colours (no re-baking of anything).

Settings live in settings.design["wallpaper"]; the image itself is copied into the app's user-data folder (so it
survives the original moving) and downscaled to <= 1920 px wide. Only the PATH is stored/exported, never pixels."""
from __future__ import annotations

import math
import shutil
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from PIL import Image, ImageDraw, ImageFilter

import paths

WALLPAPER_DIR = paths.SETTINGS_DIR / "wallpapers"
MAX_W = 1920
RENDER_MAX_W = 1280                       # the on-screen backdrop is rendered at most this wide, then scaled
BLEED = 20                                # px of image beyond every edge, so blur edges are never visible

DEFAULT_PRESET = "Neural"                 # the bundled image wallpaper; the app's look is tuned to it
NONE = "none"                             # preset value for "no wallpaper" (empty means "use the default")
ASSET_DIR = Path(__file__).resolve().parent / "assets" / "wallpapers"
DEFAULTS = {"path": "", "preset": "", "blur": 18, "dim": 0.55, "panel_alpha": 0.62, "panel_blur": 16,
            "reduce_effects": False, "rev": 0}
LIMITS = {"blur": (0, 40), "dim": (0.0, 0.9), "panel_alpha": (0.2, 0.9), "panel_blur": (0, 30)}

# built-in presets: name -> (base gradient start, end, blob colours)
PRESETS: Dict[str, dict] = {
    # image presets ship in assets/wallpapers; "look" = the blur/dim they are designed for (applied when picked)
    "Neural": {"file": "neural.jpg", "look": {"blur": 0, "dim": 0.22}},
    "Ember": {"a": (70, 30, 18), "b": (170, 88, 36), "blobs": [(255, 170, 80), (190, 70, 40)]},
    "Midnight": {"a": (16, 24, 64), "b": (60, 84, 190), "blobs": [(96, 160, 255), (150, 100, 240)]},
    "Aurora": {"a": (10, 56, 60), "b": (30, 150, 130), "blobs": [(70, 230, 170), (80, 210, 240)]},
    "Dusk": {"a": (60, 24, 76), "b": (170, 60, 120), "blobs": [(255, 110, 150), (180, 150, 255)]},
    "Graphite": {"a": (30, 32, 40), "b": (92, 98, 114), "blobs": [(150, 156, 172), (100, 106, 122)]},
    "Forest": {"a": (16, 50, 30), "b": (60, 130, 80), "blobs": [(110, 200, 130), (220, 210, 120)]},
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
    """The preset at `size` (cover-cropped); an image preset with no size comes back at its native resolution."""
    p = PRESETS[name]
    if p.get("file"):
        try:
            with Image.open(ASSET_DIR / p["file"]) as im:
                img = im.convert("RGB")
            return cover(img, size) if size else img
        except OSError:
            name, p = "Midnight", PRESETS["Midnight"]           # asset missing: a gradient, never an error
    size = size or (1600, 900)
    w, h = size
    img = Image.new("RGB", size)
    px = ImageDraw.Draw(img)
    for y in range(h):                                           # diagonal-ish vertical gradient
        t = y / max(1, h - 1)
        px.line([(0, y), (w, y)], fill=tuple(round(a + (b - a) * t) for a, b in zip(p["a"], p["b"])))
    glow = Image.new("RGB", size, (0, 0, 0))
    d = ImageDraw.Draw(glow)
    for i, col in enumerate(p["blobs"]):
        cx, cy = w * (0.25 + 0.5 * i), h * (0.3 + 0.35 * (i % 2))
        r = min(w, h) * 0.55
        d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=col)
    glow = glow.filter(ImageFilter.GaussianBlur(min(w, h) * 0.18))
    return Image.blend(img, Image.composite(glow, img, Image.new("L", size, 255)), 0.35)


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


# ── the live layer ───────────────────────────────────────────────────────────────────────────────
class Backdrop:
    """Owns the wallpaper Label behind the whole UI and the list of glass panels to recolour.

        bd = Backdrop(root, get_cfg=lambda: ..., on_change=callback)
        bd.add_panel(widget, "#0F1014", name="sidebar")   # widget supports configure(fg_color=...)
        bd.apply()                                          # after any setting changed
    """

    def __init__(self, root, get_cfg: Callable[[], dict]):
        import tkinter as tk
        from PIL import ImageTk
        self._ImageTk = ImageTk
        self.root, self.get_cfg = root, get_cfg
        self.label = tk.Label(root, bd=0, highlightthickness=0, borderwidth=0)
        self.label.place(x=0, y=0, relwidth=1, relheight=1)
        self.label.lower()
        self.label.bind("<Button-1>", lambda e: None)
        self._photo = None
        self._rendered: Optional[Image.Image] = None
        self._key = None
        self._after = None
        self.panels: List[tuple] = []
        self.active = False
        root.bind("<Configure>", self._on_configure, add="+")

    def add_panel(self, widget, base_hex: str, name: str = "", like=None) -> None:
        """`like`: a widget whose position decides the colour (a child sharing its parent panel's tone)."""
        self.panels.append((widget, base_hex, name, like))

    # -- rendering --
    def _on_configure(self, e):
        if e.widget is not self.root:
            return
        if self._after:
            self.root.after_cancel(self._after)
        self._after = self.root.after(160, self.apply)

    def apply(self) -> None:
        self._after = None
        cfg = normalize(self.get_cfg())
        w, h = self.root.winfo_width(), self.root.winfo_height()
        base = None if cfg["reduce_effects"] else load_source(cfg)
        self.active = base is not None and w > 50 and h > 50
        if not self.active:
            self._rendered = None
            self.label.place_forget()
            self._recolor(None, cfg)
            return
        scale = min(1.0, RENDER_MAX_W / w)
        size = (max(2, round(w * scale)), max(2, round(h * scale)))
        key = (cfg["path"], cfg["preset"], cfg["blur"], cfg["dim"], cfg["rev"], size)
        if key != self._key:
            self._rendered = render(base, size, cfg, scale=scale)
            shown = self._rendered if size == (w, h) else self._rendered.resize((w, h), Image.BILINEAR)
            self._photo = self._ImageTk.PhotoImage(shown)
            self._key = key
            self.label.configure(image=self._photo)
        self.label.place(x=0, y=0, relwidth=1, relheight=1)
        self.label.lower()
        self._recolor(self._rendered, cfg, scale)

    def region(self, widget, base_hex: str) -> Optional[Image.Image]:
        """What the panel under `widget` looks like there: the blurred wallpaper blended with the panel tint.
        Used by the composer as its glass source (no screenshots needed). None without an active wallpaper."""
        if not self.active or self._rendered is None:
            return None
        cfg = normalize(self.get_cfg())
        w, h = self.root.winfo_width(), self.root.winfo_height()
        sx, sy = self._rendered.width / max(1, w), self._rendered.height / max(1, h)
        x, y = widget.winfo_rootx() - self.root.winfo_rootx(), widget.winfo_rooty() - self.root.winfo_rooty()
        ww, wh = widget.winfo_width(), widget.winfo_height()
        crop = self._rendered.crop((int(x * sx), int(y * sy), max(int(x * sx) + 1, int((x + ww) * sx)),
                                    max(int(y * sy) + 1, int((y + wh) * sy)))).resize((max(1, ww), max(1, wh)), Image.BILINEAR)
        tint = Image.new("RGB", crop.size, hex_to_rgb(base_hex))
        return Image.blend(crop, tint, cfg["panel_alpha"])

    def _recolor(self, img: Optional[Image.Image], cfg: dict, scale: float = 1.0) -> None:
        for widget, base_hex, _name, like in self.panels:
            try:
                if img is None:
                    color = base_hex                                  # solid: reduce effects / no wallpaper
                else:
                    ref = like or widget
                    x, y = ref.winfo_rootx() - self.root.winfo_rootx(), ref.winfo_rooty() - self.root.winfo_rooty()
                    box = (x * scale, y * scale, (x + ref.winfo_width()) * scale, (y + ref.winfo_height()) * scale)
                    color = glass(base_hex, avg_color(img, box), cfg["panel_alpha"])
                widget.configure(fg_color=color)
            except Exception:
                continue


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
