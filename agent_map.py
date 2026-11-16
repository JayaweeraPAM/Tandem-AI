"""Agent Map (a Claude Code style tree of spawned agents) and the per-agent detail view.

Data comes from orchestrator.graph.GraphState (live during a run, or loaded from .tandem/ after a
restart) and from the per-agent transcripts written by orchestrator.trace. Transcript tailing runs on
a worker thread; the UI drains it in ~15 fps batches. Nothing here calls a model."""
from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from typing import Callable, Dict, List, Optional

import customtkinter as ctk

import theme as T
from orchestrator import trace as tracemod
from orchestrator.graph import GraphState

NODE_W, NODE_H, GAP_X, GAP_Y, PAD = 270, 66, 70, 16, 24
DOT = {"pending": T.TEXT_TERT, "ready": T.TEXT_TERT, "running": T.GREEN, "validating": T.BLUE,
       "blocked": T.ORANGE, "failed": T.RED, "done": T.GREEN, "dropped": T.TEXT_TERT}


def fmt_tok(n: int) -> str:
    return f"{n / 1000:.1f}k" if n >= 1000 else str(n)


def fmt_elapsed(start, end=None) -> str:
    if not start:
        return "0s"
    s = int((end or time.time()) - start)
    return f"{s // 60}:{s % 60:02d}" if s >= 60 else f"{s}s"


def title_of(a: dict) -> str:
    t = (a.get("task") or a["id"]).split(":")[0].strip()
    s = (a["role"].title() + " — " + t) if a.get("parent") or len(t) > 30 else (t or a["id"])
    return s if len(s) <= 38 else s[:37] + "…"


def state_word(a: dict) -> str:
    if a.get("paused") and a["state"] in ("running", "validating", "ready"):
        return "paused"
    return {"pending": "queued", "ready": "queued", "running": "running", "validating": "validating",
            "blocked": "waiting", "failed": "failed", "done": "done", "dropped": "stopped"}.get(a["state"], a["state"])


