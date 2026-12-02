"""Screenshot critique: skipped (and said so) without a Vision model; with one, fixes become style.css findings.
Also: Vision messages use each provider's native image shape. Run: python tests/test_critique.py"""
import json
import os
import sys
import tempfile
from pathlib import Path

tmp = tempfile.mkdtemp()
os.environ["APPDATA"] = tmp
os.environ["USERPROFILE"] = tmp
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import agent_core  # noqa: E402
import settings  # noqa: E402
import vision  # noqa: E402


class UI:
    def __init__(self):
        self.logs = []
        self.current_workspace_path = ""
        self.design_brief = {"fonts": {"display": "Fraunces", "body": "Inter"}, "palette": {"bg": "#1a1210"}}

    def log_terminal(self, m, tag="info"):
        self.logs.append(m)


ws = Path(tempfile.mkdtemp())
(ws / "index.html").write_text("<!DOCTYPE html><html><body><h1>Kiln</h1></body></html>", encoding="utf-8")
ui = UI()
assert agent_core._critique(ui, ws) == [] and any("no Vision model configured" in m for m in ui.logs)

S = settings.get()
S.data.setdefault("images", {})["vision"] = {"provider": "ollama", "model": "llava"}
seen = {}


def fake_ask(prompt, imgs, max_tokens=1500, mime="image/jpeg", label=""):
    seen["n"], seen["mime"], seen["prompt"], seen["label"] = len(imgs), mime, prompt, label
    seen["bytes"] = sum(len(i) for i in imgs)
    return json.dumps({"scores": {"hierarchy": 3, "typography": 2},
                       "fixes": [{"selector": ".hero h1", "property": "font-size", "value": "clamp(2.5rem, 6vw, 4.5rem)",
                                  "why": "headline too small"}, {"selector": "", "property": "x"}]}), ""


vision.ask = fake_ask
ui = UI()
out = agent_core._critique(ui, ws)
#  Screenshots are downscaled and JPEG-encoded before they are sent (visual_cache.shrink).
assert seen["n"] == 2 and seen["mime"] == "image/jpeg" and seen["label"] == "design critique", seen
assert "375x812" in seen["prompt"], "the model is told which viewports it is looking at"
assert "Fraunces" in seen["prompt"] and "ANTI-PATTERNS" in seen["prompt"] and "brand fit" in seen["prompt"]
assert len(out) == 1 and out[0].file == "style.css" and ".hero h1 { font-size: clamp(2.5rem, 6vw, 4.5rem) }" in out[0].msg
assert any("typography 2" in m for m in ui.logs)
assert any("sending 2 screenshot(s)" in m for m in ui.logs), ui.logs

#  The same page a second time: the hashes match, so the stored critique is reused and the model is
#  not called again (the token saving this loop exists for).
calls_before = seen.get("calls", 0)


def counting_ask(prompt, imgs, max_tokens=1500, mime="image/jpeg", label=""):
    seen["calls"] = seen.get("calls", 0) + 1
    return fake_ask(prompt, imgs, max_tokens, mime, label)


vision.ask = counting_ask
ui2 = UI()
again = agent_core._critique(ui2, ws)
assert seen.get("calls", 0) == calls_before, "an unchanged page must not be sent to the vision model again"
assert any("unchanged" in m and "no vision call" in m for m in ui2.logs), ui2.logs
assert len(again) == 1 and again[0].file == "style.css", "the cached critique still produces the fix"
assert ui2.visual_round["cached"] is True and len(ui2.visual_round["viewports"]) == 2

#  A changed page is sent again.
(ws / "index.html").write_text("<!DOCTYPE html><html><body><h1>Kiln</h1><p>Now with copy.</p></body></html>",
                               encoding="utf-8")
ui3 = UI()
agent_core._critique(ui3, ws)
assert seen["calls"] == calls_before + 1, "a changed page must be re-critiqued"
assert ui3.visual_round["cached"] is False

m = vision._messages("ollama", "p", [b"\x01"])
assert m[0]["images"] == ["AQ=="]
m = vision._messages("openai", "p", [b"\x01"])
assert m[0]["content"][1]["image_url"]["url"].startswith("data:image/jpeg;base64,")
m = vision._messages("anthropic", "p", [b"\x01"])
assert m[0]["content"][0]["source"]["data"] == "AQ=="
print("critique tests passed")
