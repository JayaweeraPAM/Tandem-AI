"""Right-hand plan section of the AI Agent Mode tab.

Two modes in one widget:
  * live    - a checklist driven by snapshots of the running plan (done / active / failed ...)
  * review  - the proposed plan awaiting approval: read-only by default, editable /
              reorderable on "Edit", with Approve & run / Edit / Cancel pinned at the bottom.
"""
import customtkinter as ctk

import theme as T
from ui_kit import Badge

GLYPH = {"pending": ("○", None), "active": ("▸", T.BLUE), "done": ("✓", T.GREEN),
         "failed": ("✕", T.RED), "dropped": ("–", T.TEXT_TERT),
         "superseded": ("↷", T.TEXT_TERT)}
CX_COLOUR = {"low": T.GREEN, "medium": T.YELLOW, "high": T.ORANGE}


class PlanSection(ctk.CTkFrame):
    def __init__(self, master, on_approve=None, on_cancel=None, on_toggle=None):
        super().__init__(master, fg_color=T.BG_ELEV, corner_radius=T.R_CARD,
                         border_width=1, border_color=T.BORDER)
        self.on_approve, self.on_cancel, self.on_toggle = on_approve, on_cancel, on_toggle
        self.open = True
        self.plan = None              # the Plan being reviewed (None in live mode)
        self.editing = False
        self.reviewing = False
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(3, weight=1)

        head = ctk.CTkFrame(self, fg_color="transparent", cursor="hand2")
        head.grid(row=0, column=0, sticky="ew", padx=12, pady=(10, 0))
        head.grid_columnconfigure(2, weight=1)
        self.chev = ctk.CTkLabel(head, text="\u25be", width=14, text_color=T.TEXT_TERT,
                                 font=ctk.CTkFont(size=11))
        self.chev.grid(row=0, column=0, sticky="w", padx=(0, 4))
        self.title_lbl = ctk.CTkLabel(head, text="EXECUTION PLAN", text_color=T.TEXT_TERT,
                                      font=ctk.CTkFont(family=T.ui_family(), size=10, weight="bold"))
        self.title_lbl.grid(row=0, column=1, sticky="w")
        self.sub_lbl = ctk.CTkLabel(head, text="", anchor="w", text_color=T.TEXT_TERT,
                                    font=ctk.CTkFont(family=T.ui_family(), size=11))
        self.sub_lbl.grid(row=0, column=2, sticky="w", padx=(8, 0))
        self.count_lbl = Badge(head, "", T.BLUE, size=10)
        self.count_lbl.grid(row=0, column=3, sticky="e")
        for w in (head, self.chev, self.title_lbl, self.sub_lbl):
            w.bind("<Button-1>", lambda e: self.toggle_open())

        self.progress = ctk.CTkProgressBar(self, height=4, progress_color=T.BLUE, fg_color=T.BG_ELEV_2)
        self.progress.set(0)
        self.progress.grid(row=1, column=0, sticky="ew", padx=14, pady=(8, 0))
        self.reason_lbl = ctk.CTkLabel(self, text="", anchor="w", justify="left", wraplength=290,
                                       text_color=T.TEXT_SEC,
                                       font=ctk.CTkFont(family=T.ui_family(), size=11))
        self.reason_lbl.grid(row=2, column=0, sticky="ew", padx=14, pady=(6, 4))

        self.body = ctk.CTkScrollableFrame(self, fg_color="transparent",
                                           scrollbar_button_color=T.BORDER_HI)
        self.body.grid(row=3, column=0, sticky="nsew", padx=4)
        self.body.grid_columnconfigure(0, weight=1)

        # pinned action bar (review mode only)
        self.bar = ctk.CTkFrame(self, fg_color="transparent")
        self.bar.grid_columnconfigure(0, weight=1)
        self.approve_btn = ctk.CTkButton(
            self.bar, text="Approve & run", height=32, fg_color=T.BLUE, hover_color="#3B9BFF",
            text_color="#FFFFFF", font=ctk.CTkFont(family=T.ui_family(), size=12, weight="bold"),
            command=self._approve)
        self.approve_btn.grid(row=0, column=0, sticky="ew", padx=(0, 6))
        self.edit_btn = ctk.CTkButton(
            self.bar, text="Edit", width=64, height=32, fg_color=T.BG_ELEV_2, hover_color=T.BG_HOVER,
            text_color=T.TEXT_SEC, command=self.toggle_edit)
        self.edit_btn.grid(row=0, column=1, padx=(0, 6))
        self.cancel_btn = ctk.CTkButton(
            self.bar, text="Cancel", width=64, height=32, fg_color="transparent",
            hover_color=T.BG_HOVER, border_width=1, border_color=T.BORDER, text_color=T.TEXT_SEC,
            command=self._cancel)
        self.cancel_btn.grid(row=0, column=2)
        self.clear()

    # -- shared ----------------------------------------------------------------
    def _wipe(self):
        for w in self.body.winfo_children():
            w.destroy()

    def toggle_open(self, value=None):
        """Collapse the plan to its header (and back)."""
        self.open = (not self.open) if value is None else bool(value)
        self.chev.configure(text="\u25be" if self.open else "\u25b8")
        parts = [(self.progress, dict(row=1, column=0, sticky="ew", padx=14, pady=(8, 0))),
                 (self.reason_lbl, dict(row=2, column=0, sticky="ew", padx=14, pady=(6, 4))),
                 (self.body, dict(row=3, column=0, sticky="nsew", padx=4))]
        for w, opts in parts:
            if self.open:
                w.grid(**opts)
            else:
                w.grid_remove()
        if self.reviewing:
            if self.open:
                self.bar.grid(row=4, column=0, sticky="ew", padx=12, pady=(6, 12))
            else:
                self.bar.grid_remove()
        if self.on_toggle:
            self.on_toggle(self.open)

    def _set_header(self, complexity, reasoning, count_text, sub="", frac=0.0):
        cx = complexity or ""
        self.sub_lbl.configure(text=sub or (f"{cx} complexity" if cx else ""),
                               text_color=CX_COLOUR.get(cx, T.TEXT_TERT))
        self.count_lbl.set(count_text, T.BLUE)
        if count_text:
            self.count_lbl.grid()
        else:
            self.count_lbl.grid_remove()
        self.progress.set(max(0.0, min(1.0, frac)))
        if count_text and self.open:
            self.progress.grid(row=1, column=0, sticky="ew", padx=14, pady=(8, 0))
        else:
            self.progress.grid_remove()               # no plan yet: no empty progress stub
        self.reason_lbl.configure(text=reasoning or "")

    def clear(self):
        self.reviewing, self.plan, self.editing = False, None, False
        self.bar.grid_remove()
        self._wipe()
        self._set_header("", "", "", "No plan yet")
        self.sub_lbl.configure(text_color=T.TEXT_TERT)

    # -- live mode ---------------------------------------------------------------
    def update_plan(self, snapshot, complexity="", reasoning=""):
        """snapshot: [(id, title, status)] taken on the worker thread."""
        if self.reviewing:
            return                      # a plan awaiting approval is not overwritten by a live tick
        self._snapshot, self._hdr = list(snapshot), (complexity, reasoning)
        live = [s for s in snapshot if s[2] != "dropped"]
        done = sum(1 for s in snapshot if s[2] == "done")
        self._set_header(complexity, reasoning, f"{done} / {len(live)} completed",
                         frac=(done / len(live)) if live else 0.0)
        self._wipe()
        number = 0
        for i, (sid, title, status) in enumerate(snapshot):
            glyph, colour = GLYPH.get(status, GLYPH["pending"])
            if status != "dropped":
                number += 1
                title = f"{number}. {title}"
            active = status == "active"
            flash = sid == getattr(self, "_flash", None)
            dim = status in ("dropped", "superseded")
            row = ctk.CTkFrame(self.body, corner_radius=8,
                               fg_color=T.BG_ELEV_2 if (active or flash) else "transparent",
                               border_width=1 if (active or flash) else 0,
                               border_color=T.BLUE if active else T.YELLOW)
            row.grid(row=i, column=0, sticky="ew", padx=2, pady=1)
            row.grid_columnconfigure(1, weight=1)
            ctk.CTkLabel(row, text=glyph, width=18, text_color=colour or T.TEXT_TERT,
                         font=ctk.CTkFont(family=T.ui_family(), size=13, weight="bold")
                         ).grid(row=0, column=0, sticky="nw", padx=(6, 4), pady=3)
            ctk.CTkLabel(row, text=title, anchor="w", justify="left", wraplength=240,
                         text_color=T.TEXT_TERT if dim else (T.TEXT if active else T.TEXT_SEC),
                         font=ctk.CTkFont(family=T.ui_family(), size=11,
                                          weight="bold" if active else "normal", overstrike=dim)
                         ).grid(row=0, column=1, sticky="ew", padx=(0, 6), pady=3)
        # keep the active step in view
        act = next((i for i, s in enumerate(snapshot) if s[2] == "active"), None)
        if act is not None and len(snapshot) > 1:
            self.body.after(30, lambda: self._scroll_to(act / max(1, len(snapshot) - 1)))

    def focus_step(self, step_id):
        """Scroll to a step and flash it (used by the Model Monitor's step headers)."""
        snap = getattr(self, "_snapshot", None)
        if not snap or step_id not in [s[0] for s in snap]:
            return False
        self._flash = step_id
        if not self.reviewing:
            self.update_plan(snap, *self._hdr)
        idx = [s[0] for s in snap].index(step_id)
        self.body.after(60, lambda: self._scroll_to(idx / max(1, len(snap) - 1)))

        def clear():
            self._flash = None
            if not self.reviewing and getattr(self, "_snapshot", None):
                self.update_plan(self._snapshot, *self._hdr)
        self.after(1800, clear)
        return True

    def _scroll_to(self, frac):
        try:
            self.body._parent_canvas.yview_moveto(max(0.0, min(1.0, frac - 0.15)))
        except Exception:
            pass

    # -- review mode ---------------------------------------------------------------
    def show_review(self, plan, generic=False):
        self.plan, self.reviewing, self.editing = plan, True, False
        self.generic = generic
        self.edit_btn.configure(text="Edit")
        self.bar.grid(row=4, column=0, sticky="ew", padx=12, pady=(6, 12))
        if not self.open:
            self.toggle_open(True)
        self.refresh_review()

    def refresh_review(self):
        plan = self.plan
        if plan is None:
            return
        n = plan.live_count()
        edited = f"{n} step{'s' if n != 1 else ''} · edited by you" if plan.edited else ""
        self._set_header(plan.complexity,
                         ("GENERIC built-in plan, NOT tailored to your goal. Review it carefully.\n"
                          if self.generic else "") + (plan.reasoning or ""),
                         f"{n} steps", sub=(edited or ("Awaiting approval · " + plan.complexity
                                                        if plan.complexity else "Awaiting approval")))
        if self.generic:
            self.sub_lbl.configure(text_color=T.ORANGE)
            self.reason_lbl.configure(text_color=T.ORANGE)
        else:
            self.reason_lbl.configure(text_color=T.TEXT_SEC)
        self.approve_btn.configure(state="normal" if plan.steps else "disabled")
        self._render_review()

    def toggle_edit(self):
        if not self.reviewing:
            return
        self.editing = not self.editing
        self.edit_btn.configure(text="Done editing" if self.editing else "Edit",
                                width=104 if self.editing else 64)
        self._render_review()

    def _approve(self):
        if self.reviewing and self.on_approve:
            plan = self.plan
            self.reviewing, self.plan, self.editing = False, None, False
            self.bar.grid_remove()
            self.on_approve(plan)

    def _cancel(self):
        if self.reviewing:
            self.reviewing, self.plan, self.editing = False, None, False
            self.bar.grid_remove()
            self._wipe()
            self._set_header("", "", "", "Plan cancelled")
            if self.on_cancel:
                self.on_cancel()

    def _render_review(self):
        plan = self.plan
        try:
            y = self.body._parent_canvas.yview()[0]
        except Exception:
            y = 0.0
        self._wipe()
        if self.editing:
            self._render_edit_rows(plan)
        else:
            for i, st in enumerate(plan.steps, 1):
                card = ctk.CTkFrame(self.body, fg_color=T.BG_ELEV_2, corner_radius=8)
                card.grid(row=i - 1, column=0, sticky="ew", padx=4, pady=3)
                card.grid_columnconfigure(1, weight=1)
                ctk.CTkLabel(card, text=str(i).zfill(2), width=24, text_color=T.TEXT_TERT,
                             font=ctk.CTkFont(family=T.mono_family(), size=10, weight="bold")
                             ).grid(row=0, column=0, rowspan=3, sticky="nw", padx=(8, 4), pady=6)
                ctk.CTkLabel(card, text=st.title, anchor="w", justify="left", wraplength=250,
                             text_color=T.TEXT,
                             font=ctk.CTkFont(family=T.ui_family(), size=12, weight="bold")
                             ).grid(row=0, column=1, sticky="ew", padx=(0, 8), pady=(6, 0))
                instr = st.instruction if len(st.instruction) <= 150 else st.instruction[:147] + "..."
                ctk.CTkLabel(card, text=instr, anchor="w", justify="left", wraplength=250,
                             text_color=T.TEXT_SEC, font=ctk.CTkFont(family=T.ui_family(), size=10)
                             ).grid(row=1, column=1, sticky="ew", padx=(0, 8))
                meta = []
                if st.files:
                    meta.append("files: " + ", ".join(st.files[:3]) + ("..." if len(st.files) > 3 else ""))
                if st.acceptance_check:
                    meta.append("check: " + st.acceptance_check)
                if meta:
                    ctk.CTkLabel(card, text=" · ".join(meta)[:150], anchor="w", justify="left",
                                 wraplength=250, text_color=T.TEXT_TERT,
                                 font=ctk.CTkFont(family=T.ui_family(), size=9)
                                 ).grid(row=2, column=1, sticky="ew", padx=(0, 8), pady=(0, 6))
        self.body.after(40, lambda: self.winfo_exists() and self.body._parent_canvas.yview_moveto(y))

    def _render_edit_rows(self, plan):
        """Edit every step, reorder with the arrows, delete, or add. Goes straight into `plan`."""
        def touched():
            plan.edited = True
            self.refresh_header_only()

        def restructure(fn):
            fn()
            plan.edited = True
            self.refresh_review()

        small = dict(width=24, height=22, corner_radius=6, fg_color=T.BG_ELEV, hover_color=T.BG_HOVER,
                     text_color=T.TEXT_SEC, font=ctk.CTkFont(family=T.ui_family(), size=11, weight="bold"))
        for i, st in enumerate(plan.steps, 1):
            card = ctk.CTkFrame(self.body, fg_color=T.BG_ELEV_2, corner_radius=8)
            card.grid(row=i - 1, column=0, sticky="ew", padx=4, pady=3)
            card.grid_columnconfigure(1, weight=1)
            ctk.CTkLabel(card, text=str(i).zfill(2), width=22, text_color=T.TEXT_TERT,
                         font=ctk.CTkFont(family=T.mono_family(), size=10, weight="bold")
                         ).grid(row=0, column=0, padx=(6, 2), pady=(6, 2))
            title = ctk.CTkEntry(card, height=26, fg_color=T.BG_ELEV, border_color=T.BORDER,
                                 text_color=T.TEXT,
                                 font=ctk.CTkFont(family=T.ui_family(), size=11, weight="bold"))
            title.insert(0, st.title)
            title.grid(row=0, column=1, sticky="ew", pady=(6, 2))
            title.bind("<KeyRelease>", lambda e, st=st, w=title: (setattr(st, "title", w.get()), touched()))
            ctk.CTkButton(card, text="↑", command=lambda st=st: restructure(lambda: plan.move(st.id, -1)),
                          **small).grid(row=0, column=2, padx=(4, 1), pady=(6, 2))
            ctk.CTkButton(card, text="↓", command=lambda st=st: restructure(lambda: plan.move(st.id, 1)),
                          **small).grid(row=0, column=3, padx=1, pady=(6, 2))
            ctk.CTkButton(card, text="✕", command=lambda st=st: restructure(lambda: plan.delete(st.id)),
                          **dict(small, text_color=T.RED)).grid(row=0, column=4, padx=(1, 6), pady=(6, 2))
            instr = ctk.CTkTextbox(card, height=54, fg_color=T.BG_ELEV, border_width=1,
                                   border_color=T.BORDER, text_color=T.TEXT_SEC, wrap="word",
                                   font=ctk.CTkFont(family=T.ui_family(), size=10))
            instr.insert("1.0", st.instruction)
            instr.grid(row=1, column=1, columnspan=4, sticky="ew", padx=(0, 6), pady=2)
            instr.bind("<KeyRelease>", lambda e, st=st, w=instr: (
                setattr(st, "instruction", w.get("1.0", "end").strip()), touched()))
            check = ctk.CTkEntry(card, height=24, fg_color=T.BG_ELEV, border_color=T.BORDER,
                                 text_color=T.TEXT_TERT, placeholder_text="acceptance check",
                                 font=ctk.CTkFont(family=T.ui_family(), size=9))
            if st.acceptance_check:
                check.insert(0, st.acceptance_check)
            check.grid(row=2, column=1, columnspan=4, sticky="ew", padx=(0, 6), pady=(2, 6))
            check.bind("<KeyRelease>", lambda e, st=st, w=check: (
                setattr(st, "acceptance_check", w.get()), touched()))
        ctk.CTkButton(self.body, text="+ Add step", height=28, fg_color="transparent",
                      hover_color=T.BG_HOVER, border_width=1, border_color=T.BORDER,
                      text_color=T.TEXT_SEC,
                      command=lambda: restructure(lambda: plan.add_blank(
                          plan.steps[-1].id if plan.steps else None))
                      ).grid(row=len(plan.steps), column=0, sticky="ew", padx=4, pady=(6, 8))

    def refresh_header_only(self):
        """Update the header and Approve state without re-rendering the rows being typed in."""
        plan = self.plan
        if plan is None:
            return
        n = plan.live_count()
        self.count_lbl.set(f"{n} steps", T.BLUE)
        self.sub_lbl.configure(text=f"{n} step{'s' if n != 1 else ''} · edited by you")
        self.approve_btn.configure(state="normal" if plan.steps else "disabled")