class AgentMap(ctk.CTkFrame):
    """Overlay on the centre pane. Modes: map, detail, and proposal (approve before anything spawns)."""

    def __init__(self, app):
        super().__init__(app, fg_color=T.BG_APP, corner_radius=0)
        self.app = app
        self.mode = "map"
        self.detail: Optional["DetailView"] = None
        self.proposal: Optional[dict] = None
        self._decision: Optional[Callable] = None
        self._sig = None
        self._items: Dict[str, dict] = {}
        self._pos: Dict[str, tuple] = {}
        self._job = None
        self._gs: Optional[GraphState] = None
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)

        head = ctk.CTkFrame(self, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", padx=16, pady=(12, 4))
        head.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(head, text="Agent map", text_color=T.TEXT,
                     font=ctk.CTkFont(family=T.ui_family(), size=17, weight="bold")).grid(row=0, column=0, sticky="w")
        self.sub_lbl = ctk.CTkLabel(head, text="", text_color=T.TEXT_SEC, anchor="w",
                                    font=ctk.CTkFont(size=12))
        self.sub_lbl.grid(row=0, column=1, sticky="w", padx=12)
        ctk.CTkButton(head, text="✕", width=30, height=28, fg_color="transparent", hover_color=T.BG_HOVER,
                      text_color=T.TEXT_SEC, command=self.close).grid(row=0, column=2)
        self.bar = ctk.CTkFrame(self, fg_color=T.BG_ELEV, corner_radius=10)
        self.bar_lbl = ctk.CTkLabel(self.bar, text="", text_color=T.TEXT, anchor="w", wraplength=700,
                                    justify="left")
        self.bar_lbl.pack(side="left", padx=14, pady=10, fill="x", expand=True)
        ctk.CTkButton(self.bar, text="Cancel", width=90, fg_color=T.BG_ELEV_2, hover_color=T.BG_HOVER,
                      command=lambda: self._decide(None)).pack(side="right", padx=(4, 12), pady=8)
        ctk.CTkButton(self.bar, text="Approve & spawn", width=140, fg_color=T.BLUE, hover_color="#3B9BFF",
                      command=lambda: self._decide(self.proposal)).pack(side="right", padx=4, pady=8)

        self.body = ctk.CTkFrame(self, fg_color="transparent")
        self.body.grid(row=2, column=0, sticky="nsew")
        self.body.grid_columnconfigure(0, weight=1)
        self.body.grid_rowconfigure(0, weight=1)
        self.canvas = tk.Canvas(self.body, bg=T.BG_APP, highlightthickness=0, bd=0)
        self.hsb = ctk.CTkScrollbar(self.body, orientation="horizontal", command=self.canvas.xview)
        self.vsb = ctk.CTkScrollbar(self.body, command=self.canvas.yview)
        self.canvas.configure(xscrollcommand=self.hsb.set, yscrollcommand=self.vsb.set)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.vsb.grid(row=0, column=1, sticky="ns")
        self.hsb.grid(row=1, column=0, sticky="ew")
        self.canvas.bind("<MouseWheel>", lambda e: self.canvas.yview_scroll(-1 if e.delta > 0 else 1, "units"))

    # ── open / close ─────────────────────────────────────────────────────────────────
    def open(self):
        self.place(in_=self.app.center_tabs, relx=0, rely=0, relwidth=1, relheight=1)
        self.lift()
        self.show_map()
        self._tick()

    def close(self):
        if self._decision:                       # closing a proposal = cancelling it
            self._decide(None)
        if self._job:
            self.after_cancel(self._job)
            self._job = None
        if self.detail:
            self.detail.stop()
        self.place_forget()

    @property
    def is_open(self) -> bool:
        return bool(self.winfo_manager())

    # ── data ───────────────────────────────────────────────────────────────────────
    def gs(self) -> Optional[GraphState]:
        team = getattr(self.app, "team", None)
        if self.proposal is not None:
            return self._proposal_state()
        if team is not None and getattr(team, "gs", None) is not None:
            return team.gs
        d = Path(self.app.current_workspace_path) / ".tandem"
        if (d / "graph.json").is_file() and (d / "state.json").is_file():
            sig = (d / "state.json").stat().st_mtime
            if self._gs is None or getattr(self._gs, "_mt", None) != sig:
                try:
                    g = GraphState.load(d)
                    g._mt = sig
                    self._gs = g
                except Exception:
                    self._gs = None
            return self._gs
        return None

    def _proposal_state(self) -> GraphState:
        if getattr(self, "_pstate", None) is None or self._pstate_src is not self.proposal:
            self._pstate = GraphState(self.proposal, Path(self.app.current_workspace_path) / ".tandem-proposal")
            self._pstate_src = self.proposal
        return self._pstate

    def state_dir(self) -> Path:
        return Path(self.app.current_workspace_path) / ".tandem"

    def tokens(self, aid: str) -> Dict[str, int]:
        tr = tracemod.current()
        if tr is not None:
            return tr.token_split(aid)
        try:
            data = json.loads((self.state_dir() / "agents" / "tokens.json").read_text(encoding="utf-8"))
            return data.get(aid) or {"brain": 0, "hands": 0}
        except (OSError, ValueError):
            return {"brain": 0, "hands": 0}

    def main_info(self) -> dict:
        import llm
        r = llm.resolve_role("planner")
        used = {"brain": 0, "hands": 0}
        for k in ("enhancer", "analyst", "pm"):
            t = self.tokens(k)
            used["brain"] += t.get("brain", 0)
            used["hands"] += t.get("hands", 0)
        goal = ""
        try:
            goal = json.loads((self.state_dir() / "spec.json").read_text(encoding="utf-8")).get("goal", "")
        except (OSError, ValueError):
            goal = getattr(self.app, "current_goal", "")
        return {"title": (goal or os.path.basename(self.app.current_workspace_path))[:60],
                "model": f"{r['provider']}/{r['model']}", "tokens": used["brain"] + used["hands"]}

    # ── layout ──────────────────────────────────────────────────────────────────────
    def _layout(self, gs: GraphState) -> Dict[str, tuple]:
        agents = [a for a in gs.agents.values() if a["state"] != "dropped" or True]
        kids: Dict[str, List[str]] = {}
        for a in agents:
            kids.setdefault(a.get("parent") or "", []).append(a["id"])
        pos, row = {}, [0]

        def place(aid: str, depth: int):
            ch = kids.get(aid, [])
            if not ch:
                y = row[0]
                row[0] += 1
            else:
                ys = [place(c, depth + 1) for c in ch]
                y = (ys[0] + ys[-1]) / 2
                if aid and False:
                    pass
            pos[aid] = (depth, y)
            return y
        tops = [place(a, 1) for a in kids.get("", [])]
        pos["main"] = (0, (tops[0] + tops[-1]) / 2 if tops else 0)
        return {k: (PAD + d * (NODE_W + GAP_X), PAD + y * (NODE_H + GAP_Y)) for k, (d, y) in pos.items()}

    def _redraw(self, gs: GraphState):
        self.canvas.delete("all")
        self._items.clear()
        self._pos = self._layout(gs)
        for aid, a in gs.agents.items():
            parent = a.get("parent") or "main"
            if parent in self._pos and aid in self._pos:
                x1, y1 = self._pos[parent][0] + NODE_W, self._pos[parent][1] + NODE_H / 2
                x2, y2 = self._pos[aid][0], self._pos[aid][1] + NODE_H / 2
                mx = (x1 + x2) / 2
                self.canvas.create_line(x1, y1, mx, y1, mx, y2, x2, y2, fill=T.BORDER_HI, width=1.5, smooth=False)
        self._draw_node("main", self._pos["main"])
        for aid in gs.agents:
            self._draw_node(aid, self._pos[aid])
        w = max(x for x, _ in self._pos.values()) + NODE_W + PAD
        h = max(y for _, y in self._pos.values()) + NODE_H + PAD
        self.canvas.configure(scrollregion=(0, 0, w, h))

    def _rounded(self, x, y, w, h, r=12, **kw):
        pts = [x + r, y, x + w - r, y, x + w, y, x + w, y + r, x + w, y + h - r, x + w, y + h, x + w - r, y + h,
               x + r, y + h, x, y + h, x, y + h - r, x, y + r, x, y]
        return self.canvas.create_polygon(pts, smooth=True, **kw)

    def _draw_node(self, aid: str, xy: tuple):
        x, y = xy
        tag = f"n:{aid}"
        box = self._rounded(x, y, NODE_W, NODE_H, fill=T.BG_ELEV, outline=T.BORDER, tags=(tag,))
        dot = self.canvas.create_oval(x + 14, y + 14, x + 24, y + 24, fill=T.TEXT_TERT, outline="", tags=(tag,))
        title = self.canvas.create_text(x + 34, y + 19, anchor="w", text="", fill=T.TEXT, tags=(tag,),
                                        font=(T.ui_family(), 11, "bold"))
        sub = self.canvas.create_text(x + 14, y + 44, anchor="w", text="", fill=T.TEXT_SEC, tags=(tag,),
                                      font=(T.ui_family(), 9))
        self._items[aid] = {"box": box, "dot": dot, "title": title, "sub": sub}
        self.canvas.tag_bind(tag, "<Button-1>", lambda e, a=aid: self.open_detail(a))
        self.canvas.tag_bind(tag, "<Enter>", lambda e, b=box: self.canvas.itemconfigure(b, outline=T.BLUE))
        self.canvas.tag_bind(tag, "<Leave>", lambda e, b=box, a=aid: self.canvas.itemconfigure(
            b, outline=self._outline(a)))

    def _outline(self, aid: str) -> str:
        gs = self.gs()
        a = gs.agents.get(aid) if gs else None
        return T.RED if a and a["state"] == "failed" else T.BORDER

    def _update(self, gs: GraphState):
        """In-place update (no redraw, so no flicker)."""
        c = self.canvas
        m = self.main_info()
        it = self._items["main"]
        c.itemconfigure(it["dot"], fill=T.BLUE)
        c.itemconfigure(it["title"], text=("Main agent — " + m["title"])[:38])
        c.itemconfigure(it["sub"], text=f"Brain: {m['model'][:30]} · {fmt_tok(m['tokens'])} tok in context")
        working = 0
        for aid, a in gs.agents.items():
            it = self._items.get(aid)
            if not it:
                continue
            word = state_word(a)
            dotc = DOT.get(a["state"], T.TEXT_TERT)
            if a.get("paused"):
                dotc = T.ORANGE
            c.itemconfigure(it["dot"], fill=dotc, outline="")
            mark = "✓ " if a["state"] == "done" else ""
            c.itemconfigure(it["title"], text=mark + title_of(a))
            if a["state"] in ("running", "validating"):
                working += 1
            t = self.tokens(aid)
            if a["state"] in ("pending", "blocked") and a.get("deps"):
                wait = [d for d in a["deps"] if gs.agents[d]["state"] not in ("done", "dropped")]
                sub = ("waiting on: " + ", ".join(wait)[:44]) if wait else word
                if a["state"] == "blocked" and not wait:
                    sub = a["detail"][:48] or word
            elif a.get("queued"):
                sub = "queued: " + a["queued"][:40]
            else:
                sub = f"{word} · {fmt_elapsed(a.get('started'), a.get('finished'))} · " \
                      f"B {fmt_tok(t.get('brain', 0))} / H {fmt_tok(t.get('hands', 0))}"
            c.itemconfigure(it["sub"], text=sub)
            c.itemconfigure(it["box"], outline=self._outline(aid))
        n = len(gs.agents)
        self.sub_lbl.configure(text=f"{n} agent{'s' if n != 1 else ''} · click an agent for details"
                                    + (f" · {working} working" if working else ""))

    def _tick(self):
        if not self.is_open:
            return
        try:
            if self.mode == "map":
                gs = self.gs()
                if gs is None:
                    self.canvas.delete("all")
                    self._sig = None
                    self.canvas.create_text(40, 40, anchor="nw", fill=T.TEXT_SEC, font=(T.ui_family(), 12),
                                            text="No team run in this workspace yet.\nChoose Engine: Team in "
                                                 "Run configuration and press Run.")
                    self.sub_lbl.configure(text="0 agents")
                else:
                    sig = tuple((a["id"], a.get("parent", "")) for a in gs.agents.values())
                    if sig != self._sig:
                        self._sig = sig
                        self._redraw(gs)
                    self._update(gs)
        except Exception as e:                              # never break the UI loop
            self.app.log_terminal(f"Agent map: {e}", tag="error")
        self._job = self.after(250, self._tick)

    # ── views ───────────────────────────────────────────────────────────────────────
    def show_map(self):
        if self.detail:
            self.detail.stop()
            self.detail.destroy()
            self.detail = None
        self.mode = "map"
        self._sig = None
        self.body.grid()

    def open_detail(self, aid: str):
        gs = self.gs()
        if gs is None:
            return
        self.mode = "detail"
        self.body.grid_remove()
        self.detail = DetailView(self, self.app, gs, aid)
        self.detail.grid(row=2, column=0, sticky="nsew")

    # ── approval before anything spawns ───────────────────────────────────────────────────
    def review(self, graph: dict, critique: dict, decide: Callable):
        """Show the proposed team; `decide(graph | None)` is called on Approve / Cancel."""
        self.proposal, self._decision, self._pstate = graph, decide, None
        crit = "; ".join((critique or {}).get("risky", [])[:2])
        self.bar_lbl.configure(text="The Main Agent proposes this team. Nothing is spawned until you approve."
                                    + (f"  Risks noted: {crit}" if crit else ""))
        self.bar.grid(row=1, column=0, sticky="ew", padx=16, pady=(0, 6))
        self.open()

    def _decide(self, result):
        cb, self._decision = self._decision, None
        self.proposal = None
        self.bar.grid_remove()
        self._sig = None
        if cb:
            cb(result)
        if result is None:
            self.close()


class DetailView(ctk.CTkFrame):
    def __init__(self, owner: AgentMap, app, gs: GraphState, aid: str):
        super().__init__(owner, fg_color="transparent")
        self.owner, self.app, self.gs, self.aid = owner, app, gs, aid
        self.main = aid == "main"
        self.q: "queue.SimpleQueue" = queue.SimpleQueue()
        self._stop = threading.Event()
        self._offset = 0
        self._last_t = None
        self._at_bottom = True
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(3, weight=1)
        a = {"id": "main", "role": "main", "task": "Main agent", "state": "running"} if self.main else gs.agents[aid]
        self.a = a

        top = ctk.CTkFrame(self, fg_color="transparent")
        top.grid(row=0, column=0, sticky="ew", padx=16)
        top.grid_columnconfigure(2, weight=1)
        ctk.CTkButton(top, text="←", width=34, height=28, fg_color=T.BG_ELEV, hover_color=T.BG_HOVER,
                      command=owner.show_map).grid(row=0, column=0, padx=(0, 8))
        self.dot = ctk.CTkLabel(top, text="●", width=16, text_color=T.TEXT_TERT, font=ctk.CTkFont(size=14))
        self.dot.grid(row=0, column=1)
        self.title = ctk.CTkLabel(top, text="", anchor="w", text_color=T.TEXT,
                                  font=ctk.CTkFont(family=T.ui_family(), size=15, weight="bold"))
        self.title.grid(row=0, column=2, sticky="w", padx=6)
        self.metrics = ctk.CTkLabel(top, text="", text_color=T.TEXT_SEC, font=ctk.CTkFont(size=11))
        self.metrics.grid(row=0, column=3, sticky="e")
        self.state_lbl = ctk.CTkLabel(self, text="", anchor="w", text_color=T.TEXT_SEC, font=ctk.CTkFont(size=12))
        self.state_lbl.grid(row=1, column=0, sticky="ew", padx=22, pady=(2, 4))

        if not self.main:
            btns = ctk.CTkFrame(self, fg_color="transparent")
            btns.grid(row=2, column=0, sticky="ew", padx=16, pady=(0, 6))
            self.pause_btn = self._btn(btns, "Pause", self.toggle_pause)
            for text, cmd in (("Message", self.message), ("Stop", self.stop_agent), ("Open workspace folder", self.open_folder),
                              ("Memory", self.view_memory), ("Branch diff", self.view_diff)):
                self._btn(btns, text, cmd)
            self.card_host = ctk.CTkScrollableFrame(self, fg_color=T.BG_ELEV, corner_radius=12)
        else:
            self.pause_btn = None
            self.card_host = ctk.CTkScrollableFrame(self, fg_color=T.BG_ELEV, corner_radius=12)
        self.card_host.grid(row=3, column=0, sticky="nsew", padx=16, pady=(0, 8))
        self.card_host.grid_columnconfigure(0, weight=1)
        self.row = 0
        self.jump = ctk.CTkButton(self, text="Jump to latest ↓", width=130, height=26, fg_color=T.BLUE,
                                  command=self.scroll_end)
        self.working = ctk.CTkLabel(self.card_host, text="", anchor="w", text_color=T.TEXT_SEC)
        self._spawn_card()
        if self.main:
            self._main_log()
        self.thread = threading.Thread(target=self._tail, daemon=True)
        self.thread.start()
        self._tick_ui()
        self._header()

    def _btn(self, parent, text, cmd):
        b = ctk.CTkButton(parent, text=text, width=10, height=26, fg_color=T.BG_ELEV, hover_color=T.BG_HOVER,
                          border_width=1, border_color=T.BORDER, text_color=T.TEXT_SEC, command=cmd,
                          font=ctk.CTkFont(size=11))
        b.pack(side="left", padx=(0, 6))
        return b

    # ── header ──────────────────────────────────────────────────────────────────────
    def _header(self):
        if self.main:
            m = self.owner.main_info()
            self.title.configure(text="Main agent — " + m["title"])
            self.dot.configure(text_color=T.BLUE)
            self.state_lbl.configure(text=f"Brain: {m['model']} · {fmt_tok(m['tokens'])} tokens in context")
            self.metrics.configure(text="")
            return
        a = self.gs.agents[self.aid]
        self.a = a
        t = self.owner.tokens(self.aid)
        tr = tracemod.current()
        models = tr.models.get(self.aid, {}) if tr else {}
        self.dot.configure(text_color=T.ORANGE if a.get("paused") else DOT.get(a["state"], T.TEXT_TERT))
        self.title.configure(text=title_of(a))
        brain = models.get("brain") or ("(cloud)" if a["model_role"] == "cloud" else "-")
        hands = models.get("hands") or (a.get("model_label") if a["model_role"] == "local" else "-")
        who = f"agent {a['parent']}" if a.get("parent") else "the main agent"
        self.state_lbl.configure(text=f"{state_word(a).title()} · {a['role'].title()} · Brain: {brain} · "
                                      f"Hands: {hands} · background · spawned by {who}")
        self.metrics.configure(text=f"{fmt_elapsed(a.get('started'), a.get('finished'))}  ·  "
                                    f"Brain {fmt_tok(t.get('brain', 0))} / Hands {fmt_tok(t.get('hands', 0))} tok")
        if self.pause_btn:
            self.pause_btn.configure(text="Resume" if a.get("paused") else "Pause")
        busy = a["state"] in ("running", "validating") and not a.get("paused")
        txt = "••• working" if busy else ("⏸ paused" if a.get("paused") else "")
        if a.get("queued"):
            txt = "queued: " + a["queued"]
        self.working.configure(text=txt)

    # ── cards ──────────────────────────────────────────────────────────────────────
    def _card(self, color=T.BG_ELEV_2) -> ctk.CTkFrame:
        f = ctk.CTkFrame(self.card_host, fg_color=color, corner_radius=10)
        self.working.grid_forget()
        f.grid(row=self.row, column=0, sticky="ew", padx=8, pady=3)
        f.grid_columnconfigure(0, weight=1)
        self.row += 1
        self.working.grid(row=self.row, column=0, sticky="w", padx=14, pady=6)
        return f

    def _stamp(self, f, t, side=""):
        s = time.strftime("%H:%M:%S", time.localtime(t))
        chip = {"brain": "Brain", "hands": "Hands"}.get(side, "")
        ctk.CTkLabel(f, text=(chip + "  " if chip else "") + s, text_color=T.PURPLE if side == "brain" else (
            T.BLUE if side == "hands" else T.TEXT_TERT), font=ctk.CTkFont(size=10)).grid(row=0, column=1, padx=10,
                                                                                         pady=(8, 0), sticky="ne")

    def _spawn_card(self):
        if self.main:
            return
        f = ctk.CTkFrame(self.card_host, fg_color=T.BG_ELEV_2, corner_radius=10)
        f.grid(row=self.row, column=0, sticky="ew", padx=8, pady=(6, 3))
        self.row += 1
        f.grid_columnconfigure(0, weight=1)
        tr = tracemod.current()
        sp = (tr.spawn_path(self.aid) if tr else Path(self.owner.state_dir()) / "agents" / self.aid / "spawn.md")
        text = sp.read_text(encoding="utf-8") if sp.is_file() else "(the spawn prompt is written when the agent starts)"
        body = ctk.CTkTextbox(f, height=200, fg_color=T.BG_ELEV, font=ctk.CTkFont(family=T.mono_family(), size=11),
                              wrap="word")
        body.insert("1.0", text)
        body.configure(state="disabled")
        head = ctk.CTkButton(f, text="▸  Spawn prompt", anchor="w", fg_color="transparent",
                             hover_color=T.BG_HOVER, text_color=T.TEXT, font=ctk.CTkFont(size=12, weight="bold"))

        def toggle():
            if body.winfo_manager():
                body.grid_forget()
                head.configure(text="▸  Spawn prompt")
            else:
                body.grid(row=1, column=0, sticky="ew", padx=10, pady=(0, 10))
                head.configure(text="▾  Spawn prompt")
        head.configure(command=toggle)
        head.grid(row=0, column=0, sticky="ew", padx=4, pady=4)
        self.working.grid(row=self.row, column=0, sticky="w", padx=14, pady=6)

    def _main_log(self):
        f = self._card()
        log = list(self.gs.pm_log[-40:]) or ["(no decisions yet)"]
        ctk.CTkLabel(f, text="Decisions", text_color=T.TEXT, font=ctk.CTkFont(weight="bold"), anchor="w"
                     ).grid(row=0, column=0, sticky="w", padx=12, pady=(8, 2))
        ctk.CTkLabel(f, text="\n".join("• " + x for x in log), text_color=T.TEXT_SEC, justify="left",
                     anchor="w", wraplength=760).grid(row=1, column=0, sticky="w", padx=12, pady=(0, 10))

    def add_record(self, r: dict):
        k, p, side, t = r["type"], r.get("payload") or {}, r.get("side", ""), r.get("t", time.time())
        if k in ("model_call", "unqueued", "agent_state", "queued", "validation_start", "spawn", "message"):
            if k == "message":
                f = self._card("#1B2433")
                ctk.CTkLabel(f, text=f"Message from {p.get('frm', 'user')}: {p.get('text', '')}", anchor="w",
                             justify="left", wraplength=720, text_color=T.TEXT).grid(row=0, column=0, sticky="w",
                                                                                      padx=12, pady=8)
            return
        f = self._card()
        if k == "narration":
            ctk.CTkLabel(f, text=p.get("text", ""), anchor="w", justify="left", wraplength=700,
                         text_color=T.TEXT).grid(row=0, column=0, sticky="w", padx=12, pady=(8, 8))
        elif k == "tool" and p.get("name") == "write_file":
            path = p.get("target", "")
            ctk.CTkLabel(f, text=f"Write   {path}   · {p.get('lines', 0)} lines" + ("" if p.get("ok") else "  ✗"),
                         anchor="w", text_color=T.TEXT if p.get("ok") else T.RED,
                         font=ctk.CTkFont(family=T.mono_family(), size=11)).grid(row=0, column=0, sticky="w", padx=12,
                                                                                  pady=(8, 2))
            prev = ctk.CTkTextbox(f, height=70, fg_color=T.BG_ELEV, font=ctk.CTkFont(family=T.mono_family(), size=10),
                                  wrap="none")
            prev.insert("1.0", p.get("preview", ""))
            prev.configure(state="disabled")
            prev.grid(row=1, column=0, sticky="ew", padx=10, pady=(0, 4))
            exp = {"open": False}

            def toggle(prev=prev):
                exp["open"] = not exp["open"]
                prev.configure(height=320 if exp["open"] else 70)
                b.configure(text="Collapse" if exp["open"] else "Expand")
            b = ctk.CTkButton(f, text="Expand", width=70, height=22, fg_color="transparent", hover_color=T.BG_HOVER,
                              text_color=T.BLUE, command=toggle)
            b.grid(row=2, column=0, sticky="w", padx=8, pady=(0, 6))
        elif k == "tool" and p.get("name") == "run_command":
            ctk.CTkLabel(f, text="Bash", anchor="w", text_color=T.TEXT_SEC, font=ctk.CTkFont(size=11, weight="bold")
                         ).grid(row=0, column=0, sticky="w", padx=12, pady=(8, 0))
            box = ctk.CTkTextbox(f, height=110, fg_color=T.BG_ELEV, font=ctk.CTkFont(family=T.mono_family(), size=10),
                                 wrap="word")
            box.insert("1.0", "IN:  " + p.get("command", "") + "\n\nOUT: " + p.get("output", "")[:1500])
            box.configure(state="disabled")
            box.grid(row=1, column=0, sticky="ew", padx=10, pady=(2, 4))
            ctk.CTkButton(f, text="Copy", width=56, height=22, fg_color="transparent", hover_color=T.BG_HOVER,
                          text_color=T.BLUE, command=lambda: self._copy(p.get("command", "") + "\n" + p.get("output", ""))
                          ).grid(row=2, column=0, sticky="w", padx=8, pady=(0, 6))
        elif k == "tool":
            ctk.CTkLabel(f, text=f"{p.get('name', '')}  {p.get('target', '')}" + ("" if p.get("ok") else "  ✗"),
                         anchor="w", text_color=T.TEXT_SEC, font=ctk.CTkFont(family=T.mono_family(), size=11)
                         ).grid(row=0, column=0, sticky="w", padx=12, pady=8)
        elif k == "validation":
            ok = p.get("passed")
            failed = p.get("failed") or []
            ctk.CTkLabel(f, text=f"Validator {p.get('validator')} ({p.get('mode') or ''}): " + ("passed" if ok else "FAILED")
                         + ("" if ok else "\n  " + "\n  ".join(str(x) for x in failed[:6])), anchor="w", justify="left",
                         text_color=T.GREEN if ok else T.RED, wraplength=700).grid(row=0, column=0, sticky="w",
                                                                                   padx=12, pady=8)
        elif k in ("handoff", "handoff_received"):
            txt = (f"Handoff sent to {', '.join(p.get('to') or [])}: {p.get('summary', '')}" if k == "handoff"
                   else f"Handoff received from {p.get('frm', '')}: {p.get('summary', '')}")
            ctk.CTkLabel(f, text=txt, anchor="w", justify="left", wraplength=700, text_color=T.TEXT
                         ).grid(row=0, column=0, sticky="w", padx=12, pady=8)
        elif k == "contract":
            ctk.CTkLabel(f, text=f"Ticket {p.get('ccr')} {p.get('status')}: {p.get('reason', p.get('note', ''))}",
                         anchor="w", wraplength=700, justify="left", text_color=T.ORANGE
                         ).grid(row=0, column=0, sticky="w", padx=12, pady=8)
        else:
            body = ", ".join(f"{a}={str(b)[:80]}" for a, b in p.items()) if p else ""
            colour = T.RED if k in ("failure", "blocked_read") else (T.ORANGE if k in ("escalation", "paused") else T.TEXT_SEC)
            ctk.CTkLabel(f, text=f"{k.replace('_', ' ')}  {body}"[:300], anchor="w", justify="left", wraplength=700,
                         text_color=colour).grid(row=0, column=0, sticky="w", padx=12, pady=8)
        self._stamp(f, t, side)

    def _copy(self, text: str):
        self.clipboard_clear()
        self.clipboard_append(text)

    # ── streaming: tail thread + 15 fps UI drain ───────────────────────────────────────────
    def _tail(self):
        sd = self.owner.state_dir()
        while not self._stop.is_set():
            try:
                recs, self._offset = tracemod.read_transcript(sd, self.aid, self._offset)
                for r in recs:
                    self.q.put(r)
            except Exception:
                pass
            self._stop.wait(0.12)

    def _tick_ui(self):
        if self._stop.is_set():
            return
        try:
            self._at_bottom = self.card_host._parent_canvas.yview()[1] >= 0.97
            n = 0
            while n < 12:
                try:
                    r = self.q.get_nowait()
                except queue.Empty:
                    break
                self.add_record(r)
                n += 1
            if n:
                self.update_idletasks()
                if self._at_bottom:
                    self.scroll_end()
                else:
                    self.jump.place(relx=0.5, rely=0.96, anchor="s")
            elif self._at_bottom:
                self.jump.place_forget()
            self._header()
        except tk.TclError:
            return
        self.after(66, self._tick_ui)

    def scroll_end(self):
        self.card_host._parent_canvas.yview_moveto(1.0)
        self.jump.place_forget()

    def stop(self):
        self._stop.set()

    # ── controls ────────────────────────────────────────────────────────────────────────
    def toggle_pause(self):
        a = self.gs.agents[self.aid]
        self.gs.update(self.aid, paused=not a.get("paused"))
        self._header()

    def stop_agent(self):
        self.gs.update(self.aid, stop_req=True, paused=False)

    def message(self):
        text = self.app.ask_text_now("Message " + self.aid, "What should this agent know or do?")
        if text:
            self.gs.post_message(self.aid, text, "user")

    def open_folder(self):
        p = self.owner.state_dir() / "wt" / self.aid
        if p.is_dir() and sys.platform == "win32":
            os.startfile(str(p))

    def view_memory(self):
        tr = tracemod.current()
        p = tr.memory_path(self.aid) if tr else self.owner.state_dir() / "agents" / self.aid / "memory" / "MEMORY.md"
        win = ctk.CTkToplevel(self)
        win.title(f"Memory — {self.aid}")
        win.geometry("560x420")
        win.configure(fg_color=T.BG_APP)
        box = ctk.CTkTextbox(win, fg_color=T.BG_ELEV, font=ctk.CTkFont(family=T.mono_family(), size=12))
        box.pack(fill="both", expand=True, padx=10, pady=(10, 4))
        box.insert("1.0", p.read_text(encoding="utf-8") if p.is_file() else "")

        def save():
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(box.get("1.0", "end-1c"), encoding="utf-8")
            win.destroy()
        ctk.CTkButton(win, text="Save", width=90, command=save).pack(anchor="e", padx=10, pady=8)

    def view_diff(self):
        ws = self.app.current_workspace_path
        win = ctk.CTkToplevel(self)
        win.title(f"Branch diff — agent/{self.aid}")
        win.geometry("760x520")
        win.configure(fg_color=T.BG_APP)
        box = ctk.CTkTextbox(win, fg_color=T.BG_ELEV, font=ctk.CTkFont(family=T.mono_family(), size=11), wrap="none")
        box.pack(fill="both", expand=True, padx=10, pady=10)
        box.insert("1.0", "Loading…")

        def work():
            try:
                base = subprocess.run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=ws, capture_output=True,
                                      text=True, timeout=10).stdout.strip() or "main"
                out = subprocess.run(["git", "diff", f"{base}...agent/{self.aid}"], cwd=ws, capture_output=True,
                                     text=True, timeout=20).stdout or "(no changes on this branch)"
            except Exception as e:
                out = f"Could not read the diff: {e}"
            win.after(0, lambda: (box.delete("1.0", "end"), box.insert("1.0", out[:60000])))
        threading.Thread(target=work, daemon=True).start()
