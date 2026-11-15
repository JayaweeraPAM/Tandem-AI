"""Small shared widgets for the Tandem AI workspace UI: status badges, collapsible sections,
sparklines. Pure presentation; no agent logic."""
import tkinter as tk

import customtkinter as ctk

import settings
import theme as T

# state -> (label, colour). One vocabulary for agents and timeline cards.
STATE_STYLE = {
    "pending": ("Pending", T.TEXT_TERT),
    "running": ("Running", T.BLUE),
    "completed": ("Completed", T.GREEN),
    "awaiting": ("Awaiting approval", T.YELLOW),
    "failed": ("Failed", T.RED),
    "cancelled": ("Cancelled", T.ORANGE),
    # agent presence
    "online": ("Online", T.GREEN),
    "busy": ("Busy", T.BLUE),
    "idle": ("Idle", T.TEXT_TERT),
    "error": ("Error", T.RED),
}


def fmt_duration(seconds: float) -> str:
    s = max(0, int(seconds))
    if s < 60:
        return f"{s}s"
    m, s = divmod(s, 60)
    if m < 60:
        return f"{m}m {s:02d}s"
    h, m = divmod(m, 60)
    return f"{h}h {m:02d}m"


def fmt_tokens(n: int) -> str:
    n = int(n or 0)
    return f"{n / 1000:.1f}k tok" if n >= 1000 else f"{n} tok"


class Badge(ctk.CTkLabel):
    """A small pill: tinted text on a slightly raised surface."""

    def __init__(self, master, text="", colour=T.TEXT_SEC, dot=False, size=11, **kw):
        self._dot = dot
        super().__init__(master, text="", height=22, corner_radius=T.R_PILL,
                         fg_color=T.BG_ELEV_2, text_color=colour,
                         font=ctk.CTkFont(family=T.ui_family(), size=size, weight="bold"), **kw)
        self.set(text, colour)

    def set(self, text, colour=None):
        colour = colour or self.cget("text_color")
        self.configure(text=f"  {'● ' if self._dot else ''}{text}  ", text_color=colour)

    def set_state(self, state):
        label, colour = STATE_STYLE.get(state, (state.title(), T.TEXT_SEC))
        self.set(label, colour)


class Collapsible(ctk.CTkFrame):
    """A section with a chevron header. `key` makes the open/closed state persist."""

    def __init__(self, master, title, key="", open_default=True, right=None, on_toggle=None, **kw):
        super().__init__(master, fg_color="transparent", **kw)
        self.key, self.on_toggle = key, on_toggle
        saved = (settings.get().data.get("ui", {}).get("collapsed") or {}).get(key)
        self.open = (not saved) if saved is not None else open_default
        self.grid_columnconfigure(0, weight=1)
        self.head = ctk.CTkFrame(self, fg_color="transparent", cursor="hand2")
        self.head.grid(row=0, column=0, sticky="ew")
        self.head.grid_columnconfigure(1, weight=1)
        self.chev = ctk.CTkLabel(self.head, text="", width=16, text_color=T.TEXT_TERT,
                                 font=ctk.CTkFont(size=11))
        self.chev.grid(row=0, column=0, padx=(2, 4))
        self.title_lbl = ctk.CTkLabel(self.head, text=title.upper(), anchor="w", text_color=T.TEXT_TERT,
                                      font=ctk.CTkFont(family=T.ui_family(), size=10, weight="bold"))
        self.title_lbl.grid(row=0, column=1, sticky="w")
        if right is not None:
            right(self.head).grid(row=0, column=2, sticky="e", padx=(4, 2))
        for w in (self.head, self.chev, self.title_lbl):
            w.bind("<Button-1>", lambda e: self.toggle())
            w.bind("<Enter>", lambda e: self.title_lbl.configure(text_color=T.TEXT_SEC))
            w.bind("<Leave>", lambda e: self.title_lbl.configure(text_color=T.TEXT_TERT))
        self.body = ctk.CTkFrame(self, fg_color="transparent")
        self._apply()

    def _apply(self):
        self.chev.configure(text="▾" if self.open else "▸")
        if self.open:
            self.body.grid(row=1, column=0, sticky="nsew")
        else:
            self.body.grid_remove()

    def toggle(self, value=None):
        self.open = (not self.open) if value is None else bool(value)
        self._apply()
        if self.key:
            col = dict(settings.get().data.get("ui", {}).get("collapsed") or {})
            col[self.key] = not self.open
            settings.get().set_ui(collapsed=col)
        if self.on_toggle:
            self.on_toggle(self.open)


class Sparkline(tk.Canvas):
    """Tiny filled line graph of the last N samples, auto-scaled or fixed to 0..100."""

    def __init__(self, master, colour=T.BLUE, height=26, points=40, fixed_max=None, **kw):
        super().__init__(master, height=height, bg=T.BG_ELEV_2, highlightthickness=0, **kw)
        self.colour, self.points, self.fixed_max = colour, points, fixed_max
        self.data = []
        self.bind("<Configure>", lambda e: self.redraw())

    def push(self, v):
        self.data.append(float(v))
        self.data = self.data[-self.points:]
        self.redraw()

    def redraw(self):
        self.delete("all")
        w, h = max(self.winfo_width(), 2), max(self.winfo_height(), 2)
        if len(self.data) < 2:
            return
        hi = self.fixed_max if self.fixed_max else max(max(self.data), 1e-6)
        lo = 0.0 if self.fixed_max else min(self.data)
        span = (hi - lo) or 1.0
        n, step = len(self.data), w / (len(self.data) - 1)
        pts = [(i * step, h - 2 - ((v - lo) / span) * (h - 5)) for i, v in enumerate(self.data)]
        poly = [0, h] + [c for p in pts for c in p] + [w, h]
        self.create_polygon(poly, fill=self._tint(self.colour), outline="")
        self.create_line([c for p in pts for c in p], fill=self.colour, width=1.5, smooth=True)

    @staticmethod
    def _tint(hexcol, mix=0.22, base=(0x1B, 0x1B, 0x21)):
        h = hexcol.lstrip("#")
        r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
        return "#%02x%02x%02x" % tuple(int(base[i] * (1 - mix) + c * mix) for i, c in enumerate((r, g, b)))
