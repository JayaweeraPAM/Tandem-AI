"""Fast, consistent web builds on the local coder: the CLI env/tools, the condensed skill, the base kit, the slim spec,
the vision auto-pick, photo dedupe/collage checks, and the rendered-page checks (verifier_extra).

Run: python tests/test_fast_web_build.py      (also collected by pytest; the browser tests need Playwright)
"""
import io
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

tmp = tempfile.mkdtemp()
os.environ.setdefault("APPDATA", tmp)
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from coding_engine import cli as cc_cli  # noqa: E402


def test_env_keeps_the_prompt_prefix_stable():
    env = cc_cli.build_env("qwen3.6-35b", "tok", Path(tmp), parent={"PATH": "C:/bin"})
    assert env["CLAUDE_CODE_ATTRIBUTION_HEADER"] == "0"
    assert env["DISABLE_NON_ESSENTIAL_MODEL_CALLS"] == "1"
    assert env["CLAUDE_CODE_MAX_RETRIES"] == "2"


def test_visual_builds_have_no_subagents():
    import uuid
    argv = cc_cli.build_argv("claude", "m", str(uuid.uuid4()), tools=cc_cli.VISUAL_TOOLS)
    tools = argv[argv.index("--tools") + 1].split(",")
    assert "Task" not in tools and "NotebookEdit" not in tools and "Skill" in tools and "Write" in tools
    argv = cc_cli.build_argv("claude", "m", str(uuid.uuid4()))
    assert "Task" in argv[argv.index("--tools") + 1]


def test_installed_skill_is_condensed_and_points_at_the_real_script():
    import shutil
    d = Path(tempfile.mkdtemp())
    dst = cc_cli.install_skills(d)
    md = (dst / "SKILL.md").read_text(encoding="utf-8")
    full = (dst / "references" / "full-skill.md").read_text(encoding="utf-8")
    assert len(md) < 6000 < len(full)
    assert "Rule Categories by Priority" in md and "CLAUDE_PLUGIN_ROOT" not in md + full
    assert f'python "{dst.resolve().as_posix()}/scripts/search.py"' in md
    assert cc_cli.install_skills(d) == dst and (dst / "SKILL.md").read_text(encoding="utf-8") == md   # idempotent
    shutil.rmtree(d, ignore_errors=True)


def test_skill_rules_ask_for_one_search_not_the_checklist():
    from coding_engine.claude_code_backend import skill_rules
    r = skill_rules(Path("C:/x/skills/ui-ux-pro-max"))
    assert "search.py" in r and "pro-rules.md" not in r


def _brief():
    import design_brief
    return design_brief.validate({}, [])[0] if callable(getattr(design_brief, "validate", None)) else \
        design_brief.DEFAULT_BRIEF


def test_kit_install_and_wire():
    import webkit
    ws = Path(tempfile.mkdtemp())
    webkit.install(ws, _brief())
    assert not (ws / "tandem-base.css").exists()                    # never next to the project's files
    css = (ws / ".tandem" / "kit" / "tandem-base.css").read_text(encoding="utf-8")
    assert css.startswith("/* design tokens") and "--accent" in css and ".hero::after" in css
    (ws / "index.html").write_text('<html><head><link rel="stylesheet" href="styles.css"></head><body></body></html>',
                                   encoding="utf-8")
    (ws / "styles.css").write_text(":root { --bg: #fff; --gold: #c90; }\n.x { color: var(--gold); }\n", encoding="utf-8")
    notes = webkit.wire(ws)
    html = (ws / "index.html").read_text(encoding="utf-8")
    assert html.index(".tandem/kit/tandem-base.css") < html.index("styles.css") and '.tandem/kit/tandem-base.js" defer' in html
    page_css = (ws / "styles.css").read_text(encoding="utf-8")
    assert "--gold" in page_css and "--bg" not in page_css and len(notes) == 3
    assert webkit.wire(ws) == []                                   # nothing left to do


