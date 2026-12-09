"""The Planner -> Coder handoff (handoff.py): file map, UI brief, per-item images, contract checks.
No network and no model.

Run: python tests/test_handoff.py      (also collected by pytest)
"""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import design_brief  # noqa: E402
import handoff  # noqa: E402
import images  # noqa: E402
from coding_engine import image_fix  # noqa: E402
from plan import Plan  # noqa: E402

PLAN = Plan.from_data({"complexity": "medium", "reasoning": "A cafe menu site.", "steps": [
    {"id": "s1", "title": "Page markup", "files": ["index.html"], "instruction": "Write the page."},
    {"id": "s2", "title": "Styles", "files": ["css/style.css"], "instruction": "Style it."},
    {"id": "s3", "title": "Menu script", "files": ["js/script.js"], "instruction": "Render the menu."}]})

FILE_MAP = [
    {"path": "index.html", "role": "the one page", "links_to": ["css/style.css", "js/script.js"],
     "provides": ["#menu-grid", "#theme-toggle", ".hero"]},
    {"path": "./js/script.js", "role": "renders the menu", "links_to": [], "provides": ["renderMenu"],
     "uses": ["#menu-grid from index.html"]},
    {"path": "css/style.css", "role": "all styles", "links_to": ["fonts.css"], "provides": [".card"]},
]

UI_BRIEF = {"user_need": "See today's menu and book a table quickly.", "audience": "locals on phones",
            "primary_action": "book a table",
            "sections": [{"id": "hero", "class": "hero", "purpose": "set the mood", "holds": "photo + CTA"},
                         {"id": "menu", "class": "menu", "purpose": "show dishes", "holds": "6 cards",
                          "content_ref": "items"},
                         {"id": "menu", "class": "dup", "purpose": "duplicate"}],
            "interactions": [{"trigger": "click .filter-btn", "result": "grid filters by category"}],
            "states": ["no items in a category: show a short message"]}

CONTENT = {"site_name": "Ember & Oak", "items": [
    {"id": "flat-white", "title": "Flat White", "category": "Coffee"},
    {"id": "cardamom-bun", "title": "Cardamom Bun", "category": "Bakery"},
    {"id": "shakshuka", "title": "Shakshuka", "category": "Brunch"}]}


def test_file_map_validation():
    rows, notes = handoff.validate_file_map(FILE_MAP, PLAN)
    paths = [r["path"] for r in rows]
    assert paths == ["index.html", "js/script.js", "css/style.css"], paths
    css = next(r for r in rows if r["path"] == "css/style.css")
    assert css["links_to"] == [] and any("fonts.css" in n for n in notes), notes


def test_file_map_fallback_and_missing_rows():
    rows, notes = handoff.validate_file_map(None, PLAN)
    assert [r["path"] for r in rows] == ["index.html", "css/style.css", "js/script.js"]
    assert rows[0]["role"] == "Page markup"
    rows, notes = handoff.validate_file_map(FILE_MAP[:1], PLAN)
    assert len(rows) == 3 and any("no row for" in n for n in notes), notes
    _, notes = handoff.validate_file_map([{"path": "style.js"}], None, static=True)
    assert any("style.css" in n for n in notes)


def test_ui_brief_validation():
    ub, notes = handoff.validate_ui_brief(UI_BRIEF)
    assert [s["id"] for s in ub["sections"]] == ["hero", "menu"]
    assert any("duplicate" in n for n in notes)
    assert handoff.validate_ui_brief("nope")[0] is None
    assert handoff.validate_ui_brief({"audience": "x"})[0] is None


