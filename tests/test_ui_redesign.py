"""Workspace redesign: header, agent cards, collapsible sidebar, performance dashboard, timeline
cards (states, duration, tokens, collapse, inline approval), collapsible plan / run configuration,
editor dirty marker, composer. Needs a display."""
import os
import sys
import tempfile
import time
from pathlib import Path

tmp = tempfile.mkdtemp()
os.environ["APPDATA"] = tmp
os.environ["USERPROFILE"] = tmp
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import customtkinter as ctk  # noqa: E402
import agent  # noqa: E402
import llm  # noqa: E402
import settings  # noqa: E402
import theme as T  # noqa: E402
from plan import Plan  # noqa: E402
from ui_kit import Collapsible  # noqa: E402

a = agent.AgentGUI()
res = {}


def walk(w):
    yield w
    for c in w.winfo_children():
        yield from walk(c)


def texts(root):
    return [str(w.cget("text")) for w in walk(root) if isinstance(w, ctk.CTkLabel)]


def badge(b):
    return b.cget("text").strip().strip("● ").strip()


def go():
    a.update()
    # ── header ────────────────────────────────────────────────────────────────
    res["hdr"] = (a.hdr_state.cget("text").strip(), a.hdr_workspace.cget("text").strip().startswith("Workspace"),
                  "Agent" in a.hdr_agents.cget("text"))
    # ── agent cards: distinct colours, presence states ──────────────────────────
    rows = a.role_panel.rows
    res["agent_colours"] = {r: rows[r].accent.cget("fg_color") for r in rows} == T.AGENT_COLOR
    res["agent_distinct"] = len(set(T.AGENT_COLOR.values())) == 3 and T.AGENT_COLOR["planner"] == "#4C8DFF"
    llm.status["ollama"] = ("ok", 5, "ok")
    for r in rows.values():
        r.refresh()
    online = [badge(rows[r].dot) for r in rows]
    rows["planner"].set_activity("busy")
    rows["coder"].set_activity("error")
    states = [badge(rows[r].dot) for r in ("planner", "coder", "reviewer")]
    rows["planner"].set_activity(None)
    rows["coder"].set_activity(None)
    res["presence"] = (online, states)
    res["agents_online"] = a.agents_online()
    # compact by default; model configuration expands on click
    res["collapsed"] = not rows["coder"].config.winfo_ismapped()
    rows["coder"].toggle_config()
    a.update()
    res["expanded"] = rows["coder"].config.winfo_ismapped()
    rows["coder"].toggle_config()
    # ── sidebar sections collapse and remember ───────────────────────────────────
    secs = [w for w in walk(a.sidebar) if isinstance(w, Collapsible)]
    res["sections"] = sorted(c.key for c in secs)
    perf = next(c for c in secs if c.key == "perf")
    res["perf_default_closed"] = not perf.body.winfo_ismapped()          # System performance starts collapsed
    perf.toggle()                                                       # open
    a.update()
    perf.toggle()                                                       # close again: remembered
    a.update()
    res["perf_closed"] = (not perf.body.winfo_ismapped(), settings.get().data["ui"]["collapsed"].get("perf"))
    perf.toggle()                                                       # open for the metrics checks below
    # ── performance dashboard: four metrics with graphs, temperatures, power ────────────
    a._set_metric("cpu", "50%", 50)
    a._set_metric("cpu", "60%", 60)
    a.update_hardware_telemetry.__func__  # noqa: B018  (the poller exists)
    res["metrics"] = sorted(a.metrics) == ["cpu", "gpu", "ram", "vram"]
    res["spark"] = len(a.metrics["cpu"]["spark"].data) >= 2
    res["temps"] = a.temp_gpu_lbl.cget("text").startswith("GPU") and a.temp_cpu_lbl.cget("text").startswith("CPU")
    res["power"] = a.power_lbl.cget("text").endswith("W")
    # ── file explorer ────────────────────────────────────────────────────────────────────
    ws = Path(a.current_workspace_path)
    (ws / "index.html").write_text("<p>x</p>", encoding="utf-8")
    a.written_files = {"index.html": 8}
    a.refresh_file_tree()
    a.update()
    lab = texts(a.file_tree)
    res["explorer"] = ("index.html" in lab, "●" in lab)
    # ── timeline cards ─────────────────────────────────────────────────────────────────────
    feed = a.ai_feed
    feed._last_tokens = 0
    a._token_counter = 1500
    c1 = feed.add_step(1, 0, "write_file", target="App.tsx", role=T.ROLE_CODING)
    res["card_running"] = (c1.state, badge(c1._chip), "tok" in c1._meta.cget("text"))
    time.sleep(1.2)
    feed.set_result(True, "Written -> App.tsx")
    res["card_done"] = (c1.state, badge(c1._chip), c1._meta.cget("text"))
    a._token_counter = 2300
    c2 = feed.add_step(2, 0, "run_command", target="npm run build", role=T.ROLE_CODING)
    feed.set_result(False, "FAILED (exit 1)")
    c3 = feed.add_step(3, 0, "plan", target="Plan", role=T.ROLE_BRAINSTORMING)
    feed.set_result(True, "Awaiting approval")
    c4 = feed.add_step(4, 0, "plan", target="Plan 2", role=T.ROLE_BRAINSTORMING)
    feed.set_result(False, "plan cancelled")
    res["states"] = (c2.state, c3.state, c4.state)
    res["bar_colours"] = (c1._bar.cget("fg_color"), c3._bar.cget("fg_color"))
    res["duration_text"] = c1._meta.cget("text")[:2] in ("1s", "2s")
    # collapse folds everything under the header
    c1.toggle_collapse()
    a.update()
    hidden = [w for w in c1.winfo_children() if getattr(w, "_collapsed_away", False)]
    res["collapse"] = (len(hidden) >= 1, c1._chev.cget("text"))
    c1.toggle_collapse()
    a.update()
    res["expand"] = c1._chev.cget("text")
    # inline approval buttons
    called = []
    c3.add_actions([("Approve & run", lambda: called.append("a"), "primary"),
                    ("Cancel", lambda: called.append("c"), "danger")])
    a.update()
    btns = [w for w in walk(c3) if isinstance(w, ctk.CTkButton)]
    for b in btns:
        b.invoke()
    res["inline"] = (sorted(b.cget("text") for b in btns), called)
    c3.clear_actions()
    c3.set_state("completed")
    res["resolved"] = c3.state
    # ── plan + run configuration sections ─────────────────────────────────────────────────
    plan = Plan.from_data({"complexity": "medium", "reasoning": "r", "steps": [
        {"id": f"s{i}", "title": f"T{i}", "instruction": "x"} for i in range(1, 11)]})
    for s_ in plan.steps[:4]:
        s_.status = "done"
    plan.steps[4].status = "active"
    a.update_checklist(plan)
    a.update()
    ps = a.plan_section
    res["plan_pill"] = (ps.count_lbl.cget("text").strip(), round(ps.progress.get(), 2))
    labs = texts(ps)
    res["numbered"] = "1. T1" in labs and "5. T5" in labs and labs.count("✓") == 4
    ps.toggle_open(False)
    a.update()
    res["plan_collapsed"] = (not ps.body.winfo_ismapped(), 0, 1)       # the splitter now shares the height
    ps.toggle_open(True)
    # the duplicated Run configuration table is gone; each agent row carries provider . model on one line
    res["cfg_collapsed"] = (not hasattr(a, "_cfg") and not hasattr(a, "model_info"), 0)
    rows = a.role_panel.rows
    res["models"] = all(rows[r].summary.cget("text") for r in rows) and \
        rows["reviewer"].summary.cget("text") == "Same as Planner"
    # ── editor: file chip, unsaved marker, Ctrl+S ─────────────────────────────────────────
    f = ws / "note.txt"
    f.write_text("hello", encoding="utf-8")
    a.open_file_in_editor(f)
    for _ in range(60):
        a.update()
        time.sleep(0.03)
        if a.editor.doc:
            break
    res["editor_clean"] = a.editor.doc is not None and not a.editor.doc.dirty
    a.editor.text.insert("end", " world")
    a.update()
    time.sleep(0.05)
    a.update()
    res["editor_dirty"] = a.editor.doc.dirty
    a.registry.run("file.save")                      # Ctrl+S is bound to this action
    a.update()
    res["editor_saved"] = (f.read_text(encoding="utf-8"), not a.editor.doc.dirty)
    # ── composer ring + placeholder ───────────────────────────────────────────────────────────
    a.center_tabs.set("AI Agent Mode")
    a.update()
    res["placeholder"] = "Enter instructions for your agents" in a.agent_goal_box.get("1.0", "end")
    a.agent_goal_box.focus_force()
    a.update()
    a.agent_goal_box.event_generate("<FocusIn>")
    a.update()
    res["ring"] = a.composer.band.winfo_exists()
    a.destroy()