def test_kit_spec_is_compact():
    from coding_engine import spec
    import webkit
    b = _brief()
    img = {"images": {"hero": SimpleNamespace(id="hero", purpose="hero", src="images/hero-960.jpg",
                                               srcset="images/hero-480.jpg 480w, images/hero-1600.jpg 1600w",
                                               width=1600, height=900, alt="Cafe interior", fallback=False, overlay="")},
           "credits": ["Photo by A"]}
    ui = SimpleNamespace(image_needs=[{"id": "hero", "for": "top"}], site_content={"site_name": "Brew & Bloom"})
    plan = SimpleNamespace(steps=[SimpleNamespace(title="Hero", instruction="x" * 5000, files=["index.html"])])
    md = spec._kit_markdown(ui, "Web Design", "", plan, {"wireframe": "+--+", "acceptance": "- works"}, b, img)
    assert len(md) < 15000 and "x" * 100 not in md and webkit.contract()[:60] in md
    assert "images/hero-1600.jpg" in md                             # the hero gets the largest local size


def test_vision_auto_pick_prefers_free_image_models():
    import vision
    models = [{"id": "a/text:free", "free": True, "images": False},
              {"id": "x/other-vl:free", "free": True, "images": True},
              {"id": "google/gemma-4-31b-it:free", "free": True, "images": True},
              {"id": "paid/vision", "free": False, "images": True},
              {"id": "google/lyria-3-clip-preview", "free": True, "images": True, "text_out": False},
              {"id": "music/gen:free", "free": True, "images": True, "text_out": False}]
    assert vision.auto_models(models) == ["google/gemma-4-31b-it:free", "x/other-vl:free"]
    assert vision.auto_model([]) == ""


def _photo(seed: int):
    from PIL import Image, ImageDraw
    im = Image.new("RGB", (320, 240), (40 + seed * 30, 90, 140))
    d = ImageDraw.Draw(im)
    for i in range(6):
        d.ellipse((20 + i * 40 + seed * 7, 40 + (i * 37 + seed * 13) % 120, 90 + i * 40, 160), fill=(200, 120 + i * 20, 60))
    return im


def test_near_duplicates_and_collages():
    import images
    from PIL import Image
    a = _photo(1)
    assert images.near_duplicate(images.ahash(a.resize((300, 225))), [images.ahash(a)])
    assert not images.near_duplicate(images.ahash(_photo(4).rotate(90)), [images.ahash(a)])
    grid = Image.new("RGB", (320, 240), (255, 255, 255))
    for x, y, s in ((0, 0, 1), (162, 0, 3), (0, 122, 5), (162, 122, 2)):
        grid.paste(_photo(s).resize((158, 118)), (x, y))
    assert images.is_collage(grid) and not images.is_collage(a)


BAD_PAGE = """<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1"><style>
body{margin:0;font-family:sans-serif;background:#fff}
.hero{position:relative;height:500px}
.hero img{position:absolute;inset:0;width:100%;height:100%;object-fit:cover;z-index:-1}
.hero h1{color:#f4efe8;font-size:20px;margin:0;padding:200px 20px 0}
.row{display:flex;overflow-x:auto;gap:16px;padding:0}
.row > div{flex:0 0 260px;height:120px;background:#ddd;margin-left:-40px}
.story{display:grid;grid-template-columns:1fr 1fr;gap:40px;padding:40px}
.story figure{margin:0;height:900px;background:#ccc}
.story figure img{width:100%;height:100%;object-fit:cover}
</style></head><body><main>
<section class="hero"><img src="light.png" alt=""><h1>Readable?</h1></section>
<section><img src="missing.jpg" alt="gone" width="100" height="100"></section>
<section><div class="row"><div>1</div><div>2</div><div>3</div><div>4</div><div>5</div><div>6</div><div>7</div><div>8</div></div></section>
<section class="story"><div><p>Short text.</p><p>Two lines.</p></div><figure><img src="light.png" alt="" width="10" height="10"></figure></section>
</main></body></html>"""


