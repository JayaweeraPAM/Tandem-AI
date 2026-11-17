"""The blog run: UI/UX Pro Max chose Outfit + Work Sans, #FAFAFA, accent #EC4899, but the Planner sent no
design_brief, so the Coder got the old coffee defaults (brown), no light theme, and no content. Now:
the brief comes from the design system, both themes exist, and the Planner's content reaches the Coder.
Run: python tests/test_design_content.py"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import agent_core  # noqa: E402
import design_brief as db  # noqa: E402
import images  # noqa: E402
import write_guard  # noqa: E402

# the two formats UI/UX Pro Max prints
MD = """### Colors
| Role | Hex | CSS Variable |
|------|-----|--------------|
| Primary | `#18181B` | `--color-primary` |
| On Primary | `#FFFFFF` | `--color-on-primary` |
| Accent/CTA | `#EC4899` | `--color-accent` |
| On Accent/CTA | `#000000` | `--color-on-accent` |
| Background | `#FAFAFA` | `--color-background` |
| Foreground | `#09090B` | `--color-foreground` |
| Card | `#FFFFFF` | `--color-card` |
| Muted Foreground | `#475569` | `--color-muted-foreground` |
| Border | `#E4E4E7` | `--color-border` |

### Typography
- **Heading:** Outfit
- **Body:** Work Sans
"""
BOX = """|     Accent/CTA:        #EC4899    (--color-accent)       |
|     On Accent/CTA:     #000000    (--color-on-accent)    |
|     Background:        #FAFAFA    (--color-background)   |
|     Foreground:        #09090B    (--color-foreground)   |
|     Card:              #FFFFFF    (--color-card)         |
|     Muted Foreground:  #475569    (--color-muted-foreground) |
|     Border:            #E4E4E7    (--color-border)       |
|  Heading: Outfit                                         |
|  Body: Work Sans                                         |
"""
for txt in (MD, BOX):
    ds = db.from_design_system(txt)
    assert ds["palette"] == {"bg": "#FAFAFA", "surface": "#FFFFFF", "text": "#09090B", "muted": "#475569",
                             "accent": "#EC4899", "on_accent": "#000000", "border": "#E4E4E7"}, ds
    assert ds["fonts"] == {"display": "Outfit", "body": "Work Sans"}, ds

# no Planner brief -> the design system, not the old coffee palette
b, _, notes = db.validate(None, None, MD)
assert b["palette"]["accent"] == "#EC4899" and b["fonts"]["display"] == "Outfit" and "UI/UX Pro Max" in notes[0]
assert "#d98c3f" not in json.dumps(b) and "#1a1210" not in json.dumps(b)
# the Planner's own brief still wins where it speaks
b2, _, _ = db.validate({"palette": {"accent": "#0F766E"}}, None, MD)
assert b2["palette"]["accent"] == "#0F766E" and b2["palette"]["bg"] == "#FAFAFA"

# both themes, both readable
assert b["mode"] == "light" and b["alt_mode"] == "dark"
for pal in (b["palette"], b["palette_alt"]):
    for fg, bg in db.PAIRS:
        assert images.contrast(images.hex_rgb(pal[fg]), images.hex_rgb(pal[bg])) >= 4.5, (fg, bg, pal)
model_css = (".card { background: var(--surface); color: var(--text); }\n"
             '[data-theme="dark"] { --bg: #000; --text: #fff; }\nbody.dark { --surface: #111; }\n'
             ".light-mode { --bg: #fff; }\n")
out = db.apply_tokens(model_css, b)
assert ':root[data-theme="dark"]' in out and ':root[data-theme="light"]' in out and "prefers-color-scheme: dark" in out
assert "body.dark" not in out and ".light-mode" not in out and '[data-theme="dark"] { --bg: #000' not in out
assert not write_guard.truncation_problem("style.css", out) and db.apply_tokens(out, b) == out   # stable on rewrite

# the Coder: tokens + theme contract for CSS, theme contract + full data for JS, copy for HTML
posts = [{"title": f"Post {i}", "category": "Tech", "date": "2026-10-0" + str(i), "read_time": "6 min",
          "snippet": "A specific line.", "body_html": "<p>One.</p><p>Two.</p><p>Three.</p>"} for i in range(1, 7)]
content = {"site_name": "Margin Notes", "tagline": "Essays on tools and craft", "nav": ["All", "Tech"],
           "blocks": [{"id": "about", "heading": "About", "text": "Real copy."}], "items": posts}
css_block = db.coder_block(b, {}, "style.css", content)
assert "do not write a :root" in css_block.lower() and "[data-theme]" in css_block and "Post 1" not in css_block
assert "contact/hours" not in css_block and "photo-overlay" not in css_block                # no coffee leftovers
js_block = db.coder_block(b, {}, "app.js", content)
assert "dataset.theme" in js_block and all(p["title"] in js_block for p in posts) and "ALL of them" in js_block
html_block = db.coder_block(b, {}, "index.html", content)
assert "Margin Notes" in html_block and "Essays on tools and craft" in html_block and "fonts.googleapis.com" in html_block

# the Planner's "content" survives plan parsing
ctx = {"use_rb": False}
reply = json.dumps({"complexity": "medium", "reasoning": "Three files then a check.",
                    "steps": [{"id": "s1", "title": "Write index.html", "instruction": "x", "files": ["index.html"]}],
                    "content": content})
plan = agent_core.parse_plan_reply(reply, ctx)
assert plan.content_raw["site_name"] == "Margin Notes" and len(plan.content_raw["items"]) == 6
print("design content tests passed")

# a plan WITHOUT content triggers one focused content call; its items reach the Coder; a failed call is harmless
import os as _os, tempfile as _tf  # noqa: E401,E402
_os.environ["APPDATA"] = _tf.mkdtemp()


class UI:
    def __init__(self):
        self.current_workspace_path, self._stop_requested, self.logs = _tf.mkdtemp(), False, []
        self.planner_calls, self.session_history, self.current_turns = 0, [], []

    def log_terminal(self, m, tag="info"):
        self.logs.append(m)

    def log_ai_status(self, *a):
        pass

    def _increment_tokens(self, n):
        pass


PLAN = json.dumps({"complexity": "medium", "reasoning": "Three files, then a check.",
                   "steps": [{"id": "s1", "title": "Write app.js", "instruction": "x", "files": ["app.js"]}]})
calls = []


def fake_role(role, prompt, **kw):
    calls.append(prompt)
    if "content writer" in prompt:
        return {"response": json.dumps({"content": content}), "eval_count": 10}
    return {"response": PLAN, "eval_count": 10}


agent_core.call_role = fake_role
agent_core.design_intel.is_available = lambda: False
ui = UI()
plan, _ = agent_core.generate_plan(ui, "Build a modern blog web app with posts, search and category tabs",
                                   "Web Design", "")
assert any("content writer" in c for c in calls) and ui.site_content["site_name"] == "Margin Notes", ui.logs
assert any("Content from the Planner: Margin Notes, 6 items" in m for m in ui.logs), ui.logs

calls.clear()
agent_core.call_role = lambda role, prompt, **kw: ({"error": "503"} if "content writer" in prompt
                                                   else {"response": PLAN, "eval_count": 1})
ui = UI()
plan, _ = agent_core.generate_plan(ui, "Build a modern blog web app", "Web Design", "")
assert ui.site_content is None and len(plan.steps) == 1                                  # the run goes on
print("content call tests passed")
