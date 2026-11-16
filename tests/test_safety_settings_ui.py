"""Settings > General > Safety limits: shown with defaults, edits persist, bad input ignored."""
import json
import os
import sys
import tempfile

tmp = tempfile.mkdtemp()
os.environ["APPDATA"] = tmp
os.environ["USERPROFILE"] = tmp
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import settings  # noqa: E402
import agent  # noqa: E402

a = agent.AgentGUI()
res = {}


def go():
    a.open_settings()
    w = a._settings_win
    e = w.safety_entries
    res["defaults"] = {k: e[k].get() for k in e}
    e["max_steps"].delete(0, "end"); e["max_steps"].insert(0, "80"); w._save_safety("max_steps")
    e["max_runtime_min"].delete(0, "end"); e["max_runtime_min"].insert(0, "abc"); w._save_safety("max_runtime_min")
    e["max_planner_calls"].delete(0, "end"); e["max_planner_calls"].insert(0, "-3"); w._save_safety("max_planner_calls")
    w.replan_n.delete(0, "end"); w.replan_n.insert(0, "5"); w._save_replan_n()
    res["after"] = {k: e[k].get() for k in e}
    res["file"] = json.load(open(settings.SETTINGS_FILE, encoding="utf-8"))
    w._reset_safety()
    res["reset"] = {k: e[k].get() for k in e}
    a.destroy()


a.after(800, go)
a.update()
a.mainloop()
print(res["defaults"], res["after"], res["reset"])
assert res["defaults"] == {"max_steps": "60", "max_planner_calls": "25", "max_runtime_min": "45",
                           "max_consecutive_failures": "4"}
assert res["after"]["max_steps"] == "80" and res["after"]["max_runtime_min"] == "45" \
    and res["after"]["max_planner_calls"] == "25"                 # invalid input keeps old value
assert res["file"]["safety"]["max_steps"] == 80 and res["file"]["replan_every_n"] == 5
assert res["reset"]["max_steps"] == "60"
print("safety settings UI test passed")