def _have_playwright() -> bool:
    try:
        import playwright.sync_api  # noqa: F401
        return True
    except ImportError:
        return False


def test_rendered_checks_find_the_four_faults():
    if not _have_playwright():
        print("skip: playwright missing")
        return
    import verifier
    from PIL import Image
    ws = Path(tempfile.mkdtemp())
    Image.new("RGB", (800, 500), (250, 246, 240)).save(ws / "light.png")
    (ws / "index.html").write_text(BAD_PAGE, encoding="utf-8")
    rep = verifier.verify(ws, "", viewports=[(1440, 900)], extra=True)
    assert not rep.error, rep.error
    bad = {r.check: r.detail for r in rep.rows if not r.ok}
    assert "missing.jpg" in bad.get("every image loads", ""), bad
    assert "h1" in bad.get("text over images is readable", ""), bad
    assert "div.row" in bad.get("no clipped or accidental sideways scrolling", ""), bad
    assert "section.story" in bad.get("no large empty gaps inside sections", ""), bad


KIT_PAGE = """<!doctype html><html lang="en" class="no-js"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Kit</title>
<link rel="stylesheet" href=".tandem/kit/tandem-base.css"><script src=".tandem/kit/tandem-base.js" defer></script></head><body>
<a class="skip-link" href="#main">Skip to content</a>
<header class="site-header"><div class="container nav-wrap"><a class="logo" href="#top">Brew &amp; Bloom</a>
<button class="nav-toggle" aria-expanded="false" aria-controls="site-nav" aria-label="Open menu"><span></span><span></span><span></span></button>
<nav id="site-nav" class="site-nav" aria-label="Main"><ul><li><a href="#menu">Menu</a></li><li><a href="#story">Story</a></li>
<li><a class="btn btn--sm" href="#visit">Order ahead</a></li></ul></nav></div></header>
<main id="main">
<section class="hero" id="top"><img class="hero-media" src="photo.png" alt="Cafe" width="1600" height="900">
<div class="container hero-content"><h1>Brew &amp; Bloom</h1><p class="hero-lead">Coffee and flowers in Norwich.</p>
<div class="hero-actions"><a class="btn" href="#menu">See the menu</a><a class="btn btn--ghost" href="#visit">Find us</a></div></div></section>
<section class="section" id="menu"><div class="container"><div class="section-head"><p class="eyebrow">Menu</p><h2>Drinks</h2></div>
<div class="chips" data-filter-target="#grid" role="group" aria-label="Filter"><button class="chip" data-filter="all">All</button>
<button class="chip" data-filter="hot">Hot</button></div><div class="card-grid" id="grid">
CARDS</div></div></section>
<section class="section section--alt" id="story"><div class="container split"><div><p class="eyebrow">Story</p><h2>Our story</h2>
<p>Two friends, one corner shop and a lot of coffee. We roast locally and grow what we can.</p>
<p>Every bouquet is put together in the morning from flowers grown within twenty miles.</p>
<ul class="stats"><li class="stat"><strong class="stat-value">6</strong><span class="stat-label">Years open</span></li>
<li class="stat"><strong class="stat-value">12</strong><span class="stat-label">Local roasts</span></li></ul></div>
<figure class="split-media"><img src="photo.png" alt="Barista" width="480" height="360" loading="lazy"></figure></div></section>
<section class="section" id="flowers"><div class="container"><div class="section-head"><h2>Flowers</h2></div><div class="strip">CARDS</div></div></section>
<section class="section section--alt" id="visit"><div class="container info-grid"><div class="panel"><h2>Visit</h2>
<table class="hours"><caption>Opening hours</caption><tbody><tr><th scope="row">Mon-Fri</th><td>7:00-18:00</td></tr></tbody></table></div>
<form class="panel form-grid" data-validate novalidate><div class="field"><label for="n">Name</label><input id="n" required data-label="Name"><p class="field-error"></p></div>
<div class="field"><label for="e">Email</label><input id="e" type="email" required data-label="Email"><p class="field-error"></p></div>
<div class="field field--full"><label for="m">Message</label><textarea id="m" required data-label="Message"></textarea><p class="field-error"></p></div>
<div class="form-actions"><button class="btn" type="submit">Send</button></div><p class="form-success" hidden>Thanks!</p></form></div></section>
</main><footer class="site-footer"><div class="container"><div class="footer-grid"><div><a class="logo" href="#top">Brew &amp; Bloom</a></div>
<div><h3>Visit</h3><ul><li>Elm Hill</li></ul></div><div><h3>Follow</h3><ul><li><a href="#">Instagram</a></li></ul></div></div>
<p class="footer-bottom">&copy; <span data-year></span> Brew &amp; Bloom</p></div></footer></body></html>"""

