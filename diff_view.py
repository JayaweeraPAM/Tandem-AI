"""Live code diff for the Diff View tab: every file the agent writes shows up as a change with a
unified diff, +/- counts and Accept / Reject controls. Reject restores the file as it was before
the agent touched it (or deletes it if the agent created it)."""
import difflib
import os
import re
from pathlib import Path

import customtkinter as ctk

import theme as T
from ui_kit import Badge

MAX_LINES = 2500
KIND_STYLE = {"add": ("#0F2A1B", "#7EE2A0"), "del": ("#33181B", "#FF8A84"),
              "hunk": ("#13213B", "#7FB0FF"), "ctx": (None, T.TEXT_SEC), "meta": (None, T.TEXT_TERT)}
STATUS_BADGE = {"pending": ("Pending review", T.YELLOW), "accepted": ("Accepted", T.GREEN),
                "rejected": ("Rejected", T.ORANGE)}


def build_diff(before, after):
    """-> (rows, added, removed). rows = [(kind, old_no, new_no, text)] with kind in
    add | del | hunk | ctx. `before=None` means a brand-new file."""
    a = [] if before is None else before.replace("\r\n", "\n").split("\n")
    b = after.replace("\r\n", "\n").split("\n")
    if a and a[-1] == "":
        a.pop()
    if b and b[-1] == "":
        b.pop()
    rows, added, removed = [], 0, 0
    old_no = new_no = 0
    for line in difflib.unified_diff(a, b, lineterm="", n=3):
        if line.startswith(("---", "+++")):
            continue
        if line.startswith("@@"):
            m = re.match(r"@@ -(\d+)(?:,\d+)? \+(\d+)", line)
            old_no, new_no = (int(m.group(1)), int(m.group(2))) if m else (0, 0)
            rows.append(("hunk", None, None, line))
        elif line.startswith("+"):
            rows.append(("add", None, new_no, line[1:]))
            new_no += 1
            added += 1
        elif line.startswith("-"):
            rows.append(("del", old_no, None, line[1:]))
            old_no += 1
            removed += 1
        else:
            rows.append(("ctx", old_no, new_no, line[1:]))
            old_no += 1
            new_no += 1
    return rows, added, removed


class Change:
    def __init__(self, path, before, after):
        self.path, self.before, self.after = str(path), before, after
        self.status = "pending"
        self.rows, self.added, self.removed = build_diff(before, after)

    @property
    def is_new(self):
        return self.before is None

    def update_after(self, after):
        self.after = after
        self.rows, self.added, self.removed = build_diff(self.before, after)


