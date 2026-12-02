"""The Visual QA view: sixth tab, renders empty before a run, then shows the design spec, screenshots with a
before/after toggle, issues, the four scores and the assets -- and the five existing views still work.
Needs a display. Run: python tests/test_visual_qa_ui.py"""
import io
import os
import sys
import tempfile
from pathlib import Path

tmp = tempfile.mkdtemp()
os.environ["APPDATA"] = tmp
os.environ["USERPROFILE"] = tmp
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PIL import Image  # noqa: E402

import agent  # noqa: E402
import quality  # noqa: E402
import verifier  # noqa: E402
from titlebar import VIEWS  # noqa: E402


def walk(w):
    yield w
    for c in w.winfo_children():
        yield from walk(c)


def texts(root):
    out = []
    for w in walk(root):
        try:
            t = w.cget("text")
            if t:
                out.append(str(t))
        except Exception:
            pass
        if w.__class__.__name__ == "CTkTextbox":
            try:
                out.append(w.get("1.0", "end"))
            except Exception:
                pass
    return "\n".join(out)


names = [n for n, _ in VIEWS]
assert names == ["AI Agent Mode", "Diff View", "Visual QA", "Model Monitor", "Editor", "Terminal"], names

a = agent.AgentGUI()
a.update()
view = a.visual_qa

# -- nothing has run: it says so, and invents no scores -------------------------------------------
view.refresh()
a.update()
body = texts(view)
assert "Nothing yet" in body and "/100" not in body, body[:400]

# -- the five pre-existing views still switch -----------------------------------------------------
for name in names:
    a.show_view(name)
    a.update()
    assert a.current_view == name, name

# -- a round, as the engine records it ------------------------------------------------------------
ws = Path(tempfile.mkdtemp())
shots = ws / ".tandem" / "shots"
shots.mkdir(parents=True)


def write(path, colour):
    im = Image.new("RGB", (600, 900), colour)
    b = io.BytesIO()
    im.save(b, "PNG")
    path.write_bytes(b.getvalue())


write(shots / "375x812.png", (26, 18, 16))
write(shots / "375x812.prev.png", (240, 240, 240))
write(shots / "1366x768.png", (26, 18, 16))

a.design_brief = {"fonts": {"display": "Fraunces", "body": "Inter"},
                  "palette": {"bg": "#1a1210", "accent": "#d88a54"}}
a.visual_round = {"cached": False, "scores": {"hierarchy": 4},
                  "fixes": [{"selector": ".hero h1", "property": "font-size", "value": "4rem",
                             "why": "headline too small"}],
                  "viewports": [
                      {"viewport": "375x812", "changed": True, "bytes": 900_000, "sent_bytes": 90_000,
                       "diff": 0.31, "regression": True, "hash": "a" * 8,
                       "shot": str(shots / "375x812.png"), "previous": str(shots / "375x812.prev.png")},
                      {"viewport": "1366x768", "changed": False, "bytes": 800_000, "sent_bytes": 0,
                       "diff": 0.0, "regression": False, "hash": "b" * 8,
                       "shot": str(shots / "1366x768.png"), "previous": ""}]}
a.visual_history = [a.visual_round]


class Img:
    purpose, provider, alt, src = "hero", "pexels", "Roasted beans on a copper tray", "assets/images/hero/beans.jpg"
    width = height = 1600
    fallback = False


a.image_result = {"hero": Img()}
rep = verifier.Report(rows=[verifier.Row(375, "no horizontal scroll", True),
                            verifier.Row(375, "text contrast >= 4.5:1 (computed)", False, "h1 2.1:1")])
a.quality_report = quality.build(verify=rep, images=a.image_result,
                                 critique={"scores": {"hierarchy": 4}, "fixes": a.visual_round["fixes"]},
                                 visual=a.visual_round)

view.refresh()
a.update()
body = texts(view)
assert "Fraunces" in body and "#d88a54" in body, "the design specification is shown"
assert "375x812" in body and "1366x768" in body
assert "unchanged" in body and "31.0% differs" in body and "(regression)" in body
assert "sent 87 KB of 878 KB" in body, "the saving is shown per viewport"
assert ".hero h1" in body and "headline too small" in body
assert "accessibility" in body and "h1 2.1:1" in body
assert "Roasted beans on a copper tray" in body and "pexels" in body
assert "critique fresh" in body

# a score that nothing measured says so rather than showing a number
a.quality_report = quality.build(verify=None, vision_skipped="skipped: no Vision model configured")
view.refresh()
a.update()
body = texts(view)
assert "not measured" in body and "no Vision model configured" in body

# -- the before/after toggle swaps the image and comes back ---------------------------------------
a.quality_report = {}
view.refresh()
a.update()
btn = [w for w in walk(view) if w.__class__.__name__ == "CTkButton" and str(w.cget("text")) == "Show before"]
assert len(btn) == 1, "only the viewport with a previous shot offers the toggle"
btn[0].invoke()
a.update()
assert view._showing_previous.get("375x812") is True
assert any(str(w.cget("text")) == "Show after" for w in walk(view)
           if w.__class__.__name__ == "CTkButton")
[w for w in walk(view) if w.__class__.__name__ == "CTkButton"
 and str(w.cget("text")) == "Show after"][0].invoke()
a.update()
assert view._showing_previous.get("375x812") is False

# -- opening the view refreshes it ----------------------------------------------------------------
a.visual_round = {"cached": True, "scores": {}, "fixes": [], "viewports": []}
a.show_view("Visual QA")
a.update()
assert "critique reused from cache" in texts(view)

a.destroy()
print("visual QA view tests passed")
