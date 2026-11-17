# -*- coding: utf-8 -*-
"""The AI Agent Mode feed: one card per agent step, not a wall of raw JSON.

Each card carries the same information the old text dump did, but arranged so
it can be read at a glance: what the agent decided, what it acted on, what came
back, and whether it worked. Long payloads are collapsed by default -- the
point of the panel is to follow the run, not to scroll past 4,000 characters of
file content.
"""

import time
import tkinter.font as tkfont

import customtkinter as ctk

import theme as T
from ui_kit import Badge, fmt_duration, fmt_tokens

PREVIEW_LINES = 12          # lines shown before a payload is collapsed
MAX_EXPANDED_LINES = 400    # ceiling when expanded, keeps Tk responsive
CODE_SIZE = 11

_metrics = {}


def _line_height() -> int:
    """Real pixel height of one code line, measured once."""
    key = (T.mono_family(), CODE_SIZE)
    if key not in _metrics:
        try:
            _metrics[key] = tkfont.Font(family=key[0], size=key[1]).metrics("linespace")
        except Exception:
            _metrics[key] = 17
    return _metrics[key]


def _lines(text: str):
    return (text or "").replace("\r\n", "\n").split("\n")


def _clip(text: str, limit: int):
    rows = _lines(text)
    if len(rows) <= limit:
        return "\n".join(rows), False
    return "\n".join(rows[:limit]), True


