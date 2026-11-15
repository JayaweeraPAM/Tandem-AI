"""Command Palette (Ctrl+Shift+P), Go to File (Ctrl+P) and Find in Files (Ctrl+Shift+F)."""
from __future__ import annotations

import os
import re
import threading
import tkinter as tk
from typing import Callable, List, Tuple

import customtkinter as ctk

import editor_model as em
import theme as T


def fuzzy(query: str, text: str) -> int:
    """Lower is better; -1 = no match. Substring beats in-order subsequence."""
    q, t = query.lower(), text.lower()
    if not q:
        return 0
    i = t.find(q)
    if i >= 0:
        return i
    pos = 0
    for ch in q:
        pos = t.find(ch, pos)
        if pos < 0:
            return -1
        pos += 1
    return 1000 + pos


class Palette(ctk.CTkToplevel):
    """mode 'commands': every registry action. mode 'files': workspace files."""

    def __init__(self, app, registry, mode: str = "commands"):
        super().__init__(app)
        self.app, self.reg, self.mode = app, registry, mode
        self.overrideredirect(True)
        self.configure(fg_color=T.BORDER_HI)
        w = 560
        x = app.winfo_rootx() + (app.winfo_width() - w) // 2
        self.geometry(f"{w}x340+{x}+{app.winfo_rooty() + 60}")
        inner = ctk.CTkFrame(self, fg_color=T.BG_ELEV, corner_radius=0)
        inner.pack(fill="both", expand=True, padx=1, pady=1)
        self.var = tk.StringVar()
        self.entry = ctk.CTkEntry(inner, textvariable=self.var, height=34, fg_color=T.BG_ELEV_2, border_width=0,
                                  placeholder_text="Type a command…" if mode == "commands" else "Go to file…")
        self.entry.pack(fill="x", padx=8, pady=8)
        self.list = tk.Listbox(inner, bg=T.BG_ELEV, fg=T.TEXT, selectbackground=T.BLUE, selectforeground="#FFFFFF",
                               bd=0, highlightthickness=0, activestyle="none", font=(T.ui_family(), 11))
        self.list.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        self.rows: List[Tuple[str, Callable[[], None], bool]] = []
        self._source = self._collect()
        self.var.trace_add("write", lambda *a: self._refresh())
        self.entry.bind("<Down>", lambda e: self._move(1))
        self.entry.bind("<Up>", lambda e: self._move(-1))
        self.entry.bind("<Return>", lambda e: self._accept())
        self.entry.bind("<Escape>", lambda e: self.destroy())
        self.list.bind("<Double-Button-1>", lambda e: self._accept())
        self.bind("<FocusOut>", lambda e: self.after(120, self._maybe_close))
        self._refresh()
        self.after(30, lambda: (self.entry.focus_force(), self.grab_set()))

    def _collect(self):
        if self.mode == "files":
            ws = self.app.current_workspace_path
            return [(rel, (lambda r=rel: self.app.open_file_in_editor(os.path.join(ws, r))), True)
                    for rel in em.list_files(ws, 2000)]
        out = []
        for a in self.reg.palette():
            ok, why = a.available()
            label = a.text() + (f"    {a.shortcut}" if a.shortcut else "") + ("" if ok else f"    ({why})")
            out.append((label, (lambda a=a: self.reg.run(a.id)), ok))
        return out

    def _refresh(self):
        q = self.var.get().strip()
        scored = [(fuzzy(q, label.split("    ")[0]), label, fn, ok) for label, fn, ok in self._source]
        scored = sorted((s for s in scored if s[0] >= 0), key=lambda s: (s[0], s[1].lower()))[:80]
        self.rows = [(label, fn, ok) for _, label, fn, ok in scored]
        self.list.delete(0, "end")
        for label, _, ok in self.rows:
            self.list.insert("end", label)
            if not ok:
                self.list.itemconfig("end", fg=T.TEXT_TERT)
        if self.rows:
            self.list.selection_set(0)

    def _move(self, d):
        cur = self.list.curselection()
        i = (cur[0] if cur else -1) + d
        if self.rows:
            i = max(0, min(len(self.rows) - 1, i))
            self.list.selection_clear(0, "end")
            self.list.selection_set(i)
            self.list.see(i)
        return "break"

    def _accept(self):
        cur = self.list.curselection()
        if not cur:
            return
        label, fn, ok = self.rows[cur[0]]
        if not ok:
            return
        self.destroy()
        self.app.after(20, fn)

    def _maybe_close(self):
        try:
            if self.winfo_exists() and self.focus_get() is None:
                self.destroy()
        except Exception:
            pass


