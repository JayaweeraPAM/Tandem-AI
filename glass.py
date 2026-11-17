"""Floating, centred "glass" composer.

Approach (Tk has no backdrop-filter): the band at the bottom of the timeline pane is a Label whose
image is BAKED from a screenshot of what is behind it: Gaussian-blurred (radius 18), tinted dark at
~60% opacity, with a 1 px light border, a soft shadow and a gradient fade above it. The screenshot
is retaken (composer hidden for one frame) whenever the timeline changes. If a capture is not
possible (window not in front, grab failed) the last capture is reused, and before the first one a
flat translucent-looking surface with the same border and shadow is used, which stays legible.
"""
from __future__ import annotations

import ctypes
import sys
import tkinter as tk

import customtkinter as ctk
import tkinter.font as tkfont
from typing import Callable, Optional

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageGrab, ImageTk

import theme as T

FADE_H = 40
BOTTOM_GAP = 12
SHADOW = 14
RADIUS = 16
PAD = 14
MIN_W, MAX_W = 420, 880
CHIP_H = 36                      # the row of Mode / Tier / Run / Engine chips above the input
CTX_H = 36                       # the expandable Context field
GLASS_RGB = (16, 18, 25)
GLASS_ALPHA = 0.60
BLUR = 18


def _hex(c: str):
    c = c.lstrip("#")
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))