def test_coder_block_per_file_type():
    rows, _ = handoff.validate_file_map(FILE_MAP, PLAN)
    ub, _ = handoff.validate_ui_brief(UI_BRIEF)
    html = handoff.coder_block("index.html", rows, ub)
    assert "PROJECT STRUCTURE" in html and "css/\n  style.css" in html
    assert "#menu-grid" in html and "book a table" in html and "click .filter-btn" in html
    js = handoff.coder_block("js/script.js", rows, ub)
    assert "THIS FILE - js/script.js" in js and "renderMenu" in js and "grid filters" in js
    assert "What the user needs" not in js
    css = handoff.coder_block("css/style.css", rows, ub)
    assert "#menu .menu" in css and "Interactions" not in css
    # a page in a subfolder is told the exact relative path
    sub = handoff.coder_block("pages/about.html", [{"path": "pages/about.html", "role": "", "links_to":
                                                   ["css/style.css"], "provides": [], "uses": []}], None)
    assert '"../css/style.css"' in sub, sub


def test_spec_markdown_and_scaffold():
    rows, _ = handoff.validate_file_map(FILE_MAP, PLAN)
    ub, _ = handoff.validate_ui_brief(UI_BRIEF)
    md = handoff.spec_markdown(rows, ub)
    assert "## File structure and links" in md and "## What the user needs (UI brief)" in md
    with tempfile.TemporaryDirectory() as ws:
        made = handoff.scaffold_dirs(ws, rows + [{"path": "../evil/x.js"}])
        assert sorted(made) == ["css", "js"], made
        assert not (Path(ws).parent / "evil").exists()
        assert not any(Path(ws).rglob("*.*"))          # folders only, never empty files


def test_contract_problems():
    rows, _ = handoff.validate_file_map(FILE_MAP, PLAN)
    with tempfile.TemporaryDirectory() as ws:
        w = Path(ws)
        (w / "js").mkdir()
        (w / "css").mkdir()
        (w / "index.html").write_text('<link rel="stylesheet" href="css/style.css"><section class="hero"></section>'
                                      '<div id="menu-grid"></div>', encoding="utf-8")
        (w / "js/script.js").write_text("function renderMenu(items){ grid.innerHTML = '<div id=\"theme-toggle\">' }",
                                        encoding="utf-8")
        (w / "css/style.css").write_text(".hero{}", encoding="utf-8")
        p = handoff.contract_problems(ws, "index.html", rows)
        assert len(p) == 1 and "js/script.js" in p[0], p      # theme-toggle is rendered by the script: fine
        assert handoff.contract_problems(ws, "js/script.js", rows) == []
        p = handoff.contract_problems(ws, "css/style.css", rows)
        assert p and ".card" in p[0], p


def test_image_needs_keep_their_item():
    needs = [{"id": "fw", "purpose": "card", "query": "flat white latte art", "for": "flat-white"},
             {"id": "hero", "purpose": "hero", "query": "cafe interior warm"}]
    _, out, _ = design_brief.validate(None, needs, "", CONTENT)
    assert out[0]["item_id"] == "flat-white" and out[0]["for"] == "flat-white"
    full = image_fix.fill_item_needs("Build a cafe website", CONTENT, out)
    by_item = {n.get("item_id"): n for n in full if n.get("item_id")}
    assert set(by_item) == {"flat-white", "cardamom-bun", "shakshuka"}
    assert by_item["flat-white"]["query"] == "flat white latte art"        # the Planner's query wins
    assert "Cardamom" in by_item["cardamom-bun"]["query"]
    assert sum(1 for n in full if n["purpose"] == "hero") == 1
    many = [{"id": f"n{i}", "query": f"q {i}"} for i in range(30)]
    assert len(design_brief.validate(None, many, "")[1]) == design_brief.MAX_NEEDS


def test_item_photos_reach_the_coder():
    needs = [{"id": "fw", "purpose": "card", "query": "flat white", "item_id": "flat-white",
              "item_title": "Flat White"}]
    result = {"images": {"fw": images.ImageResult("fw", "card", "images/fw-960.jpg", "", 960, 720, "A flat white")}}
    mb = images.markup_block(result, needs)
    assert 'fw for item "Flat White"' in mb, mb
    linked = image_fix.attach(CONTENT, needs, result)
    js = design_brief.content_block(linked, "script.js")
    assert '"image": "images/fw-960.jpg"' in js and "never another item's photo" in js


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("handoff tests passed")