class StepCard(ctk.CTkFrame):
    """One agent step: decision header, optional payload, result status."""

    def __init__(self, master, index: int, total: int, tool: str,
                 target: str = "", timestamp: str = "", preamble: str = "",
                 payload: str = "", payload_label: str = "", prose: bool = False,
                 role: str = "", tokens: int = 0):
        super().__init__(master, fg_color=T.BG_ELEV, corner_radius=T.R_CARD,
                         border_width=1, border_color=T.BORDER)
        self.grid_columnconfigure(0, weight=1)

        accent, glyph, label = T.TOOL_STYLE.get(tool, T.TOOL_STYLE["note"])
        self._accent = accent
        self._row = 0
        self._t0, self._tokens = time.time(), int(tokens or 0)
        self._state, self._collapsed, self._tick_job = None, False, None
        self._header_frame = None
        self._tracked = bool(index) and tool not in ("note",)      # numbered steps report a state
        role_colour = T.ROLE_STYLE.get(role, (accent, ""))[0]
        # agent colour down the left edge: blue Planner, purple Coder, green Reviewer
        self._bar = ctk.CTkFrame(self, width=3, corner_radius=2, fg_color=role_colour)
        self._bar.place(x=1, rely=0.05, relheight=0.9)

        self._header(index, total, glyph, label, accent, target, timestamp, role)
        if preamble:
            self._preamble(preamble)
        if payload:
            if prose:
                self._prose_block(payload, payload_label or "Summary")
            else:
                self._payload_block(payload, payload_label or "Payload", accent)

        self._status_lbl = None
        if self._tracked:
            self.set_state("running")
            self._tick()

    # ── state chip, duration, tokens, collapse ──────────────────────────────────

    def set_state(self, state: str):
        """pending | running | completed | awaiting | failed | cancelled"""
        self._state = state
        if getattr(self, "_chip", None) is not None:
            self._chip.set_state(state)
            self._chip.grid()
        self._update_meta()
        if state != "running":
            self._stop_tick()
            if state == "failed":
                self.configure(border_color=T.BORDER_ERR)

    @property
    def state(self):
        return self._state

    def _update_meta(self):
        if getattr(self, "_meta", None) is None:
            return
        bits = []
        end = getattr(self, "_t_end", None)
        if self._tracked:
            bits.append(fmt_duration((end or time.time()) - self._t0))
        if self._tokens:
            bits.append(fmt_tokens(self._tokens))
        self._meta.configure(text="  \u00b7  ".join(bits))

    def _tick(self):
        self._update_meta()
        if self._state == "running" and time.time() - self._t0 < 600:
            try:
                self._tick_job = self.after(1000, self._tick)
            except Exception:
                self._tick_job = None

    def _stop_tick(self):
        if self._t_end_unset():
            self._t_end = time.time()
        if self._tick_job is not None:
            try:
                self.after_cancel(self._tick_job)
            except Exception:
                pass
            self._tick_job = None
        self._update_meta()

    def _t_end_unset(self):
        return getattr(self, "_t_end", None) is None

    def toggle_collapse(self):
        """Fold the card down to its header (and back)."""
        self._collapsed = not self._collapsed
        self._apply_collapse()

    def _apply_collapse(self):
        for w in self.winfo_children():
            if w in (self._header_frame, self._bar):
                continue
            if self._collapsed:
                if w.winfo_manager() == "grid":
                    w.grid_remove()
                    w._collapsed_away = True
            elif getattr(w, "_collapsed_away", False):
                w.grid()
                w._collapsed_away = False
        if getattr(self, "_chev", None) is not None:
            self._chev.configure(text="\u25b8" if self._collapsed else "\u25be")

    def add_actions(self, items):
        """Inline approval controls: [(label, callback, 'primary'|'ghost'|'danger')]."""
        self.clear_actions()
        row = ctk.CTkFrame(self, fg_color="transparent")
        row.grid(row=self._next_row(), column=0, sticky="w", padx=T.PAD, pady=(0, T.PAD - 4))
        for label, cb, kind in items:
            fg, hover, txt = {"primary": (T.BLUE, "#3B9BFF", "#FFFFFF"),
                              "danger": (T.BG_ELEV_2, "#3A1E22", T.RED)}.get(
                kind, (T.BG_ELEV_2, T.BG_HOVER, T.TEXT_SEC))
            ctk.CTkButton(row, text=label, height=30, width=110, fg_color=fg, hover_color=hover,
                          text_color=txt, corner_radius=8, command=cb,
                          font=ctk.CTkFont(family=T.ui_family(), size=12, weight="bold")
                          ).pack(side="left", padx=(0, 8))
        self._actions = row
        return row

    def clear_actions(self):
        row = getattr(self, "_actions", None)
        if row is not None:
            row.destroy()
            self._actions = None

    # ── sections ──────────────────────────────────────────────────────────

    def _next_row(self):
        r = self._row
        self._row += 1
        return r

    def _header(self, index, total, glyph, label, accent, target, timestamp,
                role: str = ""):
        bar = ctk.CTkFrame(self, fg_color="transparent", cursor="hand2")
        bar.grid(row=self._next_row(), column=0, sticky="ew",
                 padx=T.PAD, pady=(T.PAD - 2, 6))
        self._header_frame = bar
        col = 0
        self._chev = ctk.CTkLabel(bar, text="\u25be", width=14, text_color=T.TEXT_TERT,
                                  font=ctk.CTkFont(size=11))
        self._chev.grid(row=0, column=col, sticky="w", padx=(0, 6))
        col += 1

        # Goal and note cards aren't numbered steps, so they get no badge.
        if index:
            ctk.CTkLabel(bar, text=f"{index:02d}", width=30, height=22,
                         corner_radius=T.R_PILL,
                         fg_color=T.BG_ELEV_2, text_color=T.TEXT_SEC,
                         font=ctk.CTkFont(family=T.mono_family(), size=11,
                                          weight="bold")
                         ).grid(row=0, column=col, sticky="w", padx=(0, 10))
            col += 1

        # Which model role produced this step. Plain text, no surface, so it
        # reads as a label on the step rather than competing with the tool pill.
        if role:
            role_colour, role_label = T.ROLE_STYLE.get(role, (T.TEXT_SEC, role.upper()))
            ctk.CTkLabel(bar, text=role_label, height=22, text_color=role_colour,
                         font=ctk.CTkFont(family=T.ui_family(), size=10,
                                          weight="bold")
                         ).grid(row=0, column=col, sticky="w", padx=(0, 10))
            col += 1

        pill = ctk.CTkLabel(bar, text=f"  {glyph}  {label}  ", height=22,
                            corner_radius=T.R_PILL,
                            fg_color=T.BG_ELEV_2, text_color=accent,
                            font=ctk.CTkFont(family=T.ui_family(), size=11,
                                             weight="bold"))
        pill.grid(row=0, column=col, sticky="w", padx=(0, 10))
        col += 1

        if target:
            ctk.CTkLabel(bar, text=target, anchor="w", justify="left",
                         text_color=T.TEXT,
                         font=ctk.CTkFont(family=T.mono_family(), size=11)
                         ).grid(row=0, column=col, sticky="ew", padx=(0, 10))
        bar.grid_columnconfigure(col, weight=1)
        col += 1

        self._meta = ctk.CTkLabel(bar, text="", text_color=T.TEXT_TERT,
                                  font=ctk.CTkFont(family=T.mono_family(), size=10))
        self._meta.grid(row=0, column=col, sticky="e", padx=(0, 8))
        col += 1
        self._chip = Badge(bar, "Running", T.BLUE, dot=True, size=10)
        self._chip.grid(row=0, column=col, sticky="e", padx=(0, 8))
        if not self._tracked:
            self._chip.grid_remove()
        col += 1
        if timestamp:
            ctk.CTkLabel(bar, text=timestamp, text_color=T.TEXT_TERT,
                         font=ctk.CTkFont(family=T.ui_family(), size=10)
                         ).grid(row=0, column=col, sticky="e")
        for w in (bar, self._chev):
            w.bind("<Button-1>", lambda e: self.toggle_collapse())
        self._update_meta()

    def _preamble(self, text: str):
        """The model's thinking-out-loud before the JSON -- kept, de-emphasised."""
        flat = " ".join(text.split())
        if len(flat) > 220:
            flat = flat[:220] + "…"
        ctk.CTkLabel(self, text=flat, anchor="w", justify="left",
                     wraplength=760, text_color=T.TEXT_TERT,
                     font=ctk.CTkFont(family=T.ui_family(), size=11, slant="italic")
                     ).grid(row=self._next_row(), column=0, sticky="ew",
                            padx=T.PAD, pady=(0, 8))

    def _prose_block(self, text: str, label: str):
        """Sentences belong in the UI font, wrapped -- not in a scrolling code box."""
        self._block_label(label, text, count=False)
        panel = ctk.CTkFrame(self, fg_color=T.BG_ELEV_2, corner_radius=T.R_INSET)
        panel.grid(row=self._next_row(), column=0, sticky="ew", padx=T.PAD, pady=(0, 10))
        panel.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(panel, text=text.strip(), anchor="w", justify="left",
                     wraplength=700, text_color=T.TEXT,
                     font=ctk.CTkFont(family=T.ui_family(), size=12)
                     ).grid(row=0, column=0, sticky="ew", padx=14, pady=12)

    def _block_label(self, label: str, text: str, count: bool = True):
        head = ctk.CTkFrame(self, fg_color="transparent")
        head.grid(row=self._next_row(), column=0, sticky="ew", padx=T.PAD, pady=(0, 4))
        head.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(head, text=label.upper(), text_color=T.TEXT_TERT,
                     font=ctk.CTkFont(family=T.ui_family(), size=9, weight="bold")
                     ).grid(row=0, column=0, sticky="w")
        if count:
            n = len(_lines(text))
            ctk.CTkLabel(head, text=f"{n} line{'s' if n != 1 else ''} · {len(text):,} chars",
                         text_color=T.TEXT_TERT,
                         font=ctk.CTkFont(family=T.ui_family(), size=9)
                         ).grid(row=0, column=1, sticky="e")

    def _payload_block(self, text: str, label: str, accent: str):
        total_lines = len(_lines(text))
        self._block_label(label, text)

        preview, clipped = _clip(text, PREVIEW_LINES)
        box = ctk.CTkTextbox(self, fg_color=T.BG_ELEV_2, border_width=0,
                             corner_radius=T.R_INSET, wrap="none",
                             text_color=T.TEXT,
                             font=ctk.CTkFont(family=T.mono_family(), size=CODE_SIZE),
                             height=self._box_height(preview))
        box.grid(row=self._next_row(), column=0, sticky="ew", padx=T.PAD, pady=(0, 8))
        box.insert("1.0", preview)
        box.configure(state="disabled")
        self._fit_height(box)

        if clipped:
            btn = ctk.CTkButton(
                self, text=f"⌄  Show all {total_lines} lines", height=26,
                fg_color="transparent", hover_color=T.BG_HOVER,
                text_color=T.TEXT_SEC, corner_radius=T.R_INSET,
                font=ctk.CTkFont(family=T.ui_family(), size=11))
            btn.configure(command=lambda: self._toggle(box, btn, text, total_lines))
            btn.grid(row=self._next_row(), column=0, sticky="w",
                     padx=T.PAD - 4, pady=(0, 8))

    def _toggle(self, box, btn, full_text, total_lines):
        expanded = getattr(box, "_expanded", False)
        shown, _ = _clip(full_text, PREVIEW_LINES if expanded else MAX_EXPANDED_LINES)
        box.configure(state="normal")
        box.delete("1.0", "end")
        box.insert("1.0", shown)
        box.configure(state="disabled", height=self._box_height(shown))
        box._expanded = not expanded
        btn.configure(text=f"⌄  Show all {total_lines} lines" if expanded
                      else "⌃  Collapse")
        self._fit_height(box)

    @staticmethod
    def _fit_height(box, cap: int = 460):
        """Size the block to exactly what it renders.

        Tk reports the laid-out pixel height of the content, which beats any
        lines x guessed-line-height formula: it is exact, and it holds at
        display scalings other than 100%. Runs once the widget has been laid
        out, then re-checks the scrollbars (CTkTextbox only does that on key
        and configure events, so a disabled box keeps a bar it doesn't need).
        """
        def fit():
            try:
                box.update_idletasks()
                px = box._textbox.count("1.0", "end", "ypixels")
                px = px[0] if isinstance(px, tuple) else px
                if px:
                    scaling = ctk.ScalingTracker.get_widget_scaling(box)
                    wanted = px / max(scaling, 0.1) + 20   # inner padding
                    box.configure(height=int(min(max(wanted, 40), cap)))
                    box.update_idletasks()

                # Padding differs by theme and platform, so converge on the
                # real geometry rather than trusting one arithmetic guess.
                for _ in range(6):
                    if box._textbox.yview()[1] >= 1.0:
                        break
                    current = box.cget("height")
                    if current >= cap:
                        break
                    box.configure(height=int(min(current + 10, cap)))
                    box.update_idletasks()

                box._check_if_scrollbars_needed()
            except Exception:
                pass
        try:
            box.after_idle(fit)
        except Exception:
            pass

    def _box_height(self, text: str) -> int:
        """Size the block to its content using real font metrics.

        A hardcoded pixels-per-line guess leaves either dead space or a
        scrollbar next to four lines of output, and it breaks outright at
        display scalings other than 100%.
        """
        rows = min(max(len(_lines(text)), 1), MAX_EXPANDED_LINES)
        line_px = _line_height()
        try:
            scaling = ctk.ScalingTracker.get_widget_scaling(self)
        except Exception:
            scaling = 1.0
        # +1 row of slack for the newline Tk keeps past the last line.
        wanted = ((rows + 1) * line_px + 12) / max(scaling, 0.1)
        return int(min(max(wanted, 46), 460))

    def add_footnote(self, text: str):
        ctk.CTkLabel(self, text=text, anchor="w", justify="left", wraplength=740,
                     text_color=T.TEXT_TERT,
                     font=ctk.CTkFont(family=T.ui_family(), size=11)
                     ).grid(row=self._next_row(), column=0, sticky="ew",
                            padx=T.PAD, pady=(0, T.PAD - 4))

    def add_link(self, text: str, command):
        """A clickable line on the card (e.g. 'Open in editor')."""
        lbl = ctk.CTkLabel(self, text=text, anchor="w", text_color=T.BLUE, cursor="hand2",
                           font=ctk.CTkFont(family=T.ui_family(), size=11, underline=True))
        lbl.grid(row=self._next_row(), column=0, sticky="ew", padx=T.PAD, pady=(0, T.PAD - 4))
        lbl.bind("<Button-1>", lambda e: command())
        return lbl

    # ── result ────────────────────────────────────────────────────────────

    def set_result(self, ok: bool, summary: str, detail: str = ""):
        low = (summary or "").lower()
        self._tracked = True
        if low.startswith("awaiting approval"):
            self.set_state("awaiting")
        elif not ok and ("cancel" in low or "stopped" in low):
            self.set_state("cancelled")
        else:
            self.set_state("completed" if ok else "failed")
        colour = T.GREEN if ok else T.RED
        dot = "●" if ok else "▲"
        flat = " ".join((summary or "").split())
        if len(flat) > 300:
            flat = flat[:300] + "…"

        row = ctk.CTkFrame(self, fg_color="transparent")
        row.grid(row=self._next_row(), column=0, sticky="ew",
                 padx=T.PAD, pady=(0, T.PAD - 4))
        row.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(row, text=dot, text_color=colour, width=14,
                     font=ctk.CTkFont(size=11)).grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(row, text=flat, anchor="w", justify="left", wraplength=740,
                     text_color=T.TEXT_SEC if ok else colour,
                     font=ctk.CTkFont(family=T.ui_family(), size=11)
                     ).grid(row=0, column=1, sticky="ew", padx=(6, 0))

        if detail:
            self._payload_block(detail, "Output", self._accent)

        # A muted edge, not a red box: the status dot already says it failed.
        self.configure(border_color=T.BORDER if ok else T.BORDER_ERR)
        if self._collapsed:
            self._apply_collapse()