CARD = ('<article class="card reveal" data-category="hot"><div class="card-media"><img src="photo.png" alt="Drink" '
        'width="480" height="360" loading="lazy"><span class="tag">New</span></div><div class="card-body"><div class="card-top">'
        '<h3>Flat white</h3><span class="price">£3.20</span></div><p>Velvety and strong.</p></div></article>')


def kit_demo(ws: Path) -> Path:
    """A page built only from the kit's classes, on a dark photo (the hard case for the hero)."""
    import webkit
    from PIL import Image
    webkit.install(ws, _brief())
    Image.new("RGB", (1600, 900), (60, 40, 30)).save(ws / "photo.png")
    (ws / "index.html").write_text(KIT_PAGE.replace("CARDS", CARD * 4), encoding="utf-8")
    return ws


def test_kit_page_passes_the_browser_check():
    if not _have_playwright():
        print("skip: playwright missing")
        return
    import verifier
    ws = kit_demo(Path(tempfile.mkdtemp()))
    rep = verifier.verify(ws, "", viewports=[(375, 812), (1440, 900)], extra=True)
    assert not rep.error, rep.error
    assert not rep.failures(), rep.table()


def test_plan_with_code_escapes_parses_first_time():
    """The Planner wrote a JS regex (\s, \d) into an instruction: strict JSON rejected the whole 41k-char plan and
    the Planner was asked for all of it again (another 10 minutes). The repair keeps the backslash instead."""
    import plan
    raw = '{"steps": [{"id": "s1", "title": "t", "instruction": "x.replace(/\s+/g, \'\') and /^\d{3}$/ ok \\"q\\" a\\b"}]}'
    d = plan.extract_json(raw)
    assert d["steps"][0]["instruction"] == "x.replace(/\s+/g, '') and /^\d{3}$/ ok \"q\" a\b"


def test_compact_plan_rules_only_for_claude_code_web_builds():
    import agent_core
    ui = SimpleNamespace(current_workspace_path=tmp, plan_compact=True)
    assert "COMPACT PLAN" in agent_core.build_plan_prompt(ui, "cafe page", "Web Design", "", "", {"visual": True})
    ui.plan_compact = False
    assert "COMPACT PLAN" not in agent_core.build_plan_prompt(ui, "cafe page", "Web Design", "", "", {"visual": True})


def test_kit_is_folded_into_the_pages_own_files():
    import webkit
    ws = kit_demo(Path(tempfile.mkdtemp()))
    html = (ws / "index.html").read_text(encoding="utf-8")
    html = html.replace('<script src=".tandem/kit/tandem-base.js" defer></script>',
                        '<script src=".tandem/kit/tandem-base.js" defer></script><link rel="stylesheet" href="styles.css">'
                        '<script src="script.js" defer></script>')
    (ws / "index.html").write_text(html, encoding="utf-8")
    (ws / "styles.css").write_text('@charset "utf-8";'"\n"
                                   ".logo { letter-spacing: .02em; }\n", encoding="utf-8")
    (ws / "script.js").write_text("window.pageScriptRan = true;\n", encoding="utf-8")
    notes = webkit.merge(ws)
    assert len(notes) == 2 and not (ws / ".tandem" / "kit").exists()
    html = (ws / "index.html").read_text(encoding="utf-8")
    assert "tandem-base" not in html and html.count("styles.css") == 1 and html.count("script.js") == 1
    css = (ws / "styles.css").read_text(encoding="utf-8")
    assert css.startswith("@charset") and css.index(".hero::after") < css.index(".logo { letter-spacing")
    js = (ws / "script.js").read_text(encoding="utf-8")
    assert js.index("nav-toggle") < js.index("pageScriptRan")
    assert webkit.merge(ws) == []
    if _have_playwright():
        import verifier
        rep = verifier.verify(ws, "", viewports=[(375, 812), (1440, 900)], extra=True)
        assert not rep.error and not rep.failures(), rep.table()