a.after(900, go)
a.update()
a.mainloop()
print(res)
assert res["hdr"][1] and res["hdr"][2], res
assert res["agent_colours"] and res["agent_distinct"], res
assert res["presence"] == (["Online", "Online", "Online"], ["Busy", "Error", "Online"]), res
assert res["agents_online"] == 3 and res["collapsed"] and res["expanded"], res
assert res["sections"] == ["memory", "perf"] and res["perf_default_closed"] and res["perf_closed"] == (True, True), res
assert res["metrics"] and res["spark"] and res["temps"] and res["power"], res
assert res["explorer"] == (True, True), res
assert res["card_running"] == ("running", "Running", True), res
assert res["card_done"][:2] == ("completed", "Completed") and "tok" in res["card_done"][2], res
assert res["states"] == ("failed", "awaiting", "cancelled"), res
assert res["bar_colours"] == (T.CODER, T.PLANNER) and res["duration_text"], res
assert res["collapse"] == (True, "▸") and res["expand"] == "▾", res
assert res["inline"] == (["Approve & run", "Cancel"], ["a", "c"]) and res["resolved"] == "completed", res
assert res["plan_pill"] == ("4 / 10 completed", 0.4) and res["numbered"], res
assert res["plan_collapsed"] == (True, 0, 1), res
assert res["cfg_collapsed"] == (True, 0) and res["models"], res
assert res["editor_clean"] and res["editor_dirty"] and res["editor_saved"] == ("hello world", True), res
assert res["placeholder"] and res["ring"], res
print("ui redesign test passed")
