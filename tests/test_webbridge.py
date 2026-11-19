"""Web bridge: engine calls become events, a run goes plan -> review -> approve -> execute, ask_user blocks until
the page answers (Stop answers with the safe option), keys never reach the page. Run: python tests/test_webbridge.py"""
import os
import sys
import tempfile
import threading
import time

tmp = tempfile.mkdtemp()
os.environ["APPDATA"] = tmp
os.environ["USERPROFILE"] = tmp
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import agent_core  # noqa: E402
import settings  # noqa: E402
import webbridge  # noqa: E402
from plan import Plan  # noqa: E402

api = webbridge.Api(workspace=tmp)
st = api.init()
assert st["workspace"] == tmp and len(st["agents"]) == 3 and "premium" in st["tiers"]

# a stand-in engine: planning shows a plan; execution asks one question, writes a log, finishes
calls = {}


def fake_planning(ui, goal, goal_type, hints):
    def go():
        ui.log_terminal("planning " + goal + " key sk-abcdefghijklmnopqrstuvwxyz0123")
        plan = Plan.from_data({"complexity": "low", "reasoning": "r", "steps": [
            {"id": "s1", "title": "Write index.html", "instruction": "markup", "files": ["index.html"]}]})
        ui.show_plan(plan, goal, goal_type, hints, {"analysis": "small"})
    threading.Thread(target=go, daemon=True).start()


def fake_agent(ui, goal, goal_type, plan=None, hints=""):
    def go():
        calls["answer"] = ui.ask_user("Limit reached", "4 steps failed", ["Continue", "Stop"])
        ui.log_ai_step(1, 1, '{"tool":"write_file","path":"index.html","content":"<h1>x</h1>"}')
        ui.log_ai_result(True, "Written -> index.html")
        ui._increment_tokens(1234)
        ui.log_ai_status("Complete", "1 step")
        ui.set_running(False)
    threading.Thread(target=go, daemon=True).start()


agent_core.start_planning_thread = fake_planning
agent_core.start_agent_thread = fake_agent
settings.get().data["ui"]["run_mode"] = "review"

assert api.run("  ")["ok"] is False
assert api.run("Kiln landing page", "Web Design", "warm")["ok"]
assert api.run("again")["ok"] is False, "one run at a time"


def wait_for(kind, timeout=5):
    t0, seen = time.time(), []
    while time.time() - t0 < timeout:
        evs = api.events()["events"]
        seen += evs
        hit = [e for e in seen if e["type"] == kind]
        if hit:
            return hit[-1], seen
        time.sleep(0.05)
    raise AssertionError(f"no {kind} event; saw {[e['type'] for e in seen]}")


plan_ev, seen = wait_for("plan")
assert plan_ev["review"] is True and plan_ev["plan"]["steps"][0]["title"] == "Write index.html"
assert any(e["type"] == "goal" for e in seen) and any(e["type"] == "running" and e["running"] for e in seen)
logs = [e["text"] for e in seen if e["type"] == "log"]
assert logs and all("sk-abcdefghijklmnopqrstuvwxyz0123" not in t for t in logs), "keys are redacted before the page"

assert api.approve_plan()["ok"]
ask, _ = wait_for("ask")
assert ask["buttons"] == ["Continue", "Stop"] and api.answer(ask["id"], "Continue")["ok"]
done, seen = wait_for("status")
time.sleep(0.2)
seen += api.events()["events"]
assert calls["answer"] == "Continue"
assert any(e["type"] == "step" and e["path"] == "index.html" for e in seen)
assert api.events()["tokens"] == 1234 and api.ui.running is False

# Stop while a question is open: the engine gets the safe (last) answer without the page
api.ui._stop_requested = False
box = {}
th = threading.Thread(target=lambda: box.setdefault("a", api.ui.ask_user("Q", "m", ["Keep going", "Stop"])))
th.start()
time.sleep(0.3)
api.stop()
th.join(3)
assert box.get("a") == "Stop"

# options persist
assert api.set_option("tier", "premium")["ok"] and settings.get().tier == "premium"
assert api.set_option("engine", "trio")["ok"] and settings.get().orchestration()["engine"] == "trio"
assert api.set_option("tier", "nonsense")["ok"] is False
# sidebar APIs: shapes, and no key material in anything the page can read
import json  # noqa: E402
provs = api.providers()
assert provs and all({"id", "name"} <= set(p) for p in provs)
perf = api.perf()
assert {"cpu", "gpu", "vram", "ram", "vram_text"} <= set(perf)
mem = api.memory()
assert {"sessions", "files", "facts", "last_goal"} <= set(mem)
blob = json.dumps([provs, api.agents(), st]).lower()
assert "api_key" not in blob and "sk-" not in blob
r = api.set_role("reviewer", "", "", True)
assert r["ok"] and [a for a in r["agents"] if a["role"] == "reviewer"][0]["same_as_planner"]

# Settings > Design: stock photo providers. The page sees presence of a key, never a value, and an image key
# is stored under img_<pid> so it can never overwrite a model provider's credential.
from pathlib import Path  # noqa: E402

import images  # noqa: E402
import secrets_store  # noqa: E402
ips = api.settings_get()["design"]["image_providers"]
assert [p["id"] for p in ips] == list(images.ORDER)
assert all({"id", "name", "needs_key", "has_key", "enabled", "note", "rate"} <= set(p) for p in ips)
assert [p["needs_key"] for p in ips if p["id"] in ("openverse", "commons")] == [False, False]
assert api.set_image_provider("flickr", False)["ok"] and not api.settings_get()["design"]["image_providers"][3]["enabled"]
assert api.set_image_provider("nope", True)["ok"] is False and api.set_image_key("nope", "x")["ok"] is False
assert api.set_image_key("openverse", "x")["ok"] is False          # keyless: nothing to store
assert api.set_image_key("pexels", "PX-TEST-1")["ok"]
assert secrets_store.get_key("img_pexels") == "PX-TEST-1" and not secrets_store.has_key("pexels")
assert "PX-TEST-1" not in Path(settings.SETTINGS_FILE).read_text(encoding="utf-8")
assert api.settings_get()["design"]["image_providers"][0]["has_key"] is True
assert "PX-TEST-1" not in json.dumps(api.settings_get())
assert api.set_image_key("pexels", "")["ok"] and not api.settings_get()["design"]["image_providers"][0]["has_key"]
assert api.test_image_provider("flickr") == {"ok": False, "message": "no key saved"}
assert api.open_image_key_page("commons")["ok"] is False           # only POLICIES urls, and Commons has none
print("web bridge tests passed")
