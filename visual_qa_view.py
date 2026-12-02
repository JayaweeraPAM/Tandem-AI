"""The Visual QA view (title bar: "Visual QA").

Everything the new visual pipeline produces, in one page, read-only:

  * the design specification the run is building to (design_brief)
  * the latest screenshot per viewport, with a before/after toggle when the page changed
  * the issues the round found (vision critique fixes, plus failed checks from the quality report)
  * the four quality scores, each with the checks behind it -- and "not measured" where nothing ran
  * the assets that were downloaded, with their licence and alt text

This view reads state the engine already stashed on the app (`design_brief`, `visual_round`,
`visual_history`, `quality_report`, `image_result`). It never calls a model, never takes a
screenshot and never writes to the workspace, so opening it costs nothing.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

import customtkinter as ctk

import theme as T
from ui_kit import Badge

EMPTY = "Nothing yet. Run a visual build: the design specification, screenshots, issues and scores appear here."
SHOT_W = 300                     # thumbnail width in the view
SCORE_COLOUR = ((80, "#30D158"), (50, "#FFD60A"), (0, "#FF453A"))


def _colour(value: Optional[int]) -> str:
    if value is None:
        return T.TEXT_SEC
    for floor, col in SCORE_COLOUR:
        if value >= floor:
            return col
    return T.TEXT_SEC


def _thumb(path: str, width: int = SHOT_W):
    """A CTkImage for a screenshot on disk, or None when it cannot be loaded."""
    try:
        from PIL import Image
    except ImportError:
        return None
    p = Path(path or "")
    if not p.is_file():
        return None
    try:
        im = Image.open(p)
        im.load()
        h = max(1, round(im.height * width / im.width))
        return ctk.CTkImage(light_image=im, dark_image=im, size=(width, min(h, 900)))
    except Exception:
        return None


class VisualQAView(ctk.CTkFrame):
    def __init__(self, parent, app):
        super().__init__(parent, fg_color="transparent")
        self.app = app
        self._showing_previous: dict = {}        # viewport label -> True when the "before" shot is on screen
        self._imgs: list = []                    # keeps CTkImage references alive
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        head = ctk.CTkFrame(self, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        head.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(head, text="Visual QA", text_color=T.TEXT,
                     font=ctk.CTkFont(family=T.ui_family(), size=14, weight="bold")
                     ).grid(row=0, column=0, sticky="w", padx=(2, 8))
        self.stage = Badge(head, "idle", T.TEXT_SEC, size=11)
        self.stage.grid(row=0, column=1, sticky="w")
        ctk.CTkButton(head, text="Refresh", width=72, height=24, corner_radius=8,
                      fg_color=T.BG_ELEV, hover_color=T.BG_HOVER, text_color=T.TEXT_SEC,
                      border_width=1, border_color=T.BORDER, font=ctk.CTkFont(size=11),
                      command=self.refresh).grid(row=0, column=2, sticky="e")

        self.body = ctk.CTkScrollableFrame(self, fg_color=T.BG_ELEV, corner_radius=T.R_CARD,
                                           border_color=T.BORDER, border_width=1)
        self.body.grid(row=1, column=0, sticky="nsew")
        self.body.grid_columnconfigure(0, weight=1)
        self.refresh()

    # -- building blocks -----------------------------------------------------------------
    def _section(self, row: int, title: str, subtitle: str = "") -> ctk.CTkFrame:
        f = ctk.CTkFrame(self.body, fg_color="transparent")
        f.grid(row=row, column=0, sticky="ew", padx=10, pady=(10, 0))
        f.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(f, text=title, text_color=T.TEXT, anchor="w",
                     font=ctk.CTkFont(family=T.ui_family(), size=12, weight="bold")
                     ).grid(row=0, column=0, sticky="w")
        if subtitle:
            ctk.CTkLabel(f, text=subtitle, text_color=T.TEXT_SEC, anchor="w", justify="left",
                         font=ctk.CTkFont(family=T.ui_family(), size=11), wraplength=760
                         ).grid(row=1, column=0, sticky="w", pady=(1, 0))
        return f

    def _mono(self, parent, text: str, row: int = 9, height: int = 120):
        box = ctk.CTkTextbox(parent, height=height, font=ctk.CTkFont(family=T.mono_family(), size=11),
                             fg_color=T.BG_ELEV_2 if hasattr(T, "BG_ELEV_2") else T.BG_APP,
                             text_color=T.TEXT, border_width=1, border_color=T.BORDER, corner_radius=8)
        box.grid(row=row, column=0, sticky="ew", pady=(4, 0))
        box.insert("1.0", text or "")
        box.configure(state="disabled")
        return box

    # -- the view ------------------------------------------------------------------------
    def refresh(self) -> None:
        for w in self.body.winfo_children():
            w.destroy()
        self._imgs.clear()
        app = self.app
        rnd = getattr(app, "visual_round", None) or {}
        qrep = getattr(app, "quality_report", None) or {}
        brief = getattr(app, "design_brief", None) or {}
        assets = getattr(app, "image_result", None) or {}
        if not (rnd or qrep or brief or assets):
            self.stage.configure(text="idle")
            ctk.CTkLabel(self.body, text=EMPTY, text_color=T.TEXT_SEC, wraplength=720, justify="left",
                         font=ctk.CTkFont(family=T.ui_family(), size=12)
                         ).grid(row=0, column=0, sticky="w", padx=12, pady=12)
            return
        self.stage.configure(text=("critique reused from cache" if rnd.get("cached")
                                   else "critique fresh" if rnd else "no critique yet"))
        row = 0
        row = self._design(row, brief)
        row = self._shots(row, rnd)
        row = self._issues(row, rnd, qrep)
        row = self._scores(row, qrep)
        row = self._assets(row, assets)
        self._history(row, getattr(app, "visual_history", None) or [])

    def _design(self, row: int, brief: dict) -> int:
        f = self._section(row, "Design specification",
                          "The decisions every coding step builds to. Generated before implementation, "
                          "not invented per file.")
        if not brief:
            ctk.CTkLabel(f, text="No design specification in this run.", text_color=T.TEXT_SEC, anchor="w",
                         font=ctk.CTkFont(family=T.ui_family(), size=11)).grid(row=2, column=0, sticky="w")
            return row + 1
        pal = brief.get("palette") or {}
        swatches = ctk.CTkFrame(f, fg_color="transparent")
        swatches.grid(row=2, column=0, sticky="w", pady=(4, 0))
        for i, (name, hexc) in enumerate(list(pal.items())[:10]):
            if not (isinstance(hexc, str) and hexc.startswith("#")):
                continue
            chip = ctk.CTkFrame(swatches, fg_color=hexc, width=34, height=22, corner_radius=5,
                                border_width=1, border_color=T.BORDER)
            chip.grid(row=0, column=i, padx=(0, 4))
            chip.grid_propagate(False)
            ctk.CTkLabel(swatches, text=name, text_color=T.TEXT_SEC,
                         font=ctk.CTkFont(family=T.ui_family(), size=9)).grid(row=1, column=i, padx=(0, 4))
        fonts = brief.get("fonts") or {}
        ctk.CTkLabel(f, text=f"Display: {fonts.get('display', '-')}   Body: {fonts.get('body', '-')}",
                     text_color=T.TEXT_SEC, anchor="w",
                     font=ctk.CTkFont(family=T.ui_family(), size=11)).grid(row=3, column=0, sticky="w", pady=(6, 0))
        self._mono(f, json.dumps(brief, indent=2, default=str), row=4, height=140)
        return row + 1

    def _shots(self, row: int, rnd: dict) -> int:
        vps = rnd.get("viewports") or []
        f = self._section(row, "Screenshots",
                          "Captured by the engine in headless Chromium. A viewport marked unchanged was not "
                          "sent to the vision model at all.")
        if not vps:
            ctk.CTkLabel(f, text="No screenshots in this run.", text_color=T.TEXT_SEC, anchor="w",
                         font=ctk.CTkFont(family=T.ui_family(), size=11)).grid(row=2, column=0, sticky="w")
            return row + 1
        strip = ctk.CTkFrame(f, fg_color="transparent")
        strip.grid(row=2, column=0, sticky="w", pady=(6, 0))
        for i, v in enumerate(vps):
            label = v.get("viewport", "?")
            cell = ctk.CTkFrame(strip, fg_color="transparent")
            cell.grid(row=0, column=i, sticky="nw", padx=(0, 12))
            showing_prev = self._showing_previous.get(label) and v.get("previous")
            img = _thumb(v.get("previous") if showing_prev else v.get("shot"))
            if img is not None:
                self._imgs.append(img)
                ctk.CTkLabel(cell, text="", image=img).grid(row=0, column=0, sticky="nw")
            else:
                ctk.CTkLabel(cell, text="(screenshot not on disk)", text_color=T.TEXT_SEC,
                             font=ctk.CTkFont(family=T.ui_family(), size=11)).grid(row=0, column=0, sticky="nw")
            diff = v.get("diff")
            bits = [label, "unchanged" if not v.get("changed") else "changed"]
            if diff is not None:
                bits.append(f"{diff * 100:.1f}% differs" + (" (regression)" if v.get("regression") else " (noise)"))
            if v.get("sent_bytes"):
                bits.append(f"sent {v['sent_bytes'] // 1024} KB of {v.get('bytes', 0) // 1024} KB")
            ctk.CTkLabel(cell, text="  ·  ".join(bits), text_color=T.TEXT_SEC, anchor="w",
                         font=ctk.CTkFont(family=T.ui_family(), size=10)
                         ).grid(row=1, column=0, sticky="w", pady=(3, 0))
            if v.get("previous"):
                ctk.CTkButton(cell, text="Show before" if not showing_prev else "Show after",
                              width=96, height=22, corner_radius=8, fg_color=T.BG_ELEV,
                              hover_color=T.BG_HOVER, text_color=T.TEXT_SEC, border_width=1,
                              border_color=T.BORDER, font=ctk.CTkFont(size=10),
                              command=lambda l=label: self._toggle(l)).grid(row=2, column=0, sticky="w", pady=(3, 0))
        return row + 1

    def _toggle(self, label: str) -> None:
        self._showing_previous[label] = not self._showing_previous.get(label)
        self.refresh()

    def _issues(self, row: int, rnd: dict, qrep: dict) -> int:
        fixes = rnd.get("fixes") or []
        failed = []
        for cat, d in (qrep.get("scores") or {}).items():
            for text in (d.get("failures") or [])[:6]:
                failed.append((cat, text))
        f = self._section(row, f"Issues ({len(fixes) + len(failed)})",
                          "Visual fixes from the critique, and every check that failed, by category.")
        lines = [f"[visual]  {x.get('selector', '')} {{ {x.get('property', '')}: {x.get('value', '')} }}"
                 f"  - {str(x.get('why', ''))[:90]}" for x in fixes]
        lines += [f"[{cat}]  {text}" for cat, text in failed]
        self._mono(f, "\n".join(lines) or "No issues recorded.", row=2,
                   height=min(220, 24 + 16 * max(1, len(lines))))
        return row + 1

    def _scores(self, row: int, qrep: dict) -> int:
        f = self._section(row, "Quality",
                          "Four separate scores, each the share of checks that actually ran and passed. "
                          "A category nothing measured says so instead of showing a pass.")
        scores = qrep.get("scores") or {}
        if not scores:
            ctk.CTkLabel(f, text="No quality report yet.", text_color=T.TEXT_SEC, anchor="w",
                         font=ctk.CTkFont(family=T.ui_family(), size=11)).grid(row=2, column=0, sticky="w")
            return row + 1
        grid = ctk.CTkFrame(f, fg_color="transparent")
        grid.grid(row=2, column=0, sticky="ew", pady=(6, 0))
        for i, (cat, d) in enumerate(scores.items()):
            grid.grid_columnconfigure(i, weight=1)
            cell = ctk.CTkFrame(grid, fg_color=T.BG_APP, corner_radius=8, border_width=1, border_color=T.BORDER)
            cell.grid(row=0, column=i, sticky="ew", padx=(0, 6))
            val, measured = d.get("value"), d.get("measured")
            ctk.CTkLabel(cell, text=(f"{val}" if measured and val is not None else "–"),
                         text_color=_colour(val if measured else None),
                         font=ctk.CTkFont(family=T.ui_family(), size=20, weight="bold")
                         ).grid(row=0, column=0, padx=10, pady=(8, 0), sticky="w")
            ctk.CTkLabel(cell, text=cat, text_color=T.TEXT, anchor="w",
                         font=ctk.CTkFont(family=T.ui_family(), size=11, weight="bold")
                         ).grid(row=1, column=0, padx=10, sticky="w")
            detail = (f"{d.get('checks', 0) - d.get('failed', 0)}/{d.get('checks', 0)} checks"
                      if measured else "not measured")
            ctk.CTkLabel(cell, text=detail, text_color=T.TEXT_SEC, anchor="w",
                         font=ctk.CTkFont(family=T.ui_family(), size=10)
                         ).grid(row=2, column=0, padx=10, pady=(0, 8), sticky="w")
        notes = [f"{cat}: {n}" for cat, d in scores.items() for n in (d.get("notes") or [])]
        if notes:
            ctk.CTkLabel(f, text="\n".join(notes), text_color=T.TEXT_SEC, anchor="w", justify="left",
                         wraplength=760, font=ctk.CTkFont(family=T.ui_family(), size=10)
                         ).grid(row=3, column=0, sticky="w", pady=(6, 0))
        return row + 1

    def _assets(self, row: int, assets) -> int:
        items = list(assets.values()) if isinstance(assets, dict) else list(assets or [])
        f = self._section(row, f"Assets ({len(items)})",
                          "Downloaded into the project and verified to load. A placeholder is reported as one.")
        if not items:
            ctk.CTkLabel(f, text="No images in this project.", text_color=T.TEXT_SEC, anchor="w",
                         font=ctk.CTkFont(family=T.ui_family(), size=11)).grid(row=2, column=0, sticky="w")
            return row + 1
        lines = []
        for r in items:
            kind = "placeholder" if getattr(r, "fallback", False) else (getattr(r, "provider", "") or "local")
            lines.append(f"{getattr(r, 'purpose', '?'):<12} {kind:<10} "
                         f"{getattr(r, 'width', 0)}x{getattr(r, 'height', 0):<10} {getattr(r, 'src', '')}\n"
                         f"{'':<24}alt: {(getattr(r, 'alt', '') or '(none)')[:110]}")
        self._mono(f, "\n".join(lines), row=2, height=min(200, 24 + 30 * len(lines)))
        return row + 1

    def _history(self, row: int, hist: list) -> None:
        f = self._section(row, f"Validation history ({len(hist)})",
                          "One line per visual round, newest last. 'cached' means no vision call was made.")
        lines = []
        for h in hist:
            vps = h.get("viewports") or []
            reg = sum(1 for v in vps if v.get("regression"))
            lines.append(f"{'cached ' if h.get('cached') else 'fresh  '} "
                         f"{len(vps)} viewport(s), {len(h.get('fixes') or [])} fix(es)"
                         + (f", {reg} visual change(s)" if reg else ""))
        self._mono(f, "\n".join(lines) or "No rounds yet.", row=2, height=min(140, 24 + 16 * max(1, len(lines))))


def build(parent, app) -> VisualQAView:
    """Fill a tab frame with the view and return it."""
    parent.grid_rowconfigure(0, weight=1)
    parent.grid_columnconfigure(0, weight=1)
    v = VisualQAView(parent, app)
    v.grid(row=0, column=0, sticky="nsew")
    return v
