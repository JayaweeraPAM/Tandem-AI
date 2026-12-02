"""Model Monitor tab: what each model is receiving and producing, live.

Fed by monitor.bus (the same calls the agent already makes; no second model call). One column per
role, each a chronological transcript: input sent (collapsed), output streaming token by token,
tool calls, retries / errors, hand-off and escalation markers, grouped under plan-step headers.

The text of a column lives in ONE Tk Text widget (cheap to append to, selectable, searchable);
collapse and filtering are done with `elide` tags. The UI drains the bus ~15 times a second and
batches tokens, so streaming never blocks the interface.
"""
import json
import re
import time
import tkinter as tk

import customtkinter as ctk

import llm
import redact
import theme as T
from monitor import MAX_PER_ROLE, ROLES, bus
from ui_kit import Badge, fmt_duration

PUMP_MS = 66                  # ~15 fps
PRETTY_EVERY = 0.15           # seconds between re-renders of a streaming reply
PRETTY_MAX_CHARS = 30_000     # beyond this a reply stays raw: formatting it would stall the UI
SOFT_WRAP = 180               # display-only line break for very long unbroken lines (Tk re-lays out a
                              # whole line when it grows, which is quadratic on one 60 KB line)
STATE_TEXT = {"idle": ("Idle", T.TEXT_TERT), "thinking": ("Thinking", T.YELLOW),
              "streaming": ("Streaming", T.GREEN), "tool": ("Waiting on tool", T.ORANGE)}
FILTERS = ["All", "Output only", "Tools only", "Errors"]
HIDDEN_BY_FILTER = {"All": set(),
                    "Output only": {"cat_input", "cat_tool", "cat_error"},
                    "Tools only": {"cat_input", "cat_output", "cat_error"},
                    "Errors": {"cat_input", "cat_output", "cat_tool"}}
_INLINE = re.compile(r"(\*\*[^*\n]+\*\*|`[^`\n]+`)")


def _short(v, n=90):
    s = " ".join(str(v).split())
    return s if len(s) <= n else s[:n - 1] + "…"


def try_json(text):
    """A reply that is (fenced) JSON, pretty-printed; else None."""
    t = (text or "").strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t, flags=re.I).strip()
    if not t or t[0] not in "{[":
        return None
    try:
        return json.dumps(json.loads(t), indent=2, ensure_ascii=False)
    except ValueError:
        return None


ENGINE_EVENTS = {"tool_start", "cc_session", "cc_result", "cc_permission", "cc_stderr", "cc_malformed", "cc_note",
                 "proxy_request", "upstream_usage", "validation"}


def engine_line(ev):
    """(one-line text, is_error) for the Local Coding Engine's events; ('', False) for ones not shown here."""
    t, g = ev.get("type"), ev.get
    if t == "tool_start":
        if g("source") != "claude_code":
            return "", False
        a = g("args") or {}
        what = a.get("file_path") or a.get("command") or a.get("pattern") or a.get("path") or ""
        return f"[CLI] ▶ {g('name')}  {_short(what, 120)}", False
    if t == "cc_session":
        if g("phase") == "started":
            return (f"[CLI] Claude Code {g('version', '')} session {str(g('session_id', ''))[:8]} on {g('model', '')}"
                    f" ({len(g('tools') or [])} tools)"), False
        return (f"[CLI] Task {str(g('verdict', '')).replace('_', ' ')}: "
                f"{_short('; '.join((g('reasons') or []) + (g('issues') or [])), 240)}"), g("verdict") == "failed"
    if t == "cc_result":
        return (f"[CLI] finished: {g('subtype')} · {g('num_turns')} turns · {(g('duration_ms') or 0) / 1000:.1f} s",
                bool(g("is_error")))
    if t == "cc_permission":
        return f"[CLI] {g('tool')}: {g('decision')}  {_short(g('reason', ''), 160)}", g("decision") == "deny"
    if t in ("cc_stderr", "cc_note"):
        return f"[CLI] {_short(g('text', ''), 200)}", False
    if t == "cc_malformed":
        return f"[CLI] unreadable event skipped: {_short(g('error', ''), 160)}", True
    if t == "proxy_request":
        if g("phase") == "start":
            return f"[Proxy] → {g('provider')} {g('upstream_model')} ({g('n_messages')} messages, {g('n_tools')} tools)", False
        ttft = f", first token {g('ttft_ms') / 1000:.1f} s" if g("ttft_ms") is not None else ""
        return (f"[Proxy] {g('status')} in {(g('duration_ms') or 0) / 1000:.1f} s{ttft}"
                f"{'  ' + _short(g('error'), 200) if g('error') else ''}"), g("status") == "error"
    if t == "upstream_usage":
        tok = (f"{g('input_tokens')} in / {g('output_tokens')} out" if g("input_tokens") is not None
               else "tokens not reported")
        return f"[Upstream] {g('model')}: {tok}", False
    if t == "validation":
        return f"[Tandem] {g('check')}: {'passed' if g('ok') else 'FAILED'}", not g("ok")
    return "", False


