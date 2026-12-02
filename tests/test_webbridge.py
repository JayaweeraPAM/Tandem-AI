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

# ── Visual QA view: the page gets what the engine recorded, screenshots as small data URIs ──────
import io  # noqa: E402

import quality  # noqa: E402
import verifier  # noqa: E402
from PIL import Image  # noqa: E402

blank = api.visual_qa()
assert blank["ok"] and blank["has_round"] is False and blank["viewports"] == [] and blank["fixes"] == []

shots_dir = Path(tmp) / ".tandem" / "shots"
shots_dir.mkdir(parents=True, exist_ok=True)


def _png(path, colour, size=(1440, 1800)):
    b = io.BytesIO()
    Image.new("RGB", size, colour).save(b, "PNG")
    path.write_bytes(b.getvalue())
    return len(b.getvalue())


raw_now = _png(shots_dir / "375x812.png", (26, 18, 16))
_png(shots_dir / "375x812.prev.png", (240, 240, 240))


class _Img:
    purpose, provider, alt = "hero", "pexels", "Roasted beans"
    src, width, height, fallback = "assets/images/hero/beans.jpg", 1600, 900, False


api.ui.design_brief = {"fonts": {"display": "Fraunces"}, "palette": {"bg": "#1a1210"}}
api.ui.image_result = {"hero": _Img()}
api.ui.visual_round = {"cached": True, "scores": {"hierarchy": 4},
                       "fixes": [{"selector": ".hero h1", "property": "font-size", "value": "4rem", "why": "small"}],
                       "viewports": [{"viewport": "375x812", "changed": True, "diff": 0.21, "regression": True,
                                      "bytes": raw_now, "sent_bytes": 90_000, "hash": "a" * 8,
                                      "shot": str(shots_dir / "375x812.png"),
                                      "previous": str(shots_dir / "375x812.prev.png")},
                                     {"viewport": "1366x768", "changed": False, "diff": 0.0, "regression": False,
                                      "bytes": 10, "sent_bytes": 0, "hash": "b" * 8,
                                      "shot": str(shots_dir / "missing.png"), "previous": ""}]}
api.ui.visual_history = [api.ui.visual_round]
api.ui.quality_report = quality.build(verify=verifier.Report(rows=[verifier.Row(375, "no horizontal scroll", True)]),
                                      images=api.ui.image_result)

v = api.visual_qa()
assert v["has_round"] and v["cached"] is True
assert v["brief"]["fonts"]["display"] == "Fraunces"
assert [x["viewport"] for x in v["viewports"]] == ["375x812", "1366x768"]
assert v["viewports"][0]["regression"] is True and v["viewports"][1]["changed"] is False
assert v["viewports"][0]["shot"].startswith("data:image/jpeg;base64,")
assert v["viewports"][0]["previous"].startswith("data:image/")
assert v["viewports"][1]["shot"] == "" and v["viewports"][1]["previous"] == ""   # no file, no invented image
assert len(v["viewports"][0]["shot"]) < raw_now, "the view gets a thumbnail, not the full screenshot"
assert v["fixes"][0]["selector"] == ".hero h1"
assert v["assets"][0]["provider"] == "pexels" and v["assets"][0]["alt"] == "Roasted beans"
assert v["history"] == [{"cached": True, "viewports": 2, "fixes": 1, "regressions": 1}]
assert v["scores"]["accessibility"]["measured"] is True     # alt text was checked
assert v["scores"]["technical"]["measured"] is False and "technical" in v["not_measured"]
assert json.dumps(v)                                        # everything the page gets is JSON-serialisable
light = api.visual_qa(False)
assert "shot" not in light["viewports"][0], "shots=False skips the image bytes"

print("web bridge tests passed")