class FindInFiles(ctk.CTkToplevel):
    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.title("Find in Files")
        self.geometry("720x460")
        self.configure(fg_color=T.BG_APP)
        self.transient(app)
        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.pack(fill="x", padx=10, pady=8)
        self.var = tk.StringVar()
        self.entry = ctk.CTkEntry(bar, textvariable=self.var, placeholder_text="Search the workspace",
                                  fg_color=T.BG_ELEV_2, height=30)
        self.entry.pack(side="left", fill="x", expand=True)
        self.regex = tk.BooleanVar()
        ctk.CTkCheckBox(bar, text="Regex", variable=self.regex, width=60, checkbox_width=16,
                        checkbox_height=16, text_color=T.TEXT_SEC).pack(side="left", padx=8)
        ctk.CTkButton(bar, text="Search", width=80, height=30, command=self.search).pack(side="left")
        self.info = ctk.CTkLabel(self, text="", anchor="w", text_color=T.TEXT_TERT)
        self.info.pack(fill="x", padx=12)
        self.list = tk.Listbox(self, bg=T.BG_ELEV, fg=T.TEXT, selectbackground=T.BLUE, bd=0, highlightthickness=0,
                               font=(T.mono_family(), 10), activestyle="none")
        self.list.pack(fill="both", expand=True, padx=10, pady=8)
        self.hits: List[Tuple[str, int]] = []
        self.entry.bind("<Return>", lambda e: self.search())
        self.list.bind("<Double-Button-1>", lambda e: self._open())
        self.list.bind("<Return>", lambda e: self._open())
        self.after(100, self.entry.focus_force)

    def search(self):
        q = self.var.get()
        if not q:
            return
        try:
            rx = re.compile(q if self.regex.get() else re.escape(q), re.IGNORECASE)
        except re.error as e:
            self.info.configure(text=f"bad regex: {e}")
            return
        ws = self.app.current_workspace_path
        self.list.delete(0, "end")
        self.hits = []
        self.info.configure(text="Searching…")

        def work():
            found = []
            for rel in em.list_files(ws, 3000):
                p = os.path.join(ws, rel)
                try:
                    if os.path.getsize(p) > em.LARGE_BYTES:
                        continue
                    with open(p, "rb") as f:
                        if em.is_binary(f.read(4096)):
                            continue
                    with open(p, "r", encoding="utf-8", errors="replace") as f:
                        for n, line in enumerate(f, 1):
                            if rx.search(line):
                                found.append((rel, n, line.strip()[:140]))
                                if len(found) >= 500:
                                    raise StopIteration
                except StopIteration:
                    break
                except OSError:
                    continue
            self.after(0, lambda: self._show(found))
        threading.Thread(target=work, daemon=True).start()

    def _show(self, found):
        self.hits = [(r, n) for r, n, _ in found]
        for r, n, t in found:
            self.list.insert("end", f"{r}:{n}   {t}")
        self.info.configure(text=f"{len(found)} match(es)" + (" (first 500)" if len(found) >= 500 else ""))

    def _open(self):
        cur = self.list.curselection()
        if cur:
            rel, n = self.hits[cur[0]]
            self.app.open_file_in_editor(os.path.join(self.app.current_workspace_path, rel), line=n)
