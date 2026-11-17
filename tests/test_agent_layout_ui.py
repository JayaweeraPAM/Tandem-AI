"""AI Agent Mode layout: chat centre, plan + run settings on the right, locked controls while
running, real progress header, live hints, drawer below 1200 px. Needs a display."""
import os
import sys
import tempfile

tmp = tempfile.mkdtemp()
os.environ["APPDATA"] = tmp
os.environ["USERPROFILE"] = tmp
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import customtkinter as ctk  # noqa: E402
import agent  # noqa: E402
import agent_core  # noqa: E402
from plan import Plan  # noqa: E402

a = agent.AgentGUI()
res = {}


def walk(w):
    yield w
    for c in w.winfo_children():
        yield from walk(c)


def texts(root, kinds=(ctk.CTkLabel,)):
    return [str(w.cget("text")) for w in walk(root) if isinstance(w, kinds)]


def mk_plan(n=12):
    return Plan.from_data({"complexity": "medium", "reasoning": "A twelve step build.", "steps": [
        {"id": f"s{i}", "title": f"Step {i}", "instruction": f"do {i}"} for i in range(1, n + 1)]})


def go():
    a.update()
    # ── structure ────────────────────────────────────────────────────────────
    composer = a.composer.band
    res["composer_menus"] = [w for w in walk(composer) if isinstance(w, (ctk.CTkOptionMenu, ctk.CTkEntry))]
    res["composer_hint"] = "Enter to run · Shift+Enter for a new line" in a.agent_hint_lbl.cget("text")
    res["panel_w"] = a.right_panel.winfo_width()
    res["settings_in_right"] = all(m.winfo_toplevel() is a and a.composer.band in _parents(m)
                                   for m in a._run_setting_menus)        # Mode/Tier/Run/Engine are chips in the composer
    # right sidebar: files on top, plan below; composer centred, 420-760 px, inside the timeline pane
    res["files_over_plan"] = a.file_tree.winfo_rooty() < a.plan_section.winfo_rooty()
    pane = a.composer.host
    pill_x, pill_w = a.composer.pill[0], a.composer.pill[2]
    res["composer_geom"] = (420 <= pill_w <= 760, abs((pill_x + pill_w / 2) - pane.winfo_width() / 2) <= 2)
    res["footer_full"] = (a.footer.winfo_rootx() == a.winfo_rootx() and a.footer.winfo_width() == a.winfo_width()
                          and a.sb_outer.winfo_rooty() + a.sb_outer.winfo_height() <= a.footer.winfo_rooty()
                          and a.right_panel.winfo_rooty() + a.right_panel.winfo_height() <= a.footer.winfo_rooty())
    res["credit"] = (str(a.credit_lbl.cget("text_color")), a.credit_lbl.winfo_rootx() + a.credit_lbl.winfo_width()
                     <= a.winfo_rootx() + a.winfo_width())
    res["sidebar_ok"] = hasattr(a, "role_panel") and a.role_panel.winfo_exists()
    # ── idle: settings enabled, no goal chip ──────────────────────────────────────
    res["idle_enabled"] = all(str(m.cget("state")) == "normal" for m in a._run_setting_menus)
    res["chip_hidden_idle"] = not a.goal_chip.winfo_ismapped()
    # ── running: settings locked, hints editable, goal chip, Stop button ─────────────
    a.current_goal = "Build a coffee shop landing page"
    a._set_running_impl(True)
    a.update()
    res["locked"] = all(str(m.cget("state")) == "disabled" for m in a._run_setting_menus)
    res["hints_editable"] = str(a.agent_hint_entry.cget("state")) == "normal"
    res["chip_text"] = a.goal_chip.cget("text")
    res["chip_shown"] = a.goal_chip.winfo_ismapped()
    res["stop_btn"] = a.agent_send_btn.cget("text")
    # ── progress header follows the real plan ────────────────────────────────────────
    plan = mk_plan(12)
    for s in plan.steps[:3]:
        s.status = "done"
    plan.steps[3].status = "active"
    a.update_checklist(plan)
    a._log_ai_status_impl("Running", "")
    a.update()
    res["status4"] = (a.ai_status_lbl.cget("text"), a.ai_meta_lbl.cget("text"))
    labels = texts(a.plan_section)
    res["count4"] = a.plan_section.count_lbl.cget("text").strip() == "3 / 12 completed"
    res["ticks"] = labels.count("✓")
    res["active_mark"] = labels.count("▸")
    res["complexity_reasoning"] = "medium complexity" in labels and "A twelve step build." in labels
    plan.steps[3].status = "done"
    plan.steps[4].status = "active"
    a.update_checklist(plan)
    a._log_ai_status_impl("Running", "· write_file")
    a.update()
    res["status5"] = a.ai_meta_lbl.cget("text")
    res["count5"] = a.plan_section.count_lbl.cget("text").strip() == "4 / 12 completed" and texts(a.plan_section).count("✓") == 4
    plan.steps[4].status = "dropped"
    plan.steps[5].status = "active"
    a.update_checklist(plan)
    a.update()
    res["status_after_drop"] = a.ai_meta_lbl.cget("text")                    # 11 live steps now
    # ── hints edited mid-run reach the next replan ──────────────────────────────────────
    a.agent_hint_entry.insert(0, "use warm amber colours")
    a._on_hints_edit()
    p = agent_core.build_replan_prompt(a, "g", "Write code", plan, "review", {})
    res["hint_in_replan"] = "use warm amber colours" in p
    res["hint_note"] = a.agent_hint_note.cget("text")
    res["live_hints_coder"] = agent_core.live_hints(a, "old") == "use warm amber colours"
    # ── idle again ───────────────────────────────────────────────────────────────────────
    a._set_running_impl(False)
    a.update()
    res["unlocked"] = all(str(m.cget("state")) == "normal" for m in a._run_setting_menus)
    res["run_btn"] = a.agent_send_btn.cget("text")
    res["chip_gone"] = not a.goal_chip.winfo_ismapped()
    # ── drawer below 1200 px ───────────────────────────────────────────────────────────────
    a.geometry("1000x880")
    a.update()
    a._apply_layout()
    a.update()
    res["narrow"] = (not a._wide, a.drawer_btn.winfo_ismapped(), not a.right_panel.winfo_ismapped())
    a.toggle_drawer()
    a.update()
    res["drawer_open"] = (a.right_panel.winfo_ismapped(), a.right_panel.winfo_width())
    a.toggle_drawer()
    a.update()
    res["drawer_closed"] = not a.right_panel.winfo_ismapped()
    a.geometry("1500x900")
    a.update()
    a._apply_layout()
    a.update()
    res["wide_again"] = (a._wide, a.right_panel.winfo_ismapped(), not a.drawer_btn.winfo_ismapped())
    a.destroy()