def test_kit_merge_creates_styles_and_script_when_the_page_has_none():
    import webkit
    ws = kit_demo(Path(tempfile.mkdtemp()))
    webkit.merge(ws)
    html = (ws / "index.html").read_text(encoding="utf-8")
    assert 'href="styles.css"' in html and 'src="script.js" defer' in html
    assert (ws / "styles.css").is_file() and (ws / "script.js").is_file()


def test_kit_uses_the_file_names_the_user_asked_for():
    import webkit
    from coding_engine import spec
    n = webkit.asset_names
    assert n("Create index.html, style.css and script.js") == ("style.css", "script.js")
    assert n("a cafe page", "", ["index.html", "style.css", "main.js"]) == ("style.css", "main.js")   # the Planner's
    assert n("Use styles.css", "", ["style.css"]) == ("styles.css", "script.js")                      # the user wins
    assert n("Use Three.js, animate.css and https://cdn.x.com/site.css") == ("styles.css", "script.js")
    assert n("put it in css/style.css and js/app.js") == ("css/style.css", "js/app.js")
    ui = SimpleNamespace(image_needs=[], site_content=None)
    md = spec._kit_markdown(ui, "Web Design", "", SimpleNamespace(steps=[]), {}, _brief(), {}, "style.css", "script.js")
    assert "styles.css" not in md and 'href="style.css"' in md and "- `style.css`" in md
    ws = kit_demo(Path(tempfile.mkdtemp()))
    webkit.merge(ws, css_name="css/style.css", js_name="app.js")
    html = (ws / "index.html").read_text(encoding="utf-8")
    assert 'href="css/style.css"' in html and 'src="app.js" defer' in html
    assert (ws / "css" / "style.css").is_file() and (ws / "app.js").is_file() and not (ws / "styles.css").exists()


def test_vision_reads_reasoning_and_gives_up_after_misses():
    import vision
    calls = []
    real_ask, real_cfg = vision.ask, vision.configured
    try:
        vision.configured = lambda: True

        def thinker(prompt, imgs, max_tokens=0, *a, **k):          # the answer only in the reasoning
            calls.append(max_tokens)
            vision.ask.last_thinking = 'Photo 2 shows the drink best. {"best": 2, "alt": "A flat white"}'
            return "", ""
        thinker.last_thinking = ""
        vision.ask = thinker
        vision.choose.misses = 0
        assert vision.choose([b"a", b"b", b"c"], {"query": "flat white"}, {}) == 2
        assert vision.choose.last_alt == "A flat white" and calls[-1] >= 1000

        def silent(prompt, imgs, max_tokens=0, *a, **k):            # thinks, never decides
            calls.append(max_tokens)
            vision.ask.last_thinking = "Let me look at each photo carefully..."
            return "", ""
        silent.last_thinking = ""
        vision.ask = silent
        n = len(calls)
        for _ in range(6):
            assert vision.choose([b"a", b"b"], {"query": "x"}, {}) is None
        assert len(calls) - n == vision.MAX_MISSES                  # stopped asking after 3 misses
    finally:
        vision.ask, vision.configured = real_ask, real_cfg
        vision.choose.misses = 0