class MonitorColumn(ctk.CTkFrame):
    def __init__(self, master, role, app):
        super().__init__(master, fg_color=T.BG_ELEV, corner_radius=T.R_CARD, border_width=1,
                         border_color=T.BORDER)
        self.role, self.app = role, app
        self.colour = T.AGENT_COLOR[role]
        self.events = []                 # live events kept for this column (last MAX_PER_ROLE)
        self.view_events = None          # set while viewing the full session log
        self.calls = {}                  # call_id -> {"text", "thinking", "mark", "dirty", "last"}
        self.pending = []                # held while the view is paused
        self.mode, self.filter = "Pretty", "All"
        self.paused, self.autoscroll = False, True
        self.collapsed = {}              # body tag -> bool (input blocks)
        self._seq = 0
        self._marks = []                 # one text mark per displayed event, oldest first
        self._steps = []                 # (mark, step_id, title)
        self.state, self.state_since = "idle", time.time()
        self.cur_step = ("", "")
        self.stats = {"in": 0, "out": 0, "est": False, "tps": None, "ttft": None, "total": None}
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(3, weight=1)
        self._build()

    # ── layout ────────────────────────────────────────────────────────────────────
    def _build(self):
        accent = ctk.CTkFrame(self, width=3, corner_radius=2, fg_color=self.colour)
        accent.place(x=0, rely=0.02, relheight=0.96)
        # header
        head = ctk.CTkFrame(self, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", padx=(14, 10), pady=(10, 2))
        head.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(head, text=T.AGENT_LABEL[self.role], text_color=self.colour,
                     font=ctk.CTkFont(family=T.ui_family(), size=15, weight="bold")
                     ).grid(row=0, column=0, sticky="w")
        self.model_lbl = ctk.CTkLabel(head, text="", anchor="w", text_color=T.TEXT_SEC,
                                      font=ctk.CTkFont(family=T.mono_family(), size=11))
        self.model_lbl.grid(row=0, column=1, sticky="w", padx=(10, 0))
        self.state_badge = Badge(head, "Idle", T.TEXT_TERT, dot=True, size=10)
        self.state_badge.grid(row=0, column=2, sticky="e")
        self.step_lbl = ctk.CTkLabel(head, text="", anchor="w", text_color=T.TEXT_SEC,
                                     font=ctk.CTkFont(family=T.ui_family(), size=11))
        self.step_lbl.grid(row=1, column=0, columnspan=3, sticky="ew", pady=(2, 0))
        self.stat_lbl = ctk.CTkLabel(head, text="", anchor="w", text_color=T.TEXT_TERT,
                                     font=ctk.CTkFont(family=T.mono_family(), size=10))
        self.stat_lbl.grid(row=2, column=0, columnspan=3, sticky="ew")

        # controls
        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.grid(row=1, column=0, sticky="ew", padx=(14, 10), pady=(4, 2))
        self.mode_seg = ctk.CTkSegmentedButton(bar, values=["Pretty", "Raw"], width=110, height=24,
                                               command=self._on_mode, font=ctk.CTkFont(size=11),
                                               selected_color=T.BLUE, fg_color=T.BG_ELEV_2,
                                               unselected_color=T.BG_ELEV_2)
        self.mode_seg.set("Pretty")
        self.mode_seg.pack(side="left")
        self.filter_seg = ctk.CTkSegmentedButton(bar, values=FILTERS, height=24, command=self._on_filter,
                                                 font=ctk.CTkFont(size=11), selected_color=T.BLUE,
                                                 fg_color=T.BG_ELEV_2, unselected_color=T.BG_ELEV_2)
        self.filter_seg.set("All")
        self.filter_seg.pack(side="left", padx=(8, 0))
        bar2 = ctk.CTkFrame(self, fg_color="transparent")
        bar2.grid(row=2, column=0, sticky="ew", padx=(14, 10), pady=(2, 4))
        self.auto_var = ctk.BooleanVar(value=True)
        ctk.CTkSwitch(bar2, text="Auto-scroll", variable=self.auto_var, width=36, font=ctk.CTkFont(size=11),
                      text_color=T.TEXT_SEC, command=self._on_auto).pack(side="left")
        small = dict(height=24, corner_radius=7, font=ctk.CTkFont(size=11), fg_color=T.BG_ELEV_2,
                     hover_color=T.BG_HOVER, text_color=T.TEXT_SEC)
        self.jump_btn = ctk.CTkButton(bar2, text="↓ Latest", width=66, command=self.jump_latest, **small)
        self.jump_btn.pack(side="left", padx=(8, 3))
        self.pause_btn = ctk.CTkButton(bar2, text="Pause", width=60, command=self.toggle_pause, **small)
        self.pause_btn.pack(side="left", padx=3)
        ctk.CTkButton(bar2, text="Copy", width=50, command=self.copy_transcript, **small).pack(side="left", padx=3)
        ctk.CTkButton(bar2, text="Clear", width=50, command=self.clear, **small).pack(side="left", padx=3)
        self.log_btn = ctk.CTkButton(bar2, text="Load full log", width=90, command=self.toggle_log, **small)
        self.log_btn.pack(side="left", padx=3)

        # sticky step bar + transcript
        self.sticky = ctk.CTkLabel(self, text="", anchor="w", text_color=T.TEXT_SEC, fg_color=T.BG_ELEV_2,
                                   corner_radius=6, height=24, cursor="hand2",
                                   font=ctk.CTkFont(family=T.ui_family(), size=11, weight="bold"))
        self.sticky.grid(row=3, column=0, sticky="new", padx=(14, 10), pady=(0, 2))
        self.sticky.bind("<Button-1>", lambda e: self._goto_step(self._sticky_step))
        self._sticky_step = ("", "")
        self.box = ctk.CTkTextbox(self, wrap="word", fg_color=T.BG_APP, text_color=T.TEXT_SEC, border_width=0,
                                  corner_radius=T.R_INSET, font=ctk.CTkFont(family=T.mono_family(), size=11))
        self.box.grid(row=4, column=0, sticky="nsew", padx=(12, 8), pady=(0, 8))
        self.grid_rowconfigure(3, weight=0)
        self.grid_rowconfigure(4, weight=1)
        self.tb = self.box._textbox
        self._tags()
        self.tb.configure(state="disabled", spacing1=1, spacing3=1)
        self.tb.bind("<MouseWheel>", self._on_wheel, add="+")

    def _tags(self):
        tb, mono = self.tb, T.mono_family()
        tb.tag_config("step", foreground=self.colour, font=(T.ui_family(), 11, "bold"), spacing1=10,
                      spacing3=3, background=T.BG_ELEV)
        tb.tag_config("marker", foreground=T.TEXT, background="#14233B", lmargin1=6, spacing1=4, spacing3=4)
        tb.tag_config("escalation", foreground="#FFB4AE", background="#3A1E22", lmargin1=6, spacing1=4, spacing3=4)
        tb.tag_config("hdr_in", foreground=T.TEXT_TERT, spacing1=6)
        tb.tag_config("hdr_out", foreground=self.colour, spacing1=6, font=(mono, 10, "bold"))
        tb.tag_config("in_body", foreground=T.TEXT_TERT, background=T.BG_ELEV, lmargin1=10, lmargin2=10)
        tb.tag_config("out", foreground=T.TEXT, lmargin1=8, lmargin2=8)
        tb.tag_config("think", foreground=T.TEXT_TERT, font=(mono, 10, "italic"), lmargin1=8, lmargin2=8)
        tb.tag_config("stat", foreground=T.TEXT_TERT, font=(mono, 9), lmargin1=8)
        tb.tag_config("tool_ok", foreground="#9AE6B4", background="#0F1F18", lmargin1=6, lmargin2=18)
        tb.tag_config("tool_bad", foreground="#FF8A84", background="#2A1618", lmargin1=6, lmargin2=18)
        tb.tag_config("tool_raw", foreground=T.TEXT_TERT, lmargin1=18, lmargin2=18)
        tb.tag_config("err", foreground="#FF8A84", background="#2A1618", lmargin1=6, lmargin2=18)
        tb.tag_config("md_h1", font=(T.ui_family(), 14, "bold"), foreground=T.TEXT, spacing1=6)
        tb.tag_config("md_h2", font=(T.ui_family(), 12, "bold"), foreground=T.TEXT, spacing1=4)
        tb.tag_config("md_h3", font=(T.ui_family(), 11, "bold"), foreground=T.TEXT)
        tb.tag_config("md_b", font=(T.ui_family(), 11, "bold"), foreground=T.TEXT)
        tb.tag_config("md_code", foreground="#F5D090", background=T.BG_ELEV_2)
        tb.tag_config("md_block", foreground="#D6DEEB", background=T.BG_ELEV_2, lmargin1=16, lmargin2=16)
        tb.tag_config("md_lang", foreground=T.TEXT_TERT, font=(mono, 9), lmargin1=16)
        for cat in ("cat_input", "cat_output", "cat_tool", "cat_error"):
            tb.tag_config(cat)
        tb.tag_raise("sel")

    # ── low-level insertion ──────────────────────────────────────────────────────────
    def _write(self, fn):
        self.tb.configure(state="normal")
        try:
            fn()
        finally:
            self.tb.configure(state="disabled")

    def _ins(self, text, *tags):
        self.tb.insert("end", text, tags)

    def _begin_event(self):
        self._seq += 1
        mark = f"ev{self._seq}"
        self.tb.mark_set(mark, "end-1c")
        self.tb.mark_gravity(mark, "left")
        self._marks.append(mark)
        return mark

    def _trim(self):
        while len(self._marks) > MAX_PER_ROLE:
            old = self._marks.pop(0)
            nxt = self._marks[0]
            try:
                self.tb.delete("1.0", nxt)
                self.tb.mark_unset(old)
            except tk.TclError:
                break
        self._steps = [s for s in self._steps if s[0] in self.tb.mark_names()]

    # ── events ───────────────────────────────────────────────────────────────────────
    def feed(self, ev):
        """Route one bus event. Held while paused; the header state always follows."""
        if ev["type"] == "state":
            self.state, self.state_since = ev["state"], ev["t"]
            return
        if ev["type"] != "chunk":
            self.events.append(ev)
            if len(self.events) > MAX_PER_ROLE:
                self.events.pop(0)
        if self.view_events is not None:         # looking at the full log: live events wait
            return
        if self.paused:
            self.pending.append(ev)
            return
        self._apply(ev)

    def feed_chunks(self, cid, text, thinking):
        c = self.calls.setdefault(cid, {"text": "", "thinking": "", "mark": None, "dirty": False, "last": 0.0})
        c["text"] += text
        c["thinking"] += thinking
        if self.view_events is not None:
            return
        if self.paused:
            self.pending.append({"type": "chunk", "call_id": cid, "text": text, "thinking": thinking})
            return
        self._apply_chunk(cid, text, thinking)

    def _apply(self, ev):
        t = ev["type"]
        self._write(lambda: self._render_event(ev, t))
        if t in ("step", "call_end", "tool_call", "call_start", "error", "retry", "handoff", "escalation", "guard", "parse"):
            self._trim()
        self._apply_filter()

    def _render_event(self, ev, t):
        if t == "step":
            mark = self._begin_event()
            self.cur_step = (ev["step_id"], ev["step"])
            self._steps.append((mark, ev["step_id"], ev["step"]))
            tag = f"stp{self._seq}"
            self._ins(f"\n━ {ev['step'] or ev['step_id']}", "step", tag)
            self._ins(f"   {ev['step_id']}\n" if ev["step_id"] not in ("plan", "review") else "\n", "step", tag)
            self.tb.tag_bind(tag, "<Button-1>", lambda e, s=(ev["step_id"], ev["step"]): self._goto_step(s))
            self.tb.tag_bind(tag, "<Enter>", lambda e: self.tb.configure(cursor="hand2"))
            self.tb.tag_bind(tag, "<Leave>", lambda e: self.tb.configure(cursor="xterm"))
        elif t == "handoff":
            self._begin_event()
            frm, to = ev["frm"].title(), ev["to"].title()
            arrow = "⇢" if ev["frm"] == "planner" else "⇠"
            what = (f"{frm} sent step {ev['handoff_step']} to {to}: {ev['handoff_title']}"
                    if ev["frm"] == "planner" else f"{frm} reported to {to}: {ev['handoff_title']}")
            self._ins(f" {arrow} {what}\n", "marker", "cat_marker")
        elif t == "escalation":
            self._begin_event()
            self._ins(f" ▲ Escalation: {ev['frm'].title()} → {ev['to'].title()}  "
                      f"{_short(ev['reason'], 260)}\n", "escalation", "cat_error")
        elif t == "call_start":
            self._begin_event()
            self._render_call_start(ev)
        elif t == "call_end":
            self._render_call_end(ev)
        elif t == "tool_call":
            self._begin_event()
            ok = ev.get("ok")
            args = " ".join(f"{k}={_short(v, 50)}" for k, v in (ev.get("args") or {}).items())
            self._ins(f" ⚙ {ev['name']}  {_short(args, 110)}  →  {_short(ev.get('result', ''), 100)}  "
                      f"({ev.get('duration_ms', 0)} ms)\n", "tool_ok" if ok else "tool_bad", "cat_tool")
            if self.mode == "Raw":
                self._ins(f"   call:   {ev.get('raw', '')}\n   result: {ev.get('result', '')}\n",
                          "tool_raw", "cat_tool")
        elif t == "retry":
            self._begin_event()
            code = f", HTTP {ev['status']}" if ev.get("status") else ""
            self._ins(f" ↻ Retry {ev['attempt']}/{ev['of']} in {ev['delay']}s  ({ev['kind']}{code})  "
                      f"{_short(ev['message'], 160)}\n", "err", "cat_error")
        elif t == "error":
            self._begin_event()
            code = f" HTTP {ev['status']}" if ev.get("status") else ""
            self._ins(f" ✗ {ev['kind']}{code}  attempt {ev['attempt']}: {_short(ev['message'], 200)}\n",
                      "err", "cat_error")
        elif t == "fallback":
            self._begin_event()
            self._ins(f" ⇄ Fallback: {ev['frm']} → {ev['to']}\n", "err", "cat_error")
        elif t == "parse":
            self._begin_event()
            self._seq += 1
            ht, bt = f"psh{self._seq}", f"psb{self._seq}"
            bad = ev.get("outcome") in ("degenerate", "truncated", "unparseable")
            label = {"block": "block", "json": "JSON", "fence": "fence-salvaged", "inline": "inline-salvaged",
                     "raw": "raw-code salvaged"}.get(ev.get("outcome"), ev.get("outcome", ""))
            bits = [f"parse: {label}"] + ([f"file: {ev['path']}"] if ev.get("path") else []) + \
                   ([f"mode: {ev['mode']}"] if ev.get("mode") else []) + ([f"retry: {ev['retry']}"] if ev.get("retry") else [])
            self.collapsed.setdefault(bt, True)
            self._ins(" \u25b8 " + "  \u00b7  ".join(bits) + "\n", "err" if bad else "stat", "cat_output", ht)
            self.tb.tag_bind(ht, "<Button-1>", lambda e, b=bt, h=ht: self._toggle_body(b, h))
            self._ins((ev.get("raw") or "(empty)") + "\n", "in_body", "cat_output", bt)
            self.tb.tag_config(bt, elide=True)
        elif t == "guard":
            self._begin_event()
            kind = ev.get("kind", "")
            if kind == "restored":
                self._ins(f" ↺ Restored {ev.get('path', '')} from the last-good backup: {_short(ev.get('reason', ''), 160)}\n",
                          "tool_ok", "cat_tool")
            else:
                label = {"rejected": "Write REJECTED", "truncated": "Reply TRUNCATED", "empty": "Reply EMPTY",
                         "escalated": "Escalated to the Brain",
                         "brain_fallback": "Brain fallback"}.get(kind, kind)
                self._ins(f" ⛔ {label} {ev.get('path', '')}: {_short(ev.get('reason', ''), 220)}  "
                          "(file on disk kept)\n", "err", "cat_error")
        elif t in ENGINE_EVENTS:                      # Local Coding Engine: Claude Code CLI / proxy / upstream
            text, bad = engine_line(ev)
            if text:
                self._begin_event()
                self._ins(f" {text}\n", "err" if bad else "stat", "cat_error" if bad else "cat_tool")

    def _render_call_start(self, ev):
        cid = ev["call_id"]
        body_tag = f"inb{cid}"
        self.collapsed.setdefault(body_tag, True)
        extra = (f"  ·  attempt {ev['attempt']}" if ev.get("attempt", 1) > 1 else "") + \
                ("  ·  fallback" if ev.get("fallback") else "") + \
                (f"  ·  agent {ev['agent']}" if ev.get("agent") else "")
        hdr_tag = f"inh{cid}"
        self._ins(f"\n ▸ Input  ·  {ev['chars']:,} chars  ·  ~{ev['tokens_est']:,} tok{extra}"
                  f"   {ev.get('provider', '')}/{ev.get('model', '')}\n", "hdr_in", "cat_input", hdr_tag)
        self.tb.tag_bind(hdr_tag, "<Button-1>", lambda e, bt=body_tag, ht=hdr_tag: self._toggle_body(bt, ht))
        self._ins(ev.get("prompt", "") + "\n", "in_body", "cat_input", body_tag)
        self.tb.tag_config(body_tag, elide=True)
        self._ins(" ◂ Output\n", "hdr_out", "cat_output")
        c = self.calls.setdefault(cid, {"text": "", "thinking": "", "mark": None, "dirty": False, "last": 0.0})
        self.tb.mark_set(f"out{cid}", "end-1c")
        self.tb.mark_gravity(f"out{cid}", "left")
        c["mark"] = f"out{cid}"

    def _toggle_body(self, body_tag, hdr_tag):
        self.collapsed[body_tag] = not self.collapsed.get(body_tag, True)
        self._apply_filter()
        # chevron on the header line
        rng = self.tb.tag_ranges(hdr_tag)
        if rng:
            self.tb.configure(state="normal")
            first = self.tb.get(rng[0], f"{rng[0]}+3c")
            new = (" ▾ " if not self.collapsed[body_tag] else " ▸ ")
            if first.startswith(" ▸ ") or first.startswith(" ▾ "):
                self.tb.delete(rng[0], f"{rng[0]}+3c")
                self.tb.insert(rng[0], new, ("hdr_in", "cat_input", hdr_tag))
            self.tb.configure(state="disabled")

    def _apply_chunk(self, cid, text, thinking):
        """Append streamed tokens as they arrive. (Pretty formatting is applied once the reply is
        complete: re-rendering a growing reply on every flush would be quadratic.)"""
        c = self.calls.get(cid)
        if not c or not c.get("mark"):
            return

        def go():
            if thinking:
                self._ins(thinking, "think", "cat_output")
            if text:
                col = c.get("col", 0)
                if "\n" in text:
                    col = len(text.rsplit("\n", 1)[1])
                else:
                    col += len(text)
                if col > SOFT_WRAP:                  # visual break only; the event text is untouched
                    text_out, col = text + "\n", 0
                else:
                    text_out = text
                c["col"] = col
                self._ins(text_out, "out", "cat_output")
        self._write(go)
        self._apply_filter()

    def _render_out(self, cid, final=False):
        c = self.calls.get(cid)
        if not c or not c.get("mark"):
            return

        def go():
            self.tb.delete(c["mark"], "end-1c")
            self._insert_reply(c["text"], c["thinking"], final)
        self._write(go)
        c["dirty"], c["last"] = False, time.time()

    @staticmethod
    def _soft(text):
        """Break very long unbroken lines for display (Raw copy/transcripts use the original)."""
        out = []
        for line in text.split("\n"):
            while len(line) > SOFT_WRAP + 40:
                cut = line.rfind(" ", 0, SOFT_WRAP)
                cut = cut if cut > SOFT_WRAP // 2 else SOFT_WRAP
                out.append(line[:cut])
                line = line[cut:].lstrip(" ")
            out.append(line)
        return "\n".join(out)

    def _insert_reply(self, text, thinking, final=True):
        tb = self.tb
        tb.mark_set("insert", "end-1c")
        if thinking:
            self._ins("[thinking] " + thinking.strip() + "\n", "think", "cat_output")
        if len(text) > PRETTY_MAX_CHARS or self.mode == "Raw":
            self._ins(self._soft(text), "out", "cat_output")
            return
        js = try_json(text) if final else None
        body = f"```json\n{js}\n```" if js else text
        self._markdown(body)

    def _markdown(self, text):
        segs = []                                   # (text, tag) pairs, inserted in batches

        def add(t, tag):
            segs.append((t, tag))
        in_code = False
        for line in text.split("\n"):
            if line.strip().startswith("```"):
                in_code = not in_code
                if in_code:
                    add((line.strip()[3:] or "code") + "\n", "md_lang")
                continue
            if in_code:
                add(line + "\n", "md_block")
                continue
            m = re.match(r"^(#{1,3})\s+(.*)", line)
            if m:
                add(m.group(2) + "\n", f"md_h{len(m.group(1))}")
                continue
            b = re.match(r"^(\s*)[-*]\s+(.*)", line)
            if b:
                add(f"{b.group(1)}\u2022 ", "out")
                line = b.group(2)
            for part in _INLINE.split(line):
                if part.startswith("**") and part.endswith("**") and len(part) > 4:
                    add(part[2:-2], "md_b")
                elif part.startswith("`") and part.endswith("`") and len(part) > 2:
                    add(part[1:-1], "md_code")
                elif part:
                    add(part, "out")
            add("\n", "out")
        for i in range(0, len(segs), 300):
            args = []
            for t, tag in segs[i:i + 300]:
                args += [t, (tag, "cat_output")]
            self.tb.insert("end", *args)

    def _render_call_end(self, ev):
        cid = ev["call_id"]
        c = self.calls.setdefault(cid, {"text": "", "thinking": "", "mark": None, "dirty": False, "last": 0.0})
        if ev.get("ok"):
            c["text"], c["thinking"] = ev.get("text", c["text"]), ev.get("thinking", c["thinking"])
            if c.get("mark"):
                self.tb.delete(c["mark"], "end-1c")
                self._insert_reply(c["text"], c["thinking"], True)
            tps = None
            gen_ms = (ev.get("total_ms") or 0) - (ev.get("ttft_ms") or 0)
            if ev.get("tokens_out") and gen_ms > 0:
                tps = ev["tokens_out"] / (gen_ms / 1000)
            est = "~" if ev.get("estimated") else ""
            bits = [f"{est}{ev.get('tokens_in', 0):,} in", f"{est}{ev.get('tokens_out', 0):,} out"]
            if tps:
                bits.append(f"{tps:.0f} tok/s")
            if ev.get("ttft_ms") is not None:
                bits.append(f"first token {ev['ttft_ms'] / 1000:.2f}s")
            bits.append(f"{(ev.get('total_ms') or 0) / 1000:.1f}s")
            reason = ev.get("done_reason") or ""
            if reason:
                bits.append(f"done: {reason}")
            self._ins("\n  ✓ " + "  ·  ".join(bits) + "\n", "stat", "cat_output")
            if reason == "degenerate":
                self._ins("  ⚠ STOPPED EARLY: the reply was looping / emitting a base64 blob\n", "err", "cat_error")
            elif reason == "length":
                self._ins("  ⚠ TRUNCATED: the reply hit the output limit (done_reason=length)\n", "err", "cat_error")
            elif not (ev.get("text") or "").strip():
                self._ins("  ⚠ EMPTY reply\n", "err", "cat_error")
            self.stats.update({"in": self.stats["in"] + ev.get("tokens_in", 0),
                               "out": self.stats["out"] + ev.get("tokens_out", 0),
                               "est": self.stats["est"] or bool(ev.get("estimated")), "tps": tps,
                               "ttft": ev.get("ttft_ms"), "total": ev.get("total_ms")})
        else:
            self._ins(f"\n  ✗ call failed: {_short(ev.get('error', ''), 200)}\n", "err", "cat_error")
        c["mark"] = None
        self._begin_event()

    # ── filter / collapse ────────────────────────────────────────────────────────────────
    def _apply_filter(self):
        hidden = HIDDEN_BY_FILTER[self.filter]
        for cat in ("cat_input", "cat_output", "cat_tool", "cat_error"):
            self.tb.tag_config(cat, elide=cat in hidden)
        for tag, closed in self.collapsed.items():
            self.tb.tag_config(tag, elide=closed or "cat_input" in hidden)

    def _on_filter(self, value):
        self.filter = value
        self._apply_filter()

    def _on_mode(self, value):
        self.mode = value
        self.rebuild()

    # ── controls ──────────────────────────────────────────────────────────────────────────
    def _on_auto(self):
        self.autoscroll = bool(self.auto_var.get())
        if self.autoscroll:
            self.tb.see("end")

    def _on_wheel(self, e):
        if e.delta > 0 and self.autoscroll:        # scrolling up: stop following
            self.autoscroll = False
            self.auto_var.set(False)

    def jump_latest(self):
        self.autoscroll = True
        self.auto_var.set(True)
        self.tb.see("end")

    def toggle_pause(self):
        self.paused = not self.paused
        if self.paused:
            self.pause_btn.configure(text="Resume", fg_color=T.ORANGE, text_color="#1A1100")
            return
        self.pause_btn.configure(text="Pause", fg_color=T.BG_ELEV_2, text_color=T.TEXT_SEC)
        held, self.pending = self.pending, []
        for ev in held:                              # nothing was lost while frozen
            if ev["type"] == "chunk":
                self._apply_chunk(ev["call_id"], ev["text"], ev["thinking"])
            else:
                self._apply(ev)
        for cid, c in self.calls.items():
            if c.get("dirty"):
                self._render_out(cid)

    def copy_transcript(self):
        text = self.transcript_text()
        self.clipboard_clear()
        self.clipboard_append(text)

    def transcript_text(self):
        out = []
        for ev in (self.view_events if self.view_events is not None else self.events):
            ts = time.strftime("%H:%M:%S", time.localtime(ev["t"]))
            t = ev["type"]
            if t == "step":
                out.append(f"\n=== [{ts}] {ev['step']} ({ev['step_id']}) ===")
            elif t == "handoff":
                out.append(f"[{ts}] HANDOFF {ev['frm']} -> {ev['to']}: {ev['handoff_title']}")
            elif t == "escalation":
                out.append(f"[{ts}] ESCALATION {ev['frm']} -> {ev['to']}: {ev['reason']}")
            elif t == "call_start":
                out.append(f"[{ts}] INPUT ({ev['chars']} chars)\n{ev.get('prompt', '')}")
            elif t == "call_end":
                out.append(f"[{ts}] OUTPUT\n{ev.get('text', '')}" if ev.get("ok")
                           else f"[{ts}] CALL FAILED: {ev.get('error', '')}")
            elif t == "tool_call":
                out.append(f"[{ts}] TOOL {ev['name']} {ev.get('raw', '')}\n  -> {ev.get('result', '')}")
            elif t in ("error", "retry", "fallback"):
                out.append(f"[{ts}] {t.upper()} {ev.get('kind', '')} {ev.get('message', '')} "
                           f"{ev.get('frm', '')} {ev.get('to', '')}".rstrip())
        return redact.redact("\n".join(out))

    def clear(self):
        self.events.clear()
        self.pending.clear()
        self.calls.clear()
        self.collapsed.clear()
        self._marks.clear()
        self._steps.clear()
        self.stats = {"in": 0, "out": 0, "est": False, "tps": None, "ttft": None, "total": None}
        self._write(lambda: self.tb.delete("1.0", "end"))

    def toggle_log(self):
        """Replace the in-memory view with everything from the session log file, and back."""
        if self.view_events is None:
            self.view_events = bus.read_log(role=self.role)
            self.log_btn.configure(text="Back to live", fg_color=T.BLUE, text_color="#FFFFFF")
            self.rebuild(self.view_events)
        else:
            self.view_events = None
            self.log_btn.configure(text="Load full log", fg_color=T.BG_ELEV_2, text_color=T.TEXT_SEC)
            self.rebuild()

    def rebuild(self, events=None):
        """Redraw from events (Pretty/Raw switch, or the full log)."""
        events = list(self.events if events is None else events)
        self._write(lambda: self.tb.delete("1.0", "end"))
        self._marks.clear()
        self._steps.clear()
        saved_calls, self.calls = self.calls, {}
        for ev in events:
            if ev["type"] == "state":
                continue
            if ev["type"] == "call_start":
                self.calls[ev["call_id"]] = {"text": "", "thinking": "", "mark": None, "dirty": False, "last": 0}
            self._write(lambda ev=ev: self._render_event(ev, ev["type"]))
        # a call still streaming keeps its text and continues to receive chunks
        for cid, c in saved_calls.items():
            mine = self.calls.get(cid)
            if mine is not None and mine.get("mark"):
                mine["text"], mine["thinking"] = c["text"], c["thinking"]
                self._render_out(cid)
        for cid, c in saved_calls.items():
            self.calls.setdefault(cid, c)
        self._apply_filter()
        if self.autoscroll:
            self.tb.see("end")

    # ── periodic updates ──────────────────────────────────────────────────────────────────────
    def after_batch(self):
        if not self.paused and self.view_events is None:
            for cid, c in self.calls.items():
                if c.get("dirty") and time.time() - c["last"] >= PRETTY_EVERY:
                    self._render_out(cid)
            if self.autoscroll and time.time() - getattr(self, "_last_see", 0) > 0.12:
                self.tb.see("end")
                self._last_see = time.time()

    def refresh_header(self):
        try:
            r = llm.resolve_role(self.role)
            cfg = llm.configs().get(r["provider"])
            self.model_lbl.configure(text=f"{cfg.name if cfg else r['provider']} · {r['model'] or 'no model'}")
            pid = r["provider"]
            dot = {"ok": T.GREEN, "fail": T.RED}.get((llm.status.get(pid) or ("",))[0], T.TEXT_TERT)
        except Exception:
            dot = T.TEXT_TERT
        label, colour = STATE_TEXT.get(self.state, STATE_TEXT["idle"])
        if self.state == "idle":
            self.state_badge.set(label, dot if dot != T.TEXT_TERT else colour)
        else:
            self.state_badge.set(label, colour)
        step = self.cur_step[1] or self.cur_step[0]
        elapsed = f"   ·   {fmt_duration(time.time() - self.state_since)}" if self.state != "idle" else ""
        self.step_lbl.configure(text=(f"Step: {step}" if step else "No step yet") + elapsed)
        s = self.stats
        est = "~" if s["est"] else ""
        bits = [f"in {est}{s['in']:,}", f"out {est}{s['out']:,}"]
        bits.append(f"{s['tps']:.0f} tok/s" if s["tps"] else "-- tok/s")
        bits.append(f"first token {s['ttft'] / 1000:.2f}s" if s["ttft"] is not None else "first token --")
        self.stat_lbl.configure(text="   ".join(bits))
        if self.paused:
            self.pause_btn.configure(text=f"Resume ({len(self.pending)})")
        self._update_sticky()

    def _update_sticky(self):
        if not self._steps:
            self.sticky.configure(text="  no steps yet")
            self._sticky_step = ("", "")
            return
        try:
            top = self.tb.index("@0,0")
            cur = self._steps[0]
            for st in self._steps:
                if self.tb.compare(st[0], "<=", top):
                    cur = st
                else:
                    break
        except tk.TclError:
            return
        self._sticky_step = (cur[1], cur[2])
        self.sticky.configure(text=f"  ■ {cur[2] or cur[1]}" + (f"   ({cur[1]})" if cur[1] not in
                                                                  ("plan", "review", "") else ""))

    def _goto_step(self, step):
        if step and step[0] and step[0] not in ("plan", "review"):
            self.app.focus_plan_step(step[0])


class ModelMonitor(ctk.CTkFrame):
    """The tab: a column per role, a pump that drains monitor.bus."""

    def __init__(self, master, app, on_activity=None):
        super().__init__(master, fg_color=T.BG_APP)
        self.app, self.on_activity = app, on_activity
        self.body = ctk.CTkFrame(self, fg_color="transparent")
        self.cols = {r: MonitorColumn(self.body, r, app) for r in ROLES}
        self.show = {"planner": True, "coder": True, "reviewer": False}
        self._tick = 0
        self._active = False
        self._job = None
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.grid(row=0, column=0, sticky="ew", pady=(2, 8))
        bar.grid_columnconfigure(5, weight=1)
        ctk.CTkLabel(bar, text="Model Monitor", text_color=T.TEXT,
                     font=ctk.CTkFont(family=T.ui_family(), size=15, weight="bold")
                     ).grid(row=0, column=0, padx=(4, 14))
        self.vars = {}
        for i, r in enumerate(ROLES):
            v = ctk.BooleanVar(value=self.show[r])
            self.vars[r] = v
            cb = ctk.CTkCheckBox(bar, text=T.AGENT_LABEL[r], variable=v, width=20, height=20,
                                 checkbox_width=18, checkbox_height=18, text_color=T.AGENT_COLOR[r],
                                 fg_color=T.AGENT_COLOR[r], hover_color=T.AGENT_COLOR[r],
                                 font=ctk.CTkFont(size=12, weight="bold"), command=self.layout_columns)
            cb.grid(row=0, column=1 + i, padx=6)
            setattr(self, f"cb_{r}", cb)
        self.info = ctk.CTkLabel(bar, text="", anchor="e", text_color=T.TEXT_TERT, font=ctk.CTkFont(size=10))
        self.info.grid(row=0, column=5, sticky="e", padx=6)
        self.body.grid(row=1, column=0, sticky="nsew")
        self.body.grid_rowconfigure(0, weight=1)
        self.layout_columns()

    # -- columns ------------------------------------------------------------------------------
    def reviewer_distinct(self):
        try:
            p, c = llm.resolve_role("planner"), llm.resolve_role("reviewer")
            rv = self.app_settings_role("reviewer")
            if rv.get("use_planner") or not rv.get("model"):
                return False
            return (p["provider"], p["model"]) != (c["provider"], c["model"])
        except Exception:
            return False

    def app_settings_role(self, role):
        import settings
        return settings.get().role(role)

    def layout_columns(self):
        distinct = self.reviewer_distinct()
        self.cb_reviewer.configure(state="normal" if distinct else "disabled")
        if not distinct:
            self.vars["reviewer"].set(False)
        elif not self._reviewer_seen:
            self.vars["reviewer"].set(True)               # a distinct Reviewer appears by default
        self._reviewer_seen = distinct
        for c in self.body.grid_slaves():
            c.grid_forget()
        shown = [r for r in ROLES if self.vars[r].get() and (r != "reviewer" or distinct)]
        for i in range(3):
            self.body.grid_columnconfigure(i, weight=0, uniform="")
        for i, r in enumerate(shown):
            self.body.grid_columnconfigure(i, weight=1, uniform="mm")
            self.cols[r].grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 4, 4))

    _reviewer_seen = False

    def destroy(self):
        if self._job is not None:
            try:
                self.after_cancel(self._job)
            except Exception:
                pass
            self._job = None
        super().destroy()

    # -- pump --------------------------------------------------------------------------------------
    def start(self):
        if self._job is None:
            self._job = self.after(PUMP_MS, self._pump)

    def _pump(self):
        self._job = None
        try:
            self._drain()
            self._tick += 1
            if self._tick % 4 == 0:
                for col in self.cols.values():
                    col.refresh_header()
                path = bus.log_path
                self.info.configure(text=f"session log: {path}" if path else "")
            if self._tick % 60 == 0:
                self.layout_columns()
        except Exception as e:                          # the monitor must never take the app down
            try:
                self.app.log_terminal(f"Model Monitor error: {type(e).__name__}: {e}", tag="error")
            except Exception:
                pass
        try:
            self._job = self.after(PUMP_MS, self._pump)
        except tk.TclError:
            self._job = None

    def _drain(self):
        evs = []
        for _ in range(4000):
            try:
                evs.append(bus.q.get_nowait())
            except Exception:
                break
        buf = {}                                         # (role, call_id) -> [text, thinking] in arrival order

        def flush(role=None):
            for key in [k for k in buf if role is None or k[0] == role]:
                text, think = buf.pop(key)
                self.cols[key[0]].feed_chunks(key[1], text, think)
        for ev in evs:
            role = ev.get("role", "")
            if ev["type"] == "chunk":
                b = buf.setdefault((role, ev["call_id"]), ["", ""])
                b[0] += ev.get("text", "")
                b[1] += ev.get("thinking", "")
                continue
            flush(role if role else None)
            if role in self.cols:
                self.cols[role].feed(ev)
            elif not role:
                for col in self.cols.values():
                    col.feed(ev)
        flush()
        if evs:
            for col in self.cols.values():
                col.after_batch()
            active = any(c.state in ("thinking", "streaming") for c in self.cols.values())
            if active != self._active:
                self._active = active
                if self.on_activity:
                    self.on_activity(active)
        elif self._active and not any(c.state in ("thinking", "streaming") for c in self.cols.values()):
            self._active = False
            if self.on_activity:
                self.on_activity(False)