class DiffPanel(ctk.CTkFrame):
    def __init__(self, master, workspace=lambda: "", on_event=None):
        super().__init__(master, fg_color=T.BG_APP)
        self.workspace, self.on_event = workspace, on_event
        self.changes = {}            # path -> Change, in first-seen order
        self.selected = None
        self.follow = True           # jump to the newest change as the agent writes
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(1, weight=1)

        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(2, 8))
        bar.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(bar, text="Changes", text_color=T.TEXT,
                     font=ctk.CTkFont(family=T.ui_family(), size=15, weight="bold")
                     ).grid(row=0, column=0, padx=(4, 12))
        self.summary = ctk.CTkLabel(bar, text="No changes yet", anchor="w", text_color=T.TEXT_TERT,
                                    font=ctk.CTkFont(family=T.ui_family(), size=11))
        self.summary.grid(row=0, column=1, sticky="w")
        self.live_switch = ctk.CTkSwitch(bar, text="Follow live", width=40, command=self._on_follow,
                                         font=ctk.CTkFont(size=11), text_color=T.TEXT_SEC)
        self.live_switch.select()
        self.live_switch.grid(row=0, column=2, padx=8)
        small = dict(height=28, corner_radius=8, font=ctk.CTkFont(family=T.ui_family(), size=11, weight="bold"))
        self.accept_all_btn = ctk.CTkButton(bar, text="Accept all", width=92, fg_color=T.BG_ELEV_2,
                                            hover_color="#173A28", text_color=T.GREEN,
                                            command=self.accept_all, **small)
        self.accept_all_btn.grid(row=0, column=3, padx=3)
        self.reject_all_btn = ctk.CTkButton(bar, text="Reject all", width=92, fg_color=T.BG_ELEV_2,
                                            hover_color="#3A1E22", text_color=T.RED,
                                            command=self.reject_all, **small)
        self.reject_all_btn.grid(row=0, column=4, padx=3)
        ctk.CTkButton(bar, text="Clear", width=64, fg_color="transparent", hover_color=T.BG_HOVER,
                      border_width=1, border_color=T.BORDER, text_color=T.TEXT_SEC,
                      command=self.clear, **small).grid(row=0, column=5, padx=(3, 4))

        self.listing = ctk.CTkScrollableFrame(self, width=250, fg_color=T.BG_ELEV, corner_radius=T.R_CARD,
                                              border_width=1, border_color=T.BORDER,
                                              scrollbar_button_color=T.BORDER_HI)
        self.listing.grid(row=1, column=0, sticky="ns", padx=(0, 8))
        self.listing.grid_columnconfigure(0, weight=1)

        right = ctk.CTkFrame(self, fg_color=T.BG_ELEV, corner_radius=T.R_CARD, border_width=1,
                             border_color=T.BORDER)
        right.grid(row=1, column=1, sticky="nsew")
        right.grid_columnconfigure(0, weight=1)
        right.grid_rowconfigure(1, weight=1)
        head = ctk.CTkFrame(right, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", padx=12, pady=(10, 6))
        head.grid_columnconfigure(1, weight=1)
        self.file_badge = Badge(head, "", T.TEXT_SEC, size=10)
        self.file_badge.grid(row=0, column=0, padx=(0, 8))
        self.file_lbl = ctk.CTkLabel(head, text="Select a changed file", anchor="w", text_color=T.TEXT,
                                     font=ctk.CTkFont(family=T.mono_family(), size=12, weight="bold"))
        self.file_lbl.grid(row=0, column=1, sticky="w")
        self.stat_lbl = ctk.CTkLabel(head, text="", text_color=T.TEXT_TERT,
                                     font=ctk.CTkFont(family=T.mono_family(), size=11))
        self.stat_lbl.grid(row=0, column=2, padx=8)
        self.accept_btn = ctk.CTkButton(head, text="Accept", width=80, fg_color=T.GREEN, hover_color="#52E07A",
                                        text_color="#06210F", command=lambda: self.accept(), **small)
        self.accept_btn.grid(row=0, column=3, padx=3)
        self.reject_btn = ctk.CTkButton(head, text="Reject", width=80, fg_color=T.BG_ELEV_2, hover_color="#3A1E22",
                                        text_color=T.RED, command=lambda: self.reject(), **small)
        self.reject_btn.grid(row=0, column=4, padx=3)

        self.box = ctk.CTkTextbox(right, font=ctk.CTkFont(family=T.mono_family(), size=11), wrap="none",
                                  fg_color=T.BG_APP, text_color=T.TEXT_SEC, border_width=0,
                                  corner_radius=T.R_INSET)
        self.box.grid(row=1, column=0, sticky="nsew", padx=8, pady=(0, 8))
        tb = self.box._textbox
        for kind, (bg, fg) in KIND_STYLE.items():
            tb.tag_config(kind, foreground=fg, **({"background": bg} if bg else {}))
        tb.tag_config("gutter", foreground=T.TEXT_TERT)
        self._empty_view()
        self._buttons_enabled(False)

    # -- recording changes (called when the agent writes a file) ----------------------------------------
    def record(self, path, before, after):
        path = str(path)
        ch = self.changes.get(path)
        if ch is not None and ch.status == "pending":
            ch.update_after(after)                       # same run, same review: keep the ORIGINAL before
        else:
            ch = Change(path, before, after)             # first write, or the previous one was decided
            self.changes[path] = ch
        if self.follow or self.selected is None:
            self.selected = path
        self._rebuild()
        if self.selected == path:
            self._render(ch)
        self._notify()

    def clear(self):
        self.changes.clear()
        self.selected = None
        self._rebuild()
        self._empty_view()
        self._notify()

    def pending(self):
        return [c for c in self.changes.values() if c.status == "pending"]

    # -- decisions -----------------------------------------------------------------------------------------
    def accept(self, path=None):
        ch = self.changes.get(path or self.selected)
        if ch and ch.status == "pending":
            ch.status = "accepted"
            self._after_decision(ch, "accepted")

    def reject(self, path=None):
        """Put the file back the way it was before the agent changed it."""
        ch = self.changes.get(path or self.selected)
        if not ch or ch.status != "pending":
            return
        try:
            p = Path(ch.path)
            if ch.before is None:
                if p.exists():
                    p.unlink()
            else:
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(ch.before, encoding="utf-8")
        except OSError as e:
            if self.on_event:
                self.on_event("error", ch.path, f"Could not revert {os.path.basename(ch.path)}: {e}")
            return
        ch.status = "rejected"
        self._after_decision(ch, "rejected")

    def accept_all(self):
        for c in list(self.pending()):
            self.accept(c.path)

    def reject_all(self):
        for c in list(self.pending()):
            self.reject(c.path)

    def _after_decision(self, ch, what):
        self._rebuild()
        if self.selected == ch.path:
            self._render(ch)
        if self.on_event:
            self.on_event(what, ch.path, "")
        self._notify()

    def _on_follow(self):
        self.follow = bool(self.live_switch.get())

    def _notify(self):
        n = len(self.changes)
        add = sum(c.added for c in self.changes.values())
        rem = sum(c.removed for c in self.changes.values())
        pend = len(self.pending())
        self.summary.configure(
            text=(f"{n} file{'s' if n != 1 else ''}  ·  +{add}  −{rem}  ·  {pend} pending"
                  if n else "No changes yet"))
        self.accept_all_btn.configure(state="normal" if pend else "disabled")
        self.reject_all_btn.configure(state="normal" if pend else "disabled")
        if self.on_event:
            self.on_event("summary", "", (n, add, rem, pend))

    # -- drawing ---------------------------------------------------------------------------------------------------
    def rel(self, path):
        try:
            return os.path.relpath(path, self.workspace() or os.path.dirname(path))
        except ValueError:
            return path

    def _rebuild(self):
        for w in self.listing.winfo_children():
            w.destroy()
        for i, ch in enumerate(self.changes.values()):
            sel = ch.path == self.selected
            row = ctk.CTkFrame(self.listing, corner_radius=8, cursor="hand2",
                               fg_color=T.BG_ELEV_2 if sel else "transparent",
                               border_width=1 if sel else 0, border_color=T.BLUE)
            row.grid(row=i, column=0, sticky="ew", padx=2, pady=1)
            row.grid_columnconfigure(1, weight=1)
            kind, colour = (("A", T.GREEN) if ch.is_new else ("M", T.ORANGE))
            if ch.status == "rejected":
                kind, colour = "R", T.RED
            elif ch.status == "accepted":
                kind, colour = "✓", T.GREEN
            ctk.CTkLabel(row, text=kind, width=18, text_color=colour,
                         font=ctk.CTkFont(family=T.mono_family(), size=11, weight="bold")
                         ).grid(row=0, column=0, padx=(6, 2), pady=4)
            name = ctk.CTkLabel(row, text=self.rel(ch.path), anchor="w",
                                text_color=T.TEXT if ch.status == "pending" else T.TEXT_TERT,
                                font=ctk.CTkFont(family=T.ui_family(), size=11,
                                                 overstrike=ch.status == "rejected"))
            name.grid(row=0, column=1, sticky="ew")
            ctk.CTkLabel(row, text=f"+{ch.added} −{ch.removed}", text_color=T.TEXT_TERT,
                         font=ctk.CTkFont(family=T.mono_family(), size=10)
                         ).grid(row=0, column=2, padx=(4, 8))
            for w in (row, name):
                w.bind("<Button-1>", lambda e, p=ch.path: self.show(p))

    def show(self, path):
        ch = self.changes.get(str(path))
        if ch is None:
            return False
        self.selected = ch.path
        self._rebuild()
        self._render(ch)
        return True

    def _buttons_enabled(self, on):
        st = "normal" if on else "disabled"
        self.accept_btn.configure(state=st)
        self.reject_btn.configure(state=st)

    def _empty_view(self):
        self.file_lbl.configure(text="Select a changed file")
        self.file_badge.set("", T.TEXT_SEC)
        self.file_badge.grid_remove()
        self.stat_lbl.configure(text="")
        self.box.configure(state="normal")
        self.box.delete("1.0", "end")
        self.box.insert("1.0", "\n  Files the agent writes appear here as a live diff.\n"
                               "  Accept keeps a change, Reject restores the file as it was.\n", "meta")
        self.box.configure(state="disabled")
        self._buttons_enabled(False)

    def _render(self, ch):
        self.file_lbl.configure(text=self.rel(ch.path))
        label, colour = STATUS_BADGE[ch.status]
        self.file_badge.set(("New file · " if ch.is_new else "") + label, colour)
        self.file_badge.grid()
        self.stat_lbl.configure(text=f"+{ch.added}  −{ch.removed}")
        self._buttons_enabled(ch.status == "pending")
        self.box.configure(state="normal")
        self.box.delete("1.0", "end")
        tb = self.box._textbox
        rows = ch.rows[:MAX_LINES]
        if not rows:
            tb.insert("end", "\n  No differences.\n", "meta")
        for kind, old_no, new_no, text in rows:
            if kind == "hunk":
                tb.insert("end", f"  {text}\n", "hunk")
                continue
            gutter = f"{old_no if old_no is not None else '':>5} {new_no if new_no is not None else '':>5} "
            sign = {"add": "+", "del": "−", "ctx": " "}[kind]
            tb.insert("end", gutter, "gutter")
            tb.insert("end", f"{sign} {text}\n", kind)
        if len(ch.rows) > MAX_LINES:
            tb.insert("end", f"\n  ... {len(ch.rows) - MAX_LINES} more lines not shown\n", "meta")
        self.box.configure(state="disabled")