def test_wire_points_a_bare_kit_link_at_tandems_folder():
    import webkit
    ws = Path(tempfile.mkdtemp())
    webkit.install(ws, _brief())
    (ws / "index.html").write_text('<html><head><link rel="stylesheet" href="tandem-base.css">'
                                   '<script src="./tandem-base.js" defer></script></head><body></body></html>',
                                   encoding="utf-8")
    webkit.wire(ws)
    html = (ws / "index.html").read_text(encoding="utf-8")
    assert 'href=".tandem/kit/tandem-base.css"' in html and 'src=".tandem/kit/tandem-base.js"' in html
    assert html.count("tandem-base.css") == 1 and html.count("tandem-base.js") == 1


def test_step_without_instruction_parses_without_a_retry():
    """A compact plan left "instruction" out of one step; rejecting it cost a full re-plan whose retry came back
    with a different design (pink instead of the user's espresso brown)."""
    import json as _json
    import agent_core
    reply = _json.dumps({"complexity": "medium", "reasoning": "r", "steps": [
        {"id": "s1", "title": "Build the page", "instruction": "Write index.html.", "files": ["index.html"]},
        {"id": "s2", "title": "Brand styles", "files": ["styles.css"], "acceptance_check": "hero text readable"}]})
    plan = agent_core.parse_plan_reply(reply, {})
    assert plan.steps[1].instruction.startswith("Brand styles") and "hero text readable" in plan.steps[1].instruction


def test_compact_rules_keep_instruction_and_require_the_palette():
    import agent_core
    r = agent_core.COMPACT_RULES
    assert '"instruction"' in r and "design_brief" in r and "palette" in r and "required" in r


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("fast web build tests passed")


def test_kit_tokens_count_as_defined_and_modern_css_is_valid(tmp_path):
    import lint, autofix
    (tmp_path / ".tandem" / "kit").mkdir(parents=True)
    (tmp_path / ".tandem" / "kit" / "tandem-base.css").write_text(":root { --font-body: sans-serif; --fs-16: 1rem; }")
    (tmp_path / "index.html").write_text('<!doctype html><html><head><link rel="stylesheet" href="styles.css"></head>'
                                         '<body><p>x</p></body></html>')
    (tmp_path / "styles.css").write_text("body { font-family: var(--font-body); font-size: var(--fs-16); "
                                         "text-wrap: balance; scroll-padding-inline: 8px; overscroll-behavior-x: contain; "
                                         "background: color-mix(in srgb, red 20%, white); }")
    msgs = [f.msg for f in lint.lint_project(tmp_path, final=True)]
    assert not [m for m in msgs if "not defined" in m or "unknown CSS property" in m or "Sass" in m], msgs
    assert autofix.invalid_reason("color", "mix(red, blue)")          # real Sass is still caught


def test_bundler_project_skips_static_lint(tmp_path):
    from coding_engine import validation
    (tmp_path / "index.html").write_text('<div id="root"></div><script type="module" src="/src/main.tsx"></script>')
    (tmp_path / "styles.css").write_text("body { color: var(--nope); }")
    (tmp_path / "package.json").write_text("{}")
    assert validation.static_findings(str(tmp_path)) == []


def test_react_goal_gets_no_base_kit():
    import agent_core
    goal = "Build a single-page React website. Stack: Vite + React + TypeScript + Tailwind CSS. Frontend only: no backend."
    assert agent_core.detect_stack(goal) == "framework"
    src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "coding_engine", "spec.py"),
               encoding="utf-8").read()
    assert 'detect_stack(goal, hints) != "framework"' in src


def test_local_context_window_reaches_claude_code():
    env = cc_cli.build_env("m", "t", Path(tempfile.gettempdir()), context_tokens=65536)
    assert env["CLAUDE_CODE_AUTO_COMPACT_WINDOW"] == "65536"
    assert int(env["CLAUDE_CODE_MAX_OUTPUT_TOKENS"]) <= 16384
    assert "CLAUDE_CODE_AUTO_COMPACT_WINDOW" not in cc_cli.build_env("m", "t", Path(tempfile.gettempdir()))


