"""Software builds: drawn product previews instead of stock photos, and a calm, readable palette."""
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import agent_core  # noqa: E402
import design_brief  # noqa: E402
import images  # noqa: E402
from coding_engine import product_look as pl  # noqa: E402

GOAL = "A task manager with sign-in, projects and due dates: React, Express and MongoDB, ready for Render"
DS = "\n".join(f"| x | `{h}` | `--color-{n}` |" for n, h in (
    ("primary", "#2563EB"), ("on-primary", "#FFFFFF"), ("accent", "#EC4899"), ("on-accent", "#000000"), ("background", "#FFFFFF"),
    ("foreground", "#0F172A"), ("card", "#FFFFFF"), ("muted-foreground", "#475569"), ("border", "#E4ECFC")))


def test_software_is_told_apart_from_sites_that_show_real_things():
    for g in (GOAL, "Invoicing SaaS landing page", "kanban board", "expense tracker"):
        assert pl.is_software(g), g
    for g in ("coffee shop website", "online store with an admin dashboard", "travel booking web app", "a blog about software",
              "task manager with photos of the team", "bakery order management"):
        assert not pl.is_software(g), g


def test_main_colour_not_the_highlight_and_readable_in_both_themes():
    b, _, _ = design_brief.validate(None, [], DS)
    assert b["palette"]["accent"] == "#EC4899"
    pl.refine(b, DS, GOAL)
    assert b["palette"]["accent"] == "#2563EB" and b["palette"]["on_accent"] == "#FFFFFF"
    assert b["palette"]["bg"].upper() != b["palette"]["surface"].upper()
    c = lambda p, x, y: images.contrast(images.hex_rgb(p[x]), images.hex_rgb(p[y]))  # noqa: E731
    for p in (b["palette"], b["palette_alt"]):
        assert min(c(p, *pair) for pair in design_brief.PAIRS) >= 4.5
    assert c(b["palette_alt"], "accent", "surface") >= 4.5


def test_the_users_colours_are_kept():
    b, _, _ = design_brief.validate(None, [], DS)
    pl.refine(b, DS, GOAL + " in pink")
    assert b["palette"]["accent"] == "#EC4899"


def test_no_stock_photo_for_a_named_person():
    content = {"items": [{"id": "t1", "name": "Priya", "quote": "Great"}, {"id": "latte", "name": "Latte"}]}
    needs = [{"id": "hero"}, {"id": "t1", "for": "t1", "item_id": "t1"}, {"id": "latte", "item_id": "latte"}]
    assert [n["id"] for n in pl.without_people(needs, content)] == ["hero", "latte"]


def test_the_pictures_from_the_tasklane_build_are_refused():
    def cand(title):
        return SimpleNamespace(description=title, extra={"title": title, "tags": []})
    bad = [("Task Manager on Google Chrome", "task manager desk planner"),
           ("Improvement in Plows. - DPLA - 16068deac60d (page 1)", "project board page"),
           ("President Swinging Baseball Bat While Meeting with Tommy Lasorda", "team meeting laptop"),
           ("Dora Hall in Once Upon A Tour 1972", "solo tour portrait")]
    for title, q in bad:
        assert not images.suitable([cand(title)], q), title
    assert images.suitable([cand("Flat white coffee")], "flat white coffee")


def test_planner_prompt_asks_for_previews_only_for_software():
    ui = SimpleNamespace(current_workspace_path=".", plan_compact="app")
    assert "PRODUCT PREVIEW" in agent_core.build_plan_prompt(ui, GOAL, "Full-stack app", "", "", {"visual": True})
    assert "PRODUCT PREVIEW" not in agent_core.build_plan_prompt(ui, "coffee shop site", "Web Design", "", "", {"visual": True})
