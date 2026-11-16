"""The Editor view: file tabs, breadcrumb, line numbers, syntax colours, minimap, find/replace,
status strip, agent-awareness and the large/binary/external-change guards. Pure logic lives in
editor_model.py; this module is the Tk widget. File reads/writes run on worker threads."""
from __future__ import annotations

import difflib
import os
import queue
import re
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from typing import Callable, Dict, List, Optional

import customtkinter as ctk

import branding
import editor_model as em
import theme as T

KEYWORDS = {
    "py": "False None True and as assert async await break class continue def del elif else except finally for from "
          "global if import in is lambda nonlocal not or pass raise return try while with yield self",
    "js": "async await break case catch class const continue default delete do else export extends false finally for "
          "from function if import in instanceof interface let new null of return static super switch this throw true "
          "try type typeof undefined var void while yield enum implements readonly",
    "css": "important",
    "json": "true false null",
}
FAMILY = {"Python": "py", "JavaScript": "js", "JavaScript React": "js", "TypeScript": "js",
          "TypeScript React": "js", "JSON": "json", "HTML": "html", "SVG": "html", "XML": "html", "CSS": "css",
          "Markdown": "md"}


def _kw(words: str) -> str:
    return r"\b(?:" + "|".join(words.split()) + r")\b"


def _rules(fam: str):
    num = r"\b\d+(?:\.\d+)?\b"
    if fam == "py":
        return [("comment", r"#[^\n]*"), ("string", r'"""[\s\S]*?"""|\'\'\'[\s\S]*?\'\'\'|"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\''),
                ("keyword", _kw(KEYWORDS["py"])), ("number", num), ("func", r"(?<=\bdef )\w+|(?<=\bclass )\w+")]
    if fam == "js":
        return [("comment", r"//[^\n]*|/\*[\s\S]*?\*/"),
                ("string", r'"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'|`(?:\\.|[^`\\])*`'),
                ("keyword", _kw(KEYWORDS["js"])), ("number", num), ("tag", r"</?[A-Z][\w.]*")]
    if fam == "css":
        return [("comment", r"/\*[\s\S]*?\*/"), ("string", r'"[^"\n]*"|\'[^\'\n]*\''),
                ("tag", r"(?<![\w-])[.#][\w-]+"), ("func", r"--[\w-]+|[\w-]+(?=\s*:)"),
                ("number", r"#[0-9a-fA-F]{3,8}\b|\b\d+(?:\.\d+)?(?:px|rem|em|%|vh|vw|s|ms)?\b")]
    if fam == "html":
        return [("comment", r"<!--[\s\S]*?-->"), ("tag", r"</?[a-zA-Z][\w:-]*|/?>"),
                ("string", r'"[^"\n]*"|\'[^\'\n]*\''), ("func", r"\b[\w:-]+(?==)")]
    if fam == "json":
        return [("func", r'"(?:\\.|[^"\\\n])*"(?=\s*:)'), ("string", r'"(?:\\.|[^"\\\n])*"'),
                ("keyword", _kw(KEYWORDS["json"])), ("number", r"-?\b\d+(?:\.\d+)?(?:[eE][+-]?\d+)?\b")]
    if fam == "md":
        return [("keyword", r"^#{1,6} [^\n]*"), ("string", r"`[^`\n]+`"), ("func", r"\*\*[^*\n]+\*\*")]
    return []


TAG_COLOURS = {"comment": "#6B7280", "string": "#7EE787", "keyword": "#FF7B72", "number": "#79C0FF",
               "func": "#D2A8FF", "tag": "#79C0FF"}
BRACKETS = {"(": ")", "[": "]", "{": "}"}


def reveal_in_explorer(path: str) -> None:
    try:
        if sys.platform == "win32":
            subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", path])
        else:
            subprocess.Popen(["xdg-open", os.path.dirname(path)])
    except OSError:
        pass


class CodeEditor(ctk.CTkFrame):
    def __init__(self, master, app, workspace: Callable[[], str], recent: Callable[[], List[str]] = lambda: [],
                 owners: Callable[[], dict] = lambda: {}, branch: Callable[[], str] = lambda: "",
                 on_status: Callable[[], None] = lambda: None):
        super().__init__(master, fg_color=T.BG_APP, corner_radius=0)
        self.app, self.workspace, self.recent, self.owners, self.branch = app, workspace, recent, owners, branch
        self.on_status = on_status
        self.docs: Dict[str, em.Doc] = {}
        self.order: List[str] = []
        self.current: Optional[str] = None
        self.preview_path: Optional[str] = None
        self.wrap = False
        self.minimap_on = True
        self._view_state: Dict[str, tuple] = {}
        self._hl_job = None
        self._find_matches: List[tuple] = []
        self.confirm_unsaved: Callable[[str], Optional[bool]] = self._ask_unsaved   # True=save, False=discard, None=cancel
        self._q: queue.SimpleQueue = queue.SimpleQueue()      # worker threads -> main thread
        self._build()
        self.after(40, self._drain)
        self.after(1500, self._poll_disk)

    def _drain(self):
        while True:
            try:
                fn = self._q.get_nowait()
            except queue.Empty:
                break
            try:
                fn()
            except Exception:                   # report like any Tk callback error; never kill the loop
                self.winfo_toplevel().report_callback_exception(*sys.exc_info())
        try:
            self.after(40, self._drain)
        except tk.TclError:
            pass

    # ── layout ──────────────────────────────────────────────────────────────────────
    def _build(self):
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(3, weight=1)
        # tab strip: a canvas so overflow scrolls with the mouse wheel and there is no scrollbar
        strip = tk.Canvas(self, height=34, bg=T.BG_SIDE, highlightthickness=0, bd=0)
        strip.grid(row=0, column=0, sticky="ew")
        self.tabbar = ctk.CTkFrame(strip, fg_color=T.BG_SIDE, corner_radius=0, height=34)
        strip.create_window(0, 0, window=self.tabbar, anchor="nw")
        self.tabbar.bind("<Configure>", lambda e: strip.configure(scrollregion=(0, 0, e.width, 34)))
        strip.bind("<MouseWheel>", lambda e: strip.xview_scroll(-1 if e.delta > 0 else 1, "units"))
        self.tabstrip = strip
        crumb = ctk.CTkFrame(self, fg_color=T.BG_APP, height=26, corner_radius=0)
        crumb.grid(row=1, column=0, sticky="ew")
        crumb.grid_columnconfigure(0, weight=1)
        self.crumb_lbl = ctk.CTkLabel(crumb, text="", anchor="w", text_color=T.TEXT_SEC,
                                      font=ctk.CTkFont(family=T.ui_family(), size=11))
        self.crumb_lbl.grid(row=0, column=0, sticky="ew", padx=12)
        self.owner_lbl = ctk.CTkLabel(crumb, text="", text_color=T.PURPLE, font=ctk.CTkFont(size=11))
        self.owner_lbl.grid(row=0, column=1, padx=8)
        self.banner = ctk.CTkFrame(self, fg_color="#3A2A0A", corner_radius=0)
        self.banner.grid(row=2, column=0, sticky="ew")
        self.banner_lbl = ctk.CTkLabel(self.banner, text="", anchor="w", text_color=T.ORANGE,
                                       font=ctk.CTkFont(size=12))
        self.banner_lbl.pack(side="left", padx=12, pady=4)
        self.banner_btns = ctk.CTkFrame(self.banner, fg_color="transparent")
        self.banner_btns.pack(side="right", padx=8)
        self.banner.grid_remove()

        body = ctk.CTkFrame(self, fg_color=T.BG_ELEV, corner_radius=0)
        body.grid(row=3, column=0, sticky="nsew")
        body.grid_rowconfigure(0, weight=1)
        body.grid_columnconfigure(1, weight=1)
        self.body = body
        mono = ctk.CTkFont(family=T.mono_family(), size=12)
        self.gutter = tk.Canvas(body, width=56, bg=T.BG_ELEV, highlightthickness=0, bd=0)
        self.gutter.grid(row=0, column=0, sticky="ns")
        self.text = tk.Text(body, wrap="none", undo=True, maxundo=-1, bg=T.BG_ELEV, fg=T.TEXT, bd=0,
                            insertbackground=T.TEXT, selectbackground="#1F3A5F", highlightthickness=0,
                            font=mono, padx=8, pady=4,
                            tabs=("0.5c",), spacing1=1)
        self.text.grid(row=0, column=1, sticky="nsew")
        self.minimap = tk.Canvas(body, width=70, bg=T.BG_ELEV, highlightthickness=0, bd=0)
        self.minimap.grid(row=0, column=2, sticky="ns")
        self.vsb = ctk.CTkScrollbar(body, command=self._yview)
        self.vsb.grid(row=0, column=3, sticky="ns")
        self.hsb = ctk.CTkScrollbar(body, orientation="horizontal", command=self.text.xview)
        self.hsb.grid(row=1, column=0, columnspan=3, sticky="ew")
        self.text.configure(yscrollcommand=self._on_yscroll, xscrollcommand=self.hsb.set)
        for name, col in TAG_COLOURS.items():
            self.text.tag_configure(name, foreground=col)
        self.text.tag_configure("bracket", background="#2D4A6B")
        self.text.tag_configure("find", background="#5A4B0B")
        self.text.tag_configure("find_cur", background="#9A7B0B", foreground="#FFFFFF")
        self.text.tag_configure("agent_line", background="#14301F")
        self.text.tag_raise("sel")
        self.text.bind("<<Modified>>", self._on_modified)
        self.text.bind("<KeyRelease>", lambda e: self._after_cursor(), add="+")
        self.text.bind("<ButtonRelease-1>", lambda e: self._after_cursor(), add="+")
        self.text.bind("<Control-a>", lambda e: (self.select_all(), "break")[1])
        self.text.bind("<Tab>", self._on_tab)
        self.text.bind("<Button-3>", self._context_menu)
        self.text.bind("<Configure>", lambda e: self._redraw_side(), add="+")
        self.gutter.bind("<Button-1>", lambda e: None)

        self.findbar = ctk.CTkFrame(self, fg_color=T.BG_SIDE, corner_radius=0)
        self.findbar.grid(row=4, column=0, sticky="ew")
        self._build_findbar()
        self.findbar.grid_remove()

        self.status = ctk.CTkFrame(self, fg_color=T.BG_SIDE, height=24, corner_radius=0)
        self.status.grid(row=5, column=0, sticky="ew")
        self.status_lbl = ctk.CTkLabel(self.status, text="", anchor="w", text_color=T.TEXT_SEC,
                                       font=ctk.CTkFont(family=T.ui_family(), size=11))
        self.status_lbl.pack(side="left", padx=12)

        self.empty = ctk.CTkFrame(self, fg_color=T.BG_APP, corner_radius=0)
        self.empty.grid(row=0, column=0, rowspan=4, sticky="nsew")
        self._build_empty()
        self.show_empty(True)

    def _build_findbar(self):
        f = self.findbar
        self.find_var, self.repl_var = tk.StringVar(), tk.StringVar()
        self.re_var, self.case_var = tk.BooleanVar(), tk.BooleanVar()
        ent = dict(height=26, fg_color=T.BG_ELEV_2, border_color=T.BORDER, border_width=1)
        self.find_entry = ctk.CTkEntry(f, textvariable=self.find_var, placeholder_text="Find", width=220, **ent)
        self.find_entry.grid(row=0, column=0, padx=(10, 4), pady=4)
        self.repl_entry = ctk.CTkEntry(f, textvariable=self.repl_var, placeholder_text="Replace", width=200, **ent)
        self.repl_entry.grid(row=0, column=1, padx=4)
        for i, (t, cmd) in enumerate((("↑", lambda: self.find_next(-1)), ("↓", lambda: self.find_next(1)),
                                      ("Replace", self.replace_one), ("All", self.replace_all))):
            ctk.CTkButton(f, text=t, width=30 if len(t) == 1 else 62, height=26, fg_color=T.BG_ELEV_2,
                          hover_color=T.BG_HOVER, text_color=T.TEXT_SEC, command=cmd).grid(row=0, column=2 + i, padx=2)
        ctk.CTkCheckBox(f, text="Regex", variable=self.re_var, width=60, checkbox_width=16, checkbox_height=16,
                        command=self._refresh_find, text_color=T.TEXT_SEC).grid(row=0, column=6, padx=6)
        ctk.CTkCheckBox(f, text="Aa", variable=self.case_var, width=40, checkbox_width=16, checkbox_height=16,
                        command=self._refresh_find, text_color=T.TEXT_SEC).grid(row=0, column=7, padx=2)
        self.find_info = ctk.CTkLabel(f, text="", text_color=T.TEXT_TERT, font=ctk.CTkFont(size=11))
        self.find_info.grid(row=0, column=8, padx=8)
        ctk.CTkButton(f, text="✕", width=26, height=26, fg_color="transparent", hover_color=T.BG_HOVER,
                      text_color=T.TEXT_SEC, command=self.hide_find).grid(row=0, column=9, padx=6)
        self.find_entry.bind("<Return>", lambda e: (self.find_next(1), "break")[1])
        self.find_entry.bind("<Shift-Return>", lambda e: (self.find_next(-1), "break")[1])
        self.find_entry.bind("<Escape>", lambda e: self.hide_find())
        self.find_var.trace_add("write", lambda *a: self._refresh_find())

    def _build_empty(self):
        for w in self.empty.winfo_children():
            w.destroy()
        box = ctk.CTkFrame(self.empty, fg_color="transparent")
        box.place(relx=0.5, rely=0.42, anchor="center")
        img = branding.logo(72)
        ctk.CTkLabel(box, text="" if img else "⬢", image=img, text_color=T.BLUE,
                     font=ctk.CTkFont(size=40)).pack()
        ctk.CTkLabel(box, text="No file open", text_color=T.TEXT,
                     font=ctk.CTkFont(family=T.ui_family(), size=18, weight="bold")).pack(pady=(4, 10))
        ctk.CTkButton(box, text="Open Folder…", width=160, fg_color=T.BLUE, hover_color="#3B9BFF",
                      command=lambda: self.app.run_action("file.open_folder")).pack(pady=4)
        rec = [p for p in self.recent() if os.path.isfile(p)][:6]
        if rec:
            ctk.CTkLabel(box, text="Recent files", text_color=T.TEXT_SEC, font=ctk.CTkFont(size=12)
                         ).pack(pady=(14, 2))
            for p in rec:
                b = ctk.CTkButton(box, text=os.path.basename(p), width=260, height=26, anchor="w",
                                  fg_color="transparent", hover_color=T.BG_HOVER, text_color=T.BLUE,
                                  command=lambda p=p: self.open_file(p))
                b.pack()
        ctk.CTkLabel(box, text="Ctrl+P  Go to File     Ctrl+S  Save     Ctrl+F  Find     Ctrl+Shift+P  Commands",
                     text_color=T.TEXT_TERT, font=ctk.CTkFont(size=11)).pack(pady=(18, 0))

    def show_empty(self, on: bool):
        if on:
            self._build_empty()
            self.empty.grid()
            self.empty.lift()
        else:
            self.empty.grid_remove()

    # ── scrolling / gutter / minimap ───────────────────────────────────────────────────
    def _yview(self, *a):
        self.text.yview(*a)
        self._redraw_side()

    def _on_yscroll(self, lo, hi):
        self.vsb.set(lo, hi)
        self._redraw_side()

    def _redraw_side(self):
        self.gutter.delete("all")
        doc = self.doc
        marks = set(doc.changed_lines) if doc else set()
        i = self.text.index("@0,0")
        while True:
            info = self.text.dlineinfo(i)
            if info is None:
                break
            y = info[1]
            ln = int(i.split(".")[0])
            self.gutter.create_text(44, y + 2, anchor="ne", text=str(ln), fill=T.TEXT_TERT,
                                    font=("Consolas", 10))
            if ln in marks:
                self.gutter.create_rectangle(50, y, 54, y + info[3], fill=T.GREEN, width=0)
            nxt = self.text.index(f"{i}+1line")
            if nxt == i:
                break
            i = nxt
        if self.minimap_on:
            self._draw_minimap()

    def _draw_minimap(self):
        mm = self.minimap
        mm.delete("all")
        total = int(self.text.index("end-1c").split(".")[0])
        h = max(mm.winfo_height(), 1)
        step = max(1, total // max(1, h // 2))
        scale = h / max(total, 1)
        scale = min(scale, 2.0)
        for ln in range(1, total + 1, step):
            line = self.text.get(f"{ln}.0", f"{ln}.end")
            if line.strip():
                indent = (len(line) - len(line.lstrip())) * 1.2
                mm.create_line(4 + indent, ln * scale, min(66, 4 + indent + len(line.strip()) * 0.6), ln * scale,
                               fill="#3B4252")
        lo, hi = self.text.yview()
        mm.create_rectangle(0, lo * total * scale, 70, hi * total * scale, outline="", fill="#FFFFFF",
                            stipple="gray12")

    def toggle_minimap(self):
        self.minimap_on = not self.minimap_on
        self.minimap.grid() if self.minimap_on else self.minimap.grid_remove()
        self._redraw_side()

    def toggle_wrap(self):
        self.wrap = not self.wrap
        self.text.configure(wrap="word" if self.wrap else "none")
        self.hsb.grid_remove() if self.wrap else self.hsb.grid()
        self._redraw_side()

    # ── documents ────────────────────────────────────────────────────────────────────
    @property
    def doc(self) -> Optional[em.Doc]:
        return self.docs.get(self.current) if self.current else None

    def open_file(self, path: str, line: Optional[int] = None, preview: bool = False) -> None:
        """Read the file on a worker thread, then show it. Refusals are explained in a banner."""
        path = os.path.normpath(str(path))
        if path in self.docs:
            if not preview and path == self.preview_path:
                self.preview_path = None
                self._render_tabs()
            self._switch(path, line)
            return

        def work():
            try:
                res = em.load(path)
            except em.FileRefused as e:
                msg = str(e)
                self._q.put(lambda: self._refused(msg))
                return
            except OSError as e:
                msg = f"Could not open {os.path.basename(path)}: {e}"
                self._q.put(lambda: self._refused(msg))
                return
            self._q.put(lambda: self._opened(res, line, preview))
        threading.Thread(target=work, daemon=True).start()

    def _refused(self, msg: str):
        self._banner(msg, [("Dismiss", self._hide_banner)], colour="#3A1010", fg=T.RED)
        if not self.docs:
            self.show_empty(True)
            self.banner.lift()

    def _opened(self, doc: em.Doc, line, preview: bool):
        if doc.path in self.docs:
            return self._switch(doc.path, line)
        rel = os.path.relpath(doc.path, self.workspace()).replace("\\", "/") if em.within(doc.path, self.workspace()) else ""
        doc.owner = em.owner_of(rel, self.owners()) if rel else ""
        if preview and self.preview_path in self.docs and not self.docs[self.preview_path].dirty:
            self._drop(self.preview_path)
        self.docs[doc.path] = doc
        self.order.append(doc.path)
        self.preview_path = doc.path if preview else self.preview_path
        self._switch(doc.path, line)

    def _drop(self, path: str):
        self.docs.pop(path, None)
        if path in self.order:
            self.order.remove(path)
        if self.preview_path == path:
            self.preview_path = None

    def _store_view(self):
        d = self.doc
        if d is not None:
            if not d.readonly:
                d.text = self.text.get("1.0", "end-1c")
            self._view_state[d.path] = (self.text.index("insert"), self.text.yview()[0])

    def _switch(self, path: str, line=None, store: bool = True):
        if store:
            self._store_view()
        self.current = path
        d = self.docs[path]
        self.show_empty(False)
        self.text.configure(state="normal")
        self._loading = True
        self.text.delete("1.0", "end")
        self.text.insert("1.0", d.text)
        self.text.edit_reset()
        self.text.edit_modified(False)
        self._loading = False
        self.text.configure(state="disabled" if d.readonly else "normal")
        pos, y = self._view_state.get(path, ("1.0", 0.0))
        self.text.mark_set("insert", pos)
        self.text.yview_moveto(y)
        if line:
            self.goto_line(line)
        self._set_agent_lines(d)
        self._render_tabs()
        self._crumb()
        self._rehighlight(immediate=True)
        self._banner_for(d)
        self._redraw_side()
        self._status()
        self.text.focus_set()
        self.on_status()

    def _set_agent_lines(self, d: em.Doc):
        self.text.tag_remove("agent_line", "1.0", "end")
        for ln in d.changed_lines[:2000]:
            self.text.tag_add("agent_line", f"{ln}.0", f"{ln}.end+1c")

    def goto_line(self, n: int, col: int = 0):
        total = int(self.text.index("end-1c").split(".")[0])
        n = max(1, min(int(n), total))
        self.text.mark_set("insert", f"{n}.{col}")
        self.text.see(f"{n}.0")
        self._after_cursor()

    # ── tabs ─────────────────────────────────────────────────────────────────────────
    def _render_tabs(self):
        for w in self.tabbar.winfo_children():
            w.destroy()
        for p in self.order:
            d = self.docs[p]
            active = p == self.current
            fr = ctk.CTkFrame(self.tabbar, fg_color=T.BG_ELEV if active else T.BG_SIDE, corner_radius=0, height=34)
            fr.pack(side="left", padx=(0, 1))
            label = os.path.basename(p) + ("  ●" if d.dirty else "") + ("  \U0001F512" if d.locked_by else "") \
                + ("  ⟳" if d.disk_changed() and not d.locked_by else "")
            font = ctk.CTkFont(family=T.ui_family(), size=12, slant="italic" if p == self.preview_path else "roman")
            b = ctk.CTkLabel(fr, text=label, text_color=T.TEXT if active else T.TEXT_SEC, font=font, cursor="hand2")
            b.pack(side="left", padx=(12, 4), pady=6)
            x = ctk.CTkLabel(fr, text="✕", width=18, text_color=T.TEXT_TERT, cursor="hand2",
                             font=ctk.CTkFont(size=11))
            x.pack(side="left", padx=(0, 8))
            for w in (fr, b):
                w.bind("<Button-1>", lambda e, p=p: (self._switch(p), self._drag_start(p, e)))
                w.bind("<B1-Motion>", lambda e, p=p: self._drag_move(p, e))
                w.bind("<Double-Button-1>", lambda e, p=p: self._pin(p))
                w.bind("<Button-2>", lambda e, p=p: self.close_file(p))
            x.bind("<Button-1>", lambda e, p=p: self.close_file(p))
            x.bind("<Enter>", lambda e, w=x: w.configure(text_color=T.TEXT))
            x.bind("<Leave>", lambda e, w=x: w.configure(text_color=T.TEXT_TERT))

    def _pin(self, p):
        if self.preview_path == p:
            self.preview_path = None
            self._render_tabs()

    def _drag_start(self, p, e):
        self._drag = (p, e.x_root)

    def _drag_move(self, p, e):
        """Drag a tab left/right past its neighbour to reorder."""
        if not getattr(self, "_drag", None) or self._drag[0] != p:
            return
        dx = e.x_root - self._drag[1]
        if abs(dx) > 90:
            i = self.order.index(p)
            j = max(0, min(len(self.order) - 1, i + (1 if dx > 0 else -1)))
            self.order.insert(j, self.order.pop(i))
            self._drag = (p, e.x_root)
            self._render_tabs()

    def _ask_unsaved(self, name: str) -> Optional[bool]:
        from tkinter import messagebox
        return messagebox.askyesnocancel("Unsaved changes", f"Save changes to {name} before closing?", parent=self)

    def close_file(self, path: Optional[str] = None) -> bool:
        path = path or self.current
        if not path or path not in self.docs:
            return True
        if path == self.current:
            self._store_view()
        d = self.docs[path]
        if d.dirty:
            choice = self.confirm_unsaved(os.path.basename(path))
            if choice is None:
                return False
            if choice:
                try:
                    em.save(d)
                except Exception as e:
                    self._refused(f"Save failed: {e}")
                    return False
        i = self.order.index(path)
        self._drop(path)
        if self.current == path:
            self.current = None
            if self.order:
                self._switch(self.order[min(i, len(self.order) - 1)])
            else:
                self.text.configure(state="normal")
                self.text.delete("1.0", "end")
                self.show_empty(True)
                self._render_tabs()
                self._crumb()
                self._status()
                self._hide_banner()
        else:
            self._render_tabs()
        self.on_status()
        return True

    def close_all(self) -> bool:
        for p in list(self.order):
            if not self.close_file(p):
                return False
        return True

    def next_tab(self, step: int = 1):
        if len(self.order) > 1 and self.current in self.order:
            self._switch(self.order[(self.order.index(self.current) + step) % len(self.order)])

    def has_dirty(self) -> bool:
        self._store_view()
        return any(d.dirty for d in self.docs.values())

    # ── saving ───────────────────────────────────────────────────────────────────────
    def save(self) -> bool:
        d = self.doc
        if d is None:
            return False
        if d.readonly:
            self._refused("Read-only: " + (d.note or "this file can't be saved."))
            return False
        try:
            em.save(d, self.text.get("1.0", "end-1c"))
        except Exception as e:
            self._refused(f"Save failed: {e}")
            return False
        self._hide_banner()
        self._render_tabs()
        self._status()
        self.on_status()
        return True

    def save_all(self) -> int:
        self._store_view()
        n = 0
        for d in self.docs.values():
            if d.dirty:
                try:
                    em.save(d)
                    n += 1
                except Exception:
                    pass
        self._render_tabs()
        self._status()
        return n

    # ── modification, cursor, highlight ─────────────────────────────────────────────────
    def _on_modified(self, _e=None):
        if getattr(self, "_loading", False) or not self.text.edit_modified():
            return
        self.text.edit_modified(False)
        d = self.doc
        if d is None or d.readonly:
            return
        d.text = self.text.get("1.0", "end-1c")
        self._render_tabs()
        self._rehighlight()
        self._redraw_side()
        self._status()
        self.on_status()

    def _after_cursor(self):
        self._match_bracket()
        self._status()
        self._redraw_side()

    def _on_tab(self, e):
        d = self.doc
        if d is None or d.readonly:
            return "break"
        self.text.insert("insert", "\t" if d.indent == "Tabs" else " " * int(d.indent.split(": ")[-1]))
        return "break"

    def _rehighlight(self, immediate: bool = False):
        if self._hl_job:
            self.after_cancel(self._hl_job)
            self._hl_job = None
        if immediate:
            self._highlight()
        else:
            self._hl_job = self.after(150, self._highlight)

    def _highlight(self):
        self._hl_job = None
        d = self.doc
        for t in TAG_COLOURS:
            self.text.tag_remove(t, "1.0", "end")
        if d is None:
            return
        rules = _rules(FAMILY.get(d.language, ""))
        if not rules:
            return
        text = self.text.get("1.0", "end-1c")
        if len(text) > 250_000:                          # very big: colour only what is on screen
            first = int(self.text.index("@0,0").split(".")[0])
            last = int(self.text.index(f"@0,{self.text.winfo_height()}").split(".")[0])
            a, b = max(1, first - 100), last + 100
            offset = len(self.text.get("1.0", f"{a}.0"))
            text = self.text.get(f"{a}.0", f"{b}.end")
        else:
            offset = 0
        rx = re.compile("|".join(f"(?P<{n}>{p})" for n, p in rules), re.MULTILINE)
        base = f"1.0+{offset}c"
        for m in rx.finditer(text):
            kind = m.lastgroup
            self.text.tag_add(kind, f"{base}+{m.start()}c", f"{base}+{m.end()}c")

    def _match_bracket(self):
        self.text.tag_remove("bracket", "1.0", "end")
        for idx in ("insert", "insert-1c"):
            ch = self.text.get(idx)
            if ch in BRACKETS or ch in BRACKETS.values():
                fwd = ch in BRACKETS
                pair = BRACKETS[ch] if fwd else {v: k for k, v in BRACKETS.items()}[ch]
                depth, pos = 0, self.text.index(idx)
                chunk = self.text.get(pos, f"{pos}+6000c") if fwd else self.text.get(f"{pos}-6000c", f"{pos}+1c")
                seq = chunk if fwd else chunk[::-1]
                for i, c in enumerate(seq):
                    if c == ch:
                        depth += 1
                    elif c == pair:
                        depth -= 1
                        if depth == 0:
                            off = i if fwd else -i
                            other = self.text.index(f"{pos}+{off}c")
                            self.text.tag_add("bracket", pos, f"{pos}+1c")
                            self.text.tag_add("bracket", other, f"{other}+1c")
                            return
                return

    # ── selection helpers (Selection menu) ────────────────────────────────────────────
    def select_all(self):
        self.text.tag_add("sel", "1.0", "end-1c")
        self.text.mark_set("insert", "end-1c")
        return "break"

    def expand_selection(self):
        try:
            a, b = self.text.index("sel.first"), self.text.index("sel.last")
        except tk.TclError:
            self.text.tag_add("sel", "insert wordstart", "insert wordend")
            return
        if self.text.compare(a, "==", f"{a} linestart") and self.text.compare(b, ">=", f"{b} lineend"):
            self.select_all()
        else:
            self.text.tag_remove("sel", "1.0", "end")
            self.text.tag_add("sel", f"{a} linestart", f"{b} lineend")

    def select_next_occurrence(self):
        """Ctrl+D: select the word, then the next occurrence of the selection (single selection)."""
        try:
            sel = self.text.get("sel.first", "sel.last")
            start = self.text.index("sel.last")
        except tk.TclError:
            self.text.tag_add("sel", "insert wordstart", "insert wordend")
            return
        pos = self.text.search(sel, start, "end", exact=True) or self.text.search(sel, "1.0", start, exact=True)
        if pos:
            self.text.tag_remove("sel", "1.0", "end")
            self.text.tag_add("sel", pos, f"{pos}+{len(sel)}c")
            self.text.mark_set("insert", f"{pos}+{len(sel)}c")
            self.text.see(pos)

    # ── find / replace ────────────────────────────────────────────────────────────────
    def show_find(self, replace: bool = False):
        self.findbar.grid()
        self.repl_entry.grid() if replace else self.repl_entry.grid_remove()
        try:
            sel = self.text.get("sel.first", "sel.last")
            if sel and "\n" not in sel:
                self.find_var.set(sel)
        except tk.TclError:
            pass
        self.find_entry.focus_set()
        self.find_entry.select_range(0, "end")
        self._refresh_find()

    def hide_find(self):
        self.findbar.grid_remove()
        self.text.tag_remove("find", "1.0", "end")
        self.text.tag_remove("find_cur", "1.0", "end")
        self.text.focus_set()

    def _pattern(self):
        q = self.find_var.get()
        if not q:
            return None
        try:
            return re.compile(q if self.re_var.get() else re.escape(q), 0 if self.case_var.get() else re.IGNORECASE)
        except re.error as e:
            self.find_info.configure(text=f"bad regex: {e}"[:40])
            return None

    def _refresh_find(self):
        self.text.tag_remove("find", "1.0", "end")
        self.text.tag_remove("find_cur", "1.0", "end")
        self._find_matches = []
        rx = self._pattern()
        if rx is None:
            if not self.find_var.get():
                self.find_info.configure(text="")
            return
        text = self.text.get("1.0", "end-1c")
        for m in rx.finditer(text):
            if m.end() == m.start():
                continue
            self._find_matches.append((m.start(), m.end()))
            if len(self._find_matches) >= 5000:
                break
        for a, b in self._find_matches:
            self.text.tag_add("find", f"1.0+{a}c", f"1.0+{b}c")
        self.find_info.configure(text=f"{len(self._find_matches)} found")

    def find_next(self, direction: int = 1):
        self._refresh_find()
        if not self._find_matches:
            return
        cur = len(self.text.get("1.0", "insert"))
        if direction > 0:
            nxt = next((m for m in self._find_matches if m[0] >= cur), self._find_matches[0])
        else:
            nxt = next((m for m in reversed(self._find_matches) if m[1] < cur), self._find_matches[-1])
        a, b = nxt
        self.text.tag_remove("find_cur", "1.0", "end")
        self.text.tag_add("find_cur", f"1.0+{a}c", f"1.0+{b}c")
        self.text.mark_set("insert", f"1.0+{b}c" if direction > 0 else f"1.0+{a}c")
        self.text.see(f"1.0+{a}c")
        self._redraw_side()

    def replace_one(self):
        d = self.doc
        if d is None or d.readonly or not self._find_matches:
            return
        rx = self._pattern()
        cur = len(self.text.get("1.0", "insert"))
        m = next((m for m in self._find_matches if m[0] <= cur <= m[1] or m[0] >= cur), self._find_matches[0])
        old = self.text.get(f"1.0+{m[0]}c", f"1.0+{m[1]}c")
        new = rx.sub(self.repl_var.get(), old, count=1) if self.re_var.get() else self.repl_var.get()
        self.text.delete(f"1.0+{m[0]}c", f"1.0+{m[1]}c")
        self.text.insert(f"1.0+{m[0]}c", new)
        self.text.mark_set("insert", f"1.0+{m[0] + len(new)}c")
        self._refresh_find()
        self.find_next(1)

    def replace_all(self) -> int:
        d = self.doc
        rx = self._pattern()
        if d is None or d.readonly or rx is None:
            return 0
        text = self.text.get("1.0", "end-1c")
        repl = self.repl_var.get()
        new, n = rx.subn(repl if self.re_var.get() else repl.replace("\\", "\\\\"), text)
        if n:
            self.text.delete("1.0", "end")
            self.text.insert("1.0", new)
        self._refresh_find()
        self.find_info.configure(text=f"{n} replaced")
        return n

    # ── status strip / breadcrumb ──────────────────────────────────────────────────────
    def status_text(self) -> str:
        d = self.doc
        if d is None:
            return "No file open"
        line, col = self.text.index("insert").split(".")
        try:
            sel = len(self.text.get("sel.first", "sel.last"))
        except tk.TclError:
            sel = 0
        bits = [f"Ln {line}, Col {int(col) + 1}" + (f" ({sel} selected)" if sel else ""), d.language, d.indent,
                d.encoding, d.eol]
        br = self.branch()
        if br:
            bits.append("⎇ " + br)
        if d.readonly:
            bits.append("READ-ONLY")
        return "   ·   ".join(bits)

    def _status(self):
        self.status_lbl.configure(text=self.status_text())

    def _crumb(self):
        d = self.doc
        if d is None:
            self.crumb_lbl.configure(text="")
            self.owner_lbl.configure(text="")
            return
        ws = self.workspace()
        rel = os.path.relpath(d.path, ws) if em.within(d.path, ws) else d.path
        self.crumb_lbl.configure(text="  ›  ".join(Path(rel).parts))
        self.owner_lbl.configure(text=(f"owned by agent: {d.owner}" if d.owner else ""))

    # ── banners: agent lock, external change, large file ────────────────────────────────
    def _banner(self, text: str, buttons, colour="#3A2A0A", fg=None):
        self.banner.configure(fg_color=colour)
        self.banner_lbl.configure(text=text, text_color=fg or T.ORANGE)
        for w in self.banner_btns.winfo_children():
            w.destroy()
        for label, cmd in buttons:
            ctk.CTkButton(self.banner_btns, text=label, width=84, height=24, fg_color=T.BG_ELEV_2,
                          hover_color=T.BG_HOVER, text_color=T.TEXT, command=cmd).pack(side="left", padx=3, pady=3)
        self.banner.grid()

    def _hide_banner(self):
        self.banner.grid_remove()

    def _banner_for(self, d: em.Doc):
        if d.locked_by:
            self._banner(f"\U0001F512 Agent '{d.locked_by}' is writing this file. Editing is disabled until it finishes.",
                         [("Open in Diff View", self.open_in_diff)], colour="#102A3A", fg=T.BLUE)
            self.text.configure(state="disabled")
        elif d.note:
            self._banner(d.note, [("Dismiss", self._hide_banner)])
        elif d.disk_changed():
            self._external_banner(d)
        else:
            self._hide_banner()

    def _external_banner(self, d: em.Doc):
        if d.disk_deleted():
            self._banner("This file was deleted on disk.", [("Keep open", self._hide_banner)], "#3A1010", T.RED)
            return
        self._banner("This file changed on disk" + (" (you have unsaved edits)." if d.dirty else "."),
                     [("Reload", self.reload_current), ("Compare", self.compare_current),
                      ("Keep mine", self.keep_mine)])

    def reload_current(self):
        d = self.doc
        if d is None:
            return
        try:
            fresh = em.reload(d)
        except em.FileRefused as e:
            self._refused(str(e))
            return
        self.docs[d.path] = fresh
        self._view_state.pop(d.path, None)
        self._switch(d.path, store=False)          # never write the stale buffer over the fresh doc

    def keep_mine(self):
        d = self.doc
        if d is not None and os.path.exists(d.path):
            d.sig = em.file_sig(d.path)         # accept the on-disk version as seen; our save will overwrite it
        self._hide_banner()
        self._render_tabs()

    def compare_current(self):
        d = self.doc
        if d is None:
            return
        try:
            disk = em.load(d.path).text
        except em.FileRefused as e:
            self._refused(str(e))
            return
        mine = self.text.get("1.0", "end-1c")
        diff = "".join(difflib.unified_diff(mine.splitlines(True), disk.splitlines(True),
                                            "your version", "on disk", n=3)) or "(identical)"
        win = ctk.CTkToplevel(self)
        win.title(f"Compare — {os.path.basename(d.path)}")
        win.geometry("760x520")
        win.configure(fg_color=T.BG_APP)
        box = ctk.CTkTextbox(win, font=ctk.CTkFont(family=T.mono_family(), size=12), fg_color=T.BG_ELEV)
        box.pack(fill="both", expand=True, padx=8, pady=8)
        box.insert("1.0", diff)
        box.tag_config("add", foreground=T.GREEN)
        box.tag_config("del", foreground=T.RED)
        for i, ln in enumerate(diff.splitlines(), 1):
            if ln.startswith("+") and not ln.startswith("+++"):
                box.tag_add("add", f"{i}.0", f"{i}.end")
            elif ln.startswith("-") and not ln.startswith("---"):
                box.tag_add("del", f"{i}.0", f"{i}.end")
        box.configure(state="disabled")

    def _poll_disk(self):
        try:
            for p, d in list(self.docs.items()):
                changed = d.disk_changed() or d.disk_deleted()
                if changed and not d.locked_by:
                    if p == self.current:
                        if not self.banner.winfo_ismapped() or "changed on disk" not in self.banner_lbl.cget("text"):
                            self._external_banner(d)
                    # an untouched buffer follows the agent automatically
                    if not d.dirty and not d.disk_deleted() and getattr(self.app, "_agent_running", False):
                        if p == self.current:
                            self.reload_current()
                        else:
                            self.docs[p] = em.reload(d)
                            self._render_tabs()
        except Exception:
            pass
        self.after(1500, self._poll_disk)

    # ── agent awareness ────────────────────────────────────────────────────────────────
    def agent_lock(self, path: str, agent: str = "coder") -> None:
        p = self._resolve(path)
        d = self.docs.get(p)
        if d is None:
            return
        d.locked_by = agent
        if p == self.current:
            self._banner_for(d)
        self._render_tabs()

    def agent_wrote(self, path: str, before: Optional[str], after: str, agent: str = "coder") -> None:
        """The agent finished writing `path`: unlock, refresh the buffer, mark the changed lines."""
        p = self._resolve(path)
        d = self.docs.get(p)
        if d is None:
            return
        d.locked_by = ""
        d.changed_lines = em.changed_line_numbers(before or "", after) if before is not None else []
        if not d.dirty:
            try:
                fresh = em.reload(d)
                fresh.changed_lines = d.changed_lines
                self.docs[p] = fresh
            except em.FileRefused:
                pass
        if p == self.current:
            self._view_state.pop(p, None)
            self._switch(p, store=False)
            if d.changed_lines:
                self.text.see(f"{d.changed_lines[0]}.0")
        else:
            self._render_tabs()

    def _resolve(self, path: str) -> str:
        path = str(path)
        if os.path.isabs(path):
            return os.path.normpath(path)
        return os.path.normpath(os.path.join(self.workspace(), path))

    def open_in_diff(self):
        d = self.doc
        if d is not None:
            self.app.show_view("Diff View")
            try:
                self.app.diff_panel.show(d.path)
            except Exception:
                pass

    # ── context menu ─────────────────────────────────────────────────────────────────
    def _context_menu(self, e):
        d = self.doc
        m = tk.Menu(self, tearoff=0, bg=T.BG_ELEV_2, fg=T.TEXT, activebackground=T.BLUE, bd=0)
        has_sel = bool(self.text.tag_ranges("sel"))
        m.add_command(label="Cut", command=lambda: self.text.event_generate("<<Cut>>"),
                      state="normal" if has_sel and d and not d.readonly else "disabled")
        m.add_command(label="Copy", command=lambda: self.text.event_generate("<<Copy>>"),
                      state="normal" if has_sel else "disabled")
        m.add_command(label="Paste", command=lambda: self.text.event_generate("<<Paste>>"),
                      state="normal" if d and not d.readonly else "disabled")
        m.add_separator()
        m.add_command(label="Reveal in Explorer", command=lambda: d and reveal_in_explorer(d.path),
                      state="normal" if d else "disabled")
        m.add_command(label="Copy path", command=self.copy_path, state="normal" if d else "disabled")
        m.add_separator()
        m.add_command(label="Ask agent about selection…", command=self.ask_agent,
                      state="normal" if has_sel else "disabled")
        m.add_command(label="Send to agent as TaskCard hint", command=self.send_hint,
                      state="normal" if has_sel else "disabled")
        try:
            m.tk_popup(e.x_root, e.y_root)
        finally:
            m.grab_release()

    def copy_path(self):
        d = self.doc
        if d:
            self.clipboard_clear()
            self.clipboard_append(d.path)

    def selection_context(self) -> Optional[str]:
        d = self.doc
        try:
            sel = self.text.get("sel.first", "sel.last")
            a = self.text.index("sel.first").split(".")[0]
        except tk.TclError:
            return None
        rel = os.path.relpath(d.path, self.workspace()) if em.within(d.path, self.workspace()) else d.path
        return f"File: {rel} (from line {a})\n```\n{sel[:4000]}\n```"

    def ask_agent(self):
        ctx = self.selection_context()
        if ctx:
            self.app.ask_agent_about(ctx)

    def send_hint(self):
        ctx = self.selection_context()
        if ctx:
            self.app.add_hint(ctx)