def test_cut_off_writes_are_counted_until_one_lands():
    from coding_engine.monitor_bridge import MonitorBridge
    b = MonitorBridge("t", SimpleNamespace())
    end = lambda done, lost: b.proxy_event({"kind": "request_end", "tool_calls": done, "discarded_tool_calls": lost})
    end([], ["Write"]); end([], ["Write"])
    assert b.lost_writes == 2
    end(["Write"], [])
    assert b.lost_writes == 0


def test_framework_build_gets_no_premade_folders_and_root_rule():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    spec_src = open(os.path.join(root, "coding_engine", "spec.py"), encoding="utf-8").read()
    assert 'detect_stack(goal, hints) == "framework" else' in spec_src
    from coding_engine import claude_code_backend as be
    assert "never in\n  a new subfolder" in be.SYSTEM_RULES and "npm create vite" in be.SYSTEM_RULES


def test_photos_are_fetched_in_parallel_without_sharing_a_photo(tmp_path):
    import time as _t
    import images
    from PIL import Image

    def jpg(seed):                                       # distinct, non-flat pictures (no near-duplicate hit)
        import random
        from PIL import ImageFilter
        rnd = random.Random(seed)                         # distinct blobs, blurred smooth (no collage edges)
        im = Image.new("RGB", (40, 30))
        im.putdata([tuple(rnd.randrange(256) for _ in range(3)) for _ in range(40 * 30)])
        im = im.resize((400, 300), Image.BICUBIC).filter(ImageFilter.GaussianBlur(12))
        b = io.BytesIO(); im.save(b, "JPEG"); return b.getvalue()
    pics = {str(i): jpg(i + 1) for i in range(8)}

    class Slow(images.ImageProvider):
        pid = "openverse"
        def search(self, query, orientation="landscape", count=6):
            _t.sleep(0.6)                                # a slow network search
            return [images.Candidate("openverse", str(i), 2000, 1500, "p", "f", description=query) for i in range(8)]
        def download(self, c, width):
            return pics[c.id]
        def license_info(self, c):
            return {"provider": "Openverse", "author": "a", "license": "CC0", "page": "", "credit_html": "x"}

    needs = [{"id": f"card-{i}", "query": f"thing {i}", "purpose": "card"} for i in range(4)]
    t = _t.time()
    res = images.process(tmp_path, needs, {"text": "#ffffff", "bg": "#000000"}, [Slow("")], limit=4)
    took = _t.time() - t
    srcs = [r.src for r in res["images"].values()]
    assert list(res["images"]) == [n["id"] for n in needs]           # page order kept
    assert not res["fallbacks"] and len(set(srcs)) == 4, srcs        # every card its own photo
    assert took < 4 * 0.6, f"needs ran one after another ({took:.1f}s)"


def test_app_ui_base_installs_with_tokens_and_is_imported_once(tmp_path):
    import re as _re
    import webkit, design_brief
    (tmp_path / "package.json").write_text("{}")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.jsx").write_text("import React from 'react';\nimport App from './App';\nimport './index.css';\n")
    css = open(webkit.install_app(tmp_path, dict(design_brief.DEFAULT_BRIEF)), encoding="utf-8").read()
    assert design_brief.DEFAULT_BRIEF["palette"]["accent"] in css and css.count(":root {") == 1
    body = css.split("/* end design tokens */", 1)[1]
    assert not _re.findall(r"#[0-9a-fA-F]{3,6}\b", body)              # every colour is a token
    assert webkit.wire_app(tmp_path) and webkit.wire_app(tmp_path) == []
    main = (tmp_path / "src" / "main.jsx").read_text()
    assert main.count("tandem-ui.css") == 1 and main.index("tandem-ui.css") < main.index("index.css")
    assert ".kanban-col" in webkit.app_contract() and "no extra pages" in webkit.app_contract()