def bake(base: Image.Image, pill: tuple, fade_h: int, bg_rgb) -> Image.Image:
    """base: screenshot (or flat colour) of the band; pill: (x, y, w, h) of the glass surface."""
    W, H = base.size
    x, y, w, h = pill
    base = base.convert("RGB")
    out = base.copy()
    # 1. gradient fade over the timeline so the last card never sits under hard glass edges
    ramp = Image.new("L", (1, H), 0)
    px = ramp.load()
    for j in range(H):
        a = min(1.0, j / max(1, fade_h)) * 0.90
        px[0, j] = int(255 * a)
    ramp = ramp.resize((W, H))
    out = Image.composite(Image.new("RGB", (W, H), bg_rgb), out, ramp)
    # 2. soft shadow under the pill
    sh = Image.new("L", (W, H), 0)
    ImageDraw.Draw(sh).rounded_rectangle((x, y + 8, x + w, y + h + 8), radius=RADIUS, fill=150)
    sh = sh.filter(ImageFilter.GaussianBlur(SHADOW // 2 + 2))
    out = Image.composite(Image.new("RGB", (W, H), (0, 0, 0)), out, sh.point(lambda v: int(v * 0.55)))
    # 3. the glass: blurred backdrop, dark tint, rounded mask (supersampled for smooth corners)
    blurred = base.filter(ImageFilter.GaussianBlur(BLUR))
    glass = Image.blend(blurred, Image.new("RGB", (W, H), GLASS_RGB), GLASS_ALPHA)
    ss = 3
    mask = Image.new("L", (W * ss, H * ss), 0)
    ImageDraw.Draw(mask).rounded_rectangle((x * ss, y * ss, (x + w) * ss, (y + h) * ss), radius=RADIUS * ss, fill=255)
    mask = mask.resize((W, H), Image.LANCZOS)
    out.paste(glass, mask=mask)
    # 4. 1 px subtle border
    inner = Image.new("L", (W * ss, H * ss), 0)
    ImageDraw.Draw(inner).rounded_rectangle((x * ss + ss, y * ss + ss, (x + w) * ss - ss, (y + h) * ss - ss),
                                            radius=(RADIUS - 1) * ss, fill=255)
    ring = ImageChops.subtract(mask, inner.resize((W, H), Image.LANCZOS)).point(lambda v: int(v * 0.22))
    out.paste(Image.new("RGB", (W, H), (255, 255, 255)), mask=ring)
    return out


class GlassComposer:
    """Owns the band Label plus the widgets drawn on it. `host` is the timeline pane."""

    def __init__(self, host: tk.Misc, app, on_submit: Callable[[], None], on_geometry: Callable[[int], None]):
        self.host, self.app = host, app
        self.on_submit, self.on_geometry = on_submit, on_geometry
        self.bg = _hex(T.BG_APP)
        self.avg = "#10131A"                                # tone of the glass behind the input
        self._img = None
        self._capture: Optional[Image.Image] = None
        self._sig = None
        self._lines = 2
        self._bake_job = None
        self._capturing = False
        self.band = tk.Label(host, bd=0, highlightthickness=0, bg=T.BG_APP, cursor="arrow")
        self.band.bind("<MouseWheel>", self._forward_wheel)

        self.font = tkfont.Font(family=T.ui_family(), size=11)
        self.hint_font = tkfont.Font(family=T.ui_family(), size=9)
        self.text = tk.Text(self.band, wrap="word", bd=0, highlightthickness=0, bg=self.avg, fg=T.TEXT,
                            insertbackground=T.TEXT, selectbackground="#1F3A5F", font=self.font, undo=True,
                            padx=2, pady=2, spacing1=1, height=2)
        self.hint = tk.Label(self.band, text="Enter to run · Shift+Enter for a new line", bg=self.avg,
                             fg=T.TEXT_SEC, font=self.hint_font, anchor="w")
        self.chip = tk.Label(self.band, text="", bg="#1B1D24", fg=T.TEXT_SEC, font=self.hint_font, anchor="w",
                             padx=10, pady=3)
        self.button = RunButton(self.band, bg=self.avg, command=on_submit)
        self.text.bind("<<Modified>>", self._on_modified)
        self.text.bind("<Configure>", lambda e: None)
        self.band.bind("<Configure>", lambda e: self.layout())
        # chips (Mode / Tier / Run / Engine / Context toggle) live in this bar; the app fills it
        self.chip_bar = ctk.CTkFrame(self.band, fg_color=self.avg, corner_radius=0)
        self.ctx_host = ctk.CTkFrame(self.band, fg_color=self.avg, corner_radius=0)
        self.ctx_open = False
        self._poll()

    # ── geometry ────────────────────────────────────────────────────────────────────
    def pill_size(self):
        pane_w = max(self.host.winfo_width(), 1)
        w = int(max(MIN_W, min(MAX_W, pane_w * 0.80)))
        w = min(w, max(pane_w - 24, 300))
        line_h = self.font.metrics("linespace")
        text_h = self._lines * line_h + 6
        h = PAD + text_h + 6 + 30 + 10
        return w, h, text_h

    def extra_top(self) -> int:
        """Height of the chip row (+ the Context field when open) above the pill."""
        return CHIP_H + (CTX_H if self.ctx_open else 0)

    def band_height(self) -> int:
        w, h, _ = self.pill_size()
        return FADE_H + self.extra_top() + h + BOTTOM_GAP + SHADOW

    def set_context_open(self, on: bool):
        self.ctx_open = bool(on)
        self.layout()

    def layout(self, rebake: bool = True):
        pane_w, pane_h = self.host.winfo_width(), self.host.winfo_height()
        if pane_w < 50 or pane_h < 50:
            return
        w, h, text_h = self.pill_size()
        bh = self.band_height()
        self.band.place(x=0, y=pane_h - bh, width=pane_w, height=bh)
        extra = self.extra_top()
        px, py = (pane_w - w) // 2, FADE_H + extra
        self.pill = (px, py, w, h)
        tk.Place.place_configure(self.chip_bar, x=px, y=FADE_H + (CTX_H if self.ctx_open else 0) - 2, width=w,
                                 height=CHIP_H - 6)
        if self.ctx_open:
            tk.Place.place_configure(self.ctx_host, x=px, y=FADE_H - 2, width=w, height=CTX_H - 6)
        else:
            self.ctx_host.place_forget()
        tk.Place.place_configure(self.text, x=px + PAD + 4, y=py + PAD, width=w - 2 * PAD - 8, height=text_h)
        tk.Place.place_configure(self.hint, x=px + PAD + 4, y=py + PAD + text_h + 10, width=w - 190, height=22)
        bw, bhh = 96, 30
        tk.Place.place_configure(self.button, x=px + w - PAD - bw, y=py + h - bhh - 9, width=bw, height=bhh)
        if self.chip.cget("text"):
            tk.Place.place_configure(self.chip, x=px + 4, y=py - 30, height=24)
        self.on_geometry(bh)
        if not getattr(self, "_recounting", False):
            self._recounting = True
            try:
                self.text.update_idletasks()
                self.recount()                 # the Text only knows its real width now
            finally:
                self._recounting = False
        self._set_image(self._capture if self._capture is not None else None)

    def _set_image(self, cap: Optional[Image.Image]):
        w, h = self.band.winfo_width(), self.band.winfo_height()
        if w < 50 or h < 20 or not hasattr(self, "pill"):
            return
        bd = getattr(self.app, "backdrop", None)
        wall = bd.region(self.band, T.BG_APP) if bd is not None and not getattr(self, "reduced", False) else None
        if wall is not None and wall.size == (w, h):
            base = wall                                          # glass over the wallpaper: deterministic, no grab
        elif cap is None or cap.size != (w, h):
            base = Image.new("RGB", (w, h), self.bg)             # fallback: flat surface, still legible
        else:
            base = cap
        fade = base.resize((1, 1), Image.BOX).getpixel((0, 0)) if wall is not None else self.bg
        img = bake(base, self.pill, FADE_H + self.extra_top() - 4, fade)
        # tone of the input area so the raw Text/Label widgets blend in with the glass
        cx, cy = self.pill[0] + self.pill[2] // 2, self.pill[1] + self.pill[3] // 2
        r, g, b = img.getpixel((min(cx, w - 1), min(cy, h - 1)))
        self.avg = "#%02x%02x%02x" % (r, g, b)
        for wdg in (self.text, self.hint, self.button):
            wdg.configure(bg=self.avg)
        for host, hy in ((self.chip_bar, FADE_H + (CTX_H if self.ctx_open else 0) - 2), (self.ctx_host, FADE_H - 2)):
            r2, g2, b2 = img.getpixel((min(self.pill[0] + 3, w - 1), min(max(hy + 4, 0), h - 1)))
            host.configure(fg_color="#%02x%02x%02x" % (r2, g2, b2))
        self._img = ImageTk.PhotoImage(img)
        self.band.configure(image=self._img)
        self.band.lift()
        kids = [self.chip_bar, self.text, self.hint, self.button] + ([self.ctx_host] if self.ctx_open else [])             + ([self.chip] if self.chip.cget("text") else [])
        for wdg in kids:                  # lower then lift: forces Windows to repaint the child over the new image
            wdg.lower()
        for wdg in kids:
            wdg.lift()
        self.band.update_idletasks()
        info = self.band.place_info()      # a re-map is what makes Windows repaint the children over the new image
        self.band.place_forget()
        self.band.update_idletasks()
        self.band.place(x=info["x"], y=info["y"], width=info["width"], height=info["height"])
        self.band.update_idletasks()

    # ── capture (the blur source) ───────────────────────────────────────────────────────
    def _foreground(self) -> bool:
        if sys.platform != "win32":
            return True
        try:
            top = self.app.winfo_toplevel()
            hwnd = ctypes.windll.user32.GetAncestor(top.winfo_id(), 2)
            return ctypes.windll.user32.GetForegroundWindow() == hwnd
        except Exception:
            return True

    def set_reduced(self, on: bool):
        """Reduce effects: no screenshots, no blur re-baking: a flat solid surface (cheap on low-VRAM machines)."""
        if on != getattr(self, "reduced", False):
            self.reduced = on
            self._capture = None
            self.layout(rebake=False)

    def capture(self):
        """Hide the band for an instant, grab what is behind it, show it again, re-bake."""
        if getattr(self, "reduced", False):
            return
        if self._capturing or not self.band.winfo_ismapped() or not self._foreground():
            return
        self._capturing = True
        try:
            x, y, w, h = self.band.winfo_rootx(), self.band.winfo_rooty(), self.band.winfo_width(), self.band.winfo_height()
            focus = self.app.focus_get()
            self.band.place_forget()
            self.host.update_idletasks()
            try:
                self._capture = ImageGrab.grab((x, y, x + w, y + h)).convert("RGB")
            except Exception:
                self._capture = None
            self.layout(rebake=False)
            if focus is not None:
                try:
                    focus.focus_set()
                except tk.TclError:
                    pass
        finally:
            self._capturing = False

    def _signature(self):
        feed = getattr(self.app, "ai_feed", None)
        try:
            return (self.host.winfo_width(), self.host.winfo_height(), self.band.winfo_height(),
                    round(feed._parent_canvas.yview()[0], 3), len(feed._cards), self.app.current_view)
        except Exception:
            return None

    def _poll(self):
        try:
            sig = self._signature()
            if sig != self._sig and self.host.winfo_ismapped():
                self._sig = sig
                if self._bake_job:
                    self.host.after_cancel(self._bake_job)
                self._bake_job = self.host.after(350, self._deferred_capture)
        except tk.TclError:
            return
        self.host.after(500, self._poll)

    def _deferred_capture(self):
        self._bake_job = None
        self.capture()

    # ── text growth / wheel ─────────────────────────────────────────────────────────────
    def _on_modified(self, _e=None):
        if not self.text.edit_modified():
            return
        self.text.edit_modified(False)
        self.recount()

    def recount(self):
        try:
            n = int(self.text.tk.call(self.text._w, "count", "-displaylines", "1.0", "end-1c") or 1)
        except Exception:
            n = self.text.get("1.0", "end").count("\n") or 1
        lines = max(2, min(6, n))
        if lines != self._lines:
            self._lines = lines
            self.layout()

    def _forward_wheel(self, e):
        feed = getattr(self.app, "ai_feed", None)
        try:
            feed._parent_canvas.yview_scroll(-1 if e.delta > 0 else 1, "units")
        except Exception:
            pass

    def set_chip(self, text: str):
        self.chip.configure(text=text)
        if text:
            self.layout(rebake=False)
        else:
            self.chip.place_forget()

    @property
    def lines(self):
        return self._lines


class RunButton(tk.Label):
    """A rounded button drawn from a baked image. Accepts the CTkButton-style keys the app uses."""
    _cache = {}

    def __init__(self, parent, bg, command):
        super().__init__(parent, text="Run  ▶", compound="center", bd=0, highlightthickness=0, bg=bg,
                         fg="#FFFFFF", font=(T.ui_family(), 10, "bold"), cursor="hand2")
        self._cmd, self._fill, self._hover, self._state = command, T.BLUE, "#3B9BFF", "normal"
        self._img_for(self._fill)
        self.bind("<Button-1>", lambda e: self._cmd() if self._state != "disabled" else None)
        self.bind("<Enter>", lambda e: self._img_for(self._hover))
        self.bind("<Leave>", lambda e: self._img_for(self._fill))

    def _img_for(self, colour: str):
        key = (colour, self.cget("bg"))
        img = RunButton._cache.get(key)
        if img is None:
            ss = 3
            w, h = 96 * ss, 30 * ss
            im = Image.new("RGB", (w, h), _hex(self.cget("bg") if self.cget("bg").startswith("#") else T.BG_ELEV))
            m = Image.new("L", (w, h), 0)
            ImageDraw.Draw(m).rounded_rectangle((0, 0, w - 1, h - 1), radius=10 * ss, fill=255)
            im.paste(Image.new("RGB", (w, h), _hex(colour)), mask=m)
            img = ImageTk.PhotoImage(im.resize((96, 30), Image.LANCZOS))
            RunButton._cache[key] = img
        tk.Label.configure(self, image=img)

    def configure(self, cnf=None, **kw):
        if "fg_color" in kw:
            self._fill = kw.pop("fg_color")
        if "hover_color" in kw:
            self._hover = kw.pop("hover_color")
        if "text_color" in kw:
            kw["fg"] = kw.pop("text_color")
        if "state" in kw:
            self._state = kw.pop("state")
        r = tk.Label.configure(self, cnf, **kw) if (kw or cnf) else None
        self._img_for(self._fill)
        return r

    config = configure