class StepFeed(ctk.CTkScrollableFrame):
    """Scrolling column of step cards with a sticky run summary at the top."""

    def __init__(self, master, **kwargs):
        super().__init__(master, fg_color=T.BG_APP, corner_radius=0,
                         scrollbar_button_color=T.BORDER_HI,
                         scrollbar_button_hover_color=T.TEXT_TERT, **kwargs)
        self.grid_columnconfigure(0, weight=1)
        self._cards = []
        self._current = None
        self._empty = None
        self.token_source = None          # callable -> running token total, set by the app
        self.on_starter = None            # callable(prompt, mode): a starter card was clicked
        self._last_tokens = 0
        self._show_empty()

    # ── empty state ───────────────────────────────────────────────────────

    STARTERS = (("Premium landing page", "A premium landing page for a specialty coffee shop: hero, menu cards, about, "
                                         "contact footer. Warm dark palette, responsive, plain HTML/CSS/JS.", "Web Design"),
                ("Portfolio site", "A personal portfolio site with a hero, selected projects grid, about section and "
                                   "contact form. Clean typography, responsive, plain HTML/CSS/JS.", "Web Design"),
                ("Dashboard UI", "A dashboard UI with a sidebar, KPI cards, a chart area and a data table. "
                                 "Responsive, accessible, plain HTML/CSS/JS.", "Web Design"),
                ("Fix bugs in this folder", "Find and fix the bugs in this folder. Run the project, reproduce each "
                                            "problem, fix the cause and verify.", "Fix bug"))

    def _show_empty(self):
        if self._empty is not None:
            return
        self._empty = ctk.CTkFrame(self, fg_color="transparent")
        self._empty.grid(row=0, column=0, sticky="ew", pady=(40, 0))
        self._empty.grid_columnconfigure((0, 1), weight=1, uniform="starter")
        ff = T.ui_family()
        ctk.CTkLabel(self._empty, text="What should we build?", text_color=T.TEXT,
                     font=ctk.CTkFont(family=ff, size=20, weight="bold")).grid(row=0, column=0, columnspan=2)
        # the flow, so a new user sees who does what
        flow = ctk.CTkFrame(self._empty, fg_color="transparent")
        flow.grid(row=1, column=0, columnspan=2, pady=(8, 18))
        for k, role in enumerate(("planner", "coder", "reviewer")):
            if k:
                ctk.CTkLabel(flow, text="→", text_color=T.TEXT_SEC, font=ctk.CTkFont(size=13)).pack(side="left", padx=6)
            ctk.CTkLabel(flow, text=T.AGENT_LABEL[role], text_color=T.AGENT_COLOR[role],
                         font=ctk.CTkFont(family=ff, size=12, weight="bold")).pack(side="left")
        ctk.CTkLabel(flow, text="  plans, writes, then checks", text_color=T.TEXT_SEC,
                     font=ctk.CTkFont(family=ff, size=12)).pack(side="left")
        for n, (title, prompt, mode) in enumerate(self.STARTERS):
            card = ctk.CTkFrame(self._empty, fg_color=T.BG_ELEV, corner_radius=T.R_PANEL, border_width=1,
                                border_color=T.BORDER, cursor="hand2")
            card.grid(row=2 + n // 2, column=n % 2, sticky="ew", padx=6, pady=6)
            t = ctk.CTkLabel(card, text=title, anchor="w", text_color=T.TEXT, cursor="hand2",
                             font=ctk.CTkFont(family=ff, size=13, weight="bold"))
            t.pack(fill="x", padx=14, pady=(12, 2))
            d = ctk.CTkLabel(card, text=prompt, anchor="w", justify="left", wraplength=230, text_color=T.TEXT_SEC,
                             cursor="hand2", font=ctk.CTkFont(family=ff, size=11))
            d.pack(fill="x", padx=14, pady=(0, 12))
            for w in (card, t, d):
                w.bind("<Button-1>", lambda e, p=prompt, m=mode: self._pick_starter(p, m))
                w.bind("<Enter>", lambda e, c=card: c.configure(border_color=T.BLUE))
                w.bind("<Leave>", lambda e, c=card: c.configure(border_color=T.BORDER))

    def _pick_starter(self, prompt: str, mode: str):
        if self.on_starter:
            self.on_starter(prompt, mode)

    def _hide_empty(self):
        if self._empty is not None:
            self._empty.destroy()
            self._empty = None

    # ── public API ────────────────────────────────────────────────────────

    def add_step(self, index: int, total: int, tool: str, target: str = "",
                 timestamp: str = "", preamble: str = "", payload: str = "",
                 payload_label: str = "", prose: bool = False,
                 role: str = "") -> StepCard:
        self._hide_empty()
        used = 0
        if self.token_source is not None and index:
            now = int(self.token_source() or 0)
            used = max(0, now - self._last_tokens)       # tokens spent since the previous card
            self._last_tokens = now
        card = StepCard(self, index, total, tool, target, timestamp,
                        preamble, payload, payload_label, prose, role, tokens=used)
        card.grid(row=len(self._cards), column=0, sticky="ew",
                  padx=2, pady=(0, T.GAP))
        self._cards.append(card)
        self._current = card
        self._scroll_to_end()
        return card

    def set_result(self, ok: bool, summary: str, detail: str = ""):
        if self._current is not None:
            self._current.set_result(ok, summary, detail)
            self._scroll_to_end()

    def add_goal(self, goal: str, goal_type: str, hints: str = "",
                 timestamp: str = ""):
        """Open each run with what was asked, so the feed reads top to bottom."""
        self._hide_empty()
        card = StepCard(self, 0, 0, "goal", target=goal_type, timestamp=timestamp,
                        payload=goal, payload_label="Goal", prose=True)
        if hints:
            card.add_footnote(f"Context hints · {hints}")
        card.grid(row=len(self._cards), column=0, sticky="ew",
                  padx=2, pady=(0, T.GAP))
        self._cards.append(card)
        self._current = None      # results attach to steps, never to the goal
        self._scroll_to_end()
        return card

    def add_note(self, title: str, body: str = "", kind: str = "note",
                 timestamp: str = "", role: str = "", prose: bool = False):
        return self.add_step(0, 0, kind, target=title, timestamp=timestamp,
                             payload=body, payload_label="Detail", prose=prose,
                             role=role)

    def clear(self):
        for card in self._cards:
            card.destroy()
        self._cards.clear()
        self._current = None
        self._last_tokens = int(self.token_source() or 0) if self.token_source else 0
        self._show_empty()

    def _scroll_to_end(self):
        try:
            self.update_idletasks()
            self._parent_canvas.yview_moveto(1.0)
        except Exception:
            pass