def _parents(w):
    out = []
    while w is not None:
        out.append(w)
        w = getattr(w, "master", None)
    return out


a.after(800, go)
a.update()
a.mainloop()
print(res)
kinds = [type(w).__name__ for w in res["composer_menus"]]
assert kinds.count("CTkOptionMenu") == 4 and kinds.count("CTkEntry") == 1 and res["composer_hint"], res   # 4 chips + Context
assert res["panel_w"] == 340 and res["settings_in_right"] and res["sidebar_ok"], res
assert res["files_over_plan"] and res["composer_geom"] == (True, True) and res["footer_full"], res
assert res["credit"] == ("#FFFFFF", True), res
assert res["idle_enabled"] and res["chip_hidden_idle"], res
assert res["locked"] and res["hints_editable"] and res["chip_shown"], res
assert "Build a coffee shop landing page" in res["chip_text"] and res["stop_btn"].startswith("Stop"), res
assert res["status4"][0] == "Running" and res["status4"][1].startswith("step 4 of 12"), res
assert "of 0" not in res["status4"][1] and res["count4"] and res["ticks"] == 3 and res["active_mark"] == 1, res
assert res["complexity_reasoning"], res
assert res["status5"].startswith("step 5 of 12") and res["status5"].endswith("write_file") and res["count5"], res
assert res["status_after_drop"].startswith("step 5 of 11"), res                  # dropped steps leave the count
assert res["hint_in_replan"] and res["live_hints_coder"] and "next plan review" in res["hint_note"], res
assert res["unlocked"] and res["run_btn"].startswith("Run") and res["chip_gone"], res
assert res["narrow"] == (True, True, True) and res["drawer_open"] == (True, 340), res
assert res["drawer_closed"] and res["wide_again"] == (True, True, True), res
print("agent layout UI test passed")
