"""Settings > Design: toggles, per-component list, max heavy, override path -> persisted in
settings.json and reflected in the planner prompt. Needs a display."""
import json
import os
import sys
import tempfile

tmp = tempfile.mkdtemp()
os.environ["APPDATA"] = tmp
os.environ["USERPROFILE"] = tmp
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import agent  # noqa: E402
import agent_core  # noqa: E402
import reactbits  # noqa: E402
import settings  # noqa: E402

a = agent.AgentGUI()
res = {}


class UI:
    current_workspace_path = tmp


def saved():
    return json.load(open(settings.SETTINGS_FILE, encoding="utf-8"))["design"]


def go():
    a.open_settings()
    w = a._settings_win
    res["defaults"] = dict(saved()) if os.path.exists(settings.SETTINGS_FILE) else {}
    res["n_boxes"] = len(w.comp_vars)
    # toggles
    w.use_rb_var.set(False); w.use_rb_var._tk.call  # noqa: B018
    w.S.set_design(use_reactbits=bool(w.use_rb_var.get()))        # what the switch command does
    res["rb_off"] = saved()["use_reactbits"]
    w.use_rb_var.set(True); w.S.set_design(use_reactbits=True)
    # per-component list
    w.comp_vars["Aurora"].set(False); w._save_components()
    res["disabled"] = saved()["disabled_components"]
    w._set_components(lambda c: c["weight"] != "heavy")
    res["no_heavy"] = sorted(saved()["disabled_components"])
    w._set_components(lambda c: True)
    res["all_on"] = saved()["disabled_components"]
    # max heavy (clamped, bad input ignored)
    w.max_heavy.delete(0, "end"); w.max_heavy.insert(0, "1"); w._save_max_heavy()
    res["max1"] = saved()["max_heavy"]
    w.max_heavy.delete(0, "end"); w.max_heavy.insert(0, "abc"); w._save_max_heavy()
    res["max_after_bad"] = saved()["max_heavy"]
    w.max_heavy.delete(0, "end"); w.max_heavy.insert(0, "99"); w._save_max_heavy()
    res["max_clamped"] = saved()["max_heavy"]
    w.max_heavy.delete(0, "end"); w.max_heavy.insert(0, "1"); w._save_max_heavy()
    # the choices reach the planner prompt
    settings.get().set_ui(tier="premium")
    w.comp_vars["Particles"].set(False); w._save_components()
    ctx = agent_core.design_context("Web Design", "landing page for a coffee shop")
    p = agent_core.build_plan_prompt(UI(), "landing page for a coffee shop", "Web Design", "", "", ctx)
    res["prompt_has_skill"] = "DESIGN PLAYBOOK" in p
    res["prompt_no_particles"] = "- Particles [" not in p and "- Aurora [heavy]" in p
    res["prompt_heavy_cap"] = "at most 1" in p
    w.use_skill_var.set(False); w.S.set_design(use_skill=False)
    w.use_rb_var.set(False); w.S.set_design(use_reactbits=False)
    ctx = agent_core.design_context("Web Design", "landing page for a coffee shop")
    p = agent_core.build_plan_prompt(UI(), "landing page for a coffee shop", "Web Design", "", "", ctx)
    res["both_off_clean"] = all(x not in p for x in ("DESIGN PLAYBOOK", "REACT BITS", "SplitText"))
    # a fresh window reads the persisted state back
    w.destroy()
    a.open_settings()
    w2 = a._settings_win
    res["reopened"] = (w2.use_rb_var.get(), w2.use_skill_var.get(), w2.comp_vars["Particles"].get(),
                       w2.max_heavy.get())
    a.destroy()


a.after(800, go)
a.update()
a.mainloop()
print(res)
assert res["n_boxes"] == len(reactbits.components()) == 28
assert res["rb_off"] is False and res["disabled"] == ["Aurora"]
assert res["no_heavy"] == ["Aurora", "DotGrid", "Grainient", "MetaBalls", "Particles", "RippleGrid"]
assert res["all_on"] == [] and res["max1"] == 1 and res["max_after_bad"] == 1 and res["max_clamped"] == 10
assert res["prompt_has_skill"] and res["prompt_no_particles"] and res["prompt_heavy_cap"], res
assert res["both_off_clean"], res
assert res["reopened"] == (False, False, False, "1"), res
print("design settings UI test passed")
