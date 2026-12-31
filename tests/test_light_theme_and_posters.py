"""The light theme stays readable, a picture belongs to its own item, and film posters are never stock photos.

Run: python -m pytest tests/test_light_theme_and_posters.py
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import design_brief as d  # noqa: E402
import images  # noqa: E402
from coding_engine import image_fix  # noqa: E402

GOLD = {"bg": "#080808", "surface": "#111111", "text": "#F5F3EF", "muted": "#999999", "accent": "#C5A46D",
        "on_accent": "#080808", "border": "#333333"}
CATALOG = """export const CATALOG = [
  { id: 1, title: 'Dune: Part Two', releaseDate: '2024-02-27', cast: [{ name: 'Zendaya' }], director: 'Denis Villeneuve',
    poster: '/images/a.jpg',
  },
  { id: 2, title: 'The Batman', releaseDate: '2022-03-01', director: 'Matt Reeves',
    poster: '/images/b.jpg',
  },
];
export const PLACES = [
  { name: 'Kyoto', tags: ['temple'], image: '/images/k.jpg' },
  { name: 'Banff', tags: ['lake'], image: '/images/l.jpg' },
];
"""


def _ratio(a, b):
    return images.contrast(images.hex_rgb(a), images.hex_rgb(b))


def test_accent_is_readable_in_the_other_theme():
    b, _, _ = d.validate({"palette": dict(GOLD)}, None)
    assert b["palette"]["accent"] == "#C5A46D"                       # the chosen colour stays in its own theme
    alt = b["palette_alt"]
    assert min(_ratio(alt["accent"], alt["bg"]), _ratio(alt["accent"], alt["surface"])) >= 4.5, alt
    assert _ratio(alt["on_accent"], alt["accent"]) >= 4.5


def test_text_over_photos_keeps_the_photo_colours():
    b, _, _ = d.validate({"palette": dict(GOLD)}, None)
    css = d.apply_tokens("body { margin: 0 }", b)
    block = css.split(".on-photo {", 1)[1].split("}", 1)[0]
    assert "--text: #F5F3EF" in block and "--bg: #080808" in block
    assert d.apply_tokens(css, b) == css                             # written once, however often it runs


def test_app_css_defines_the_container():
    css = (ROOT / "webkit" / "app-ui.css").read_text(encoding="utf-8")
    assert ".container {" in css and "html, .on-photo {" in css


def test_a_picture_is_named_after_its_own_item(tmp_path):
    (tmp_path / "catalog.js").write_text(CATALOG, encoding="utf-8")
    got = {r["url"]: (r["query"], r["film"]) for r in image_fix.find_refs(tmp_path)}
    assert got == {"/images/a.jpg": ("Dune: Part Two", True), "/images/b.jpg": ("The Batman", True),
                   "/images/k.jpg": ("Kyoto", False), "/images/l.jpg": ("Banff", False)}, got


def test_film_posters_are_reported_not_replaced(tmp_path, monkeypatch):
    f = tmp_path / "catalog.js"
    f.write_text(CATALOG, encoding="utf-8")
    asked = []
    monkeypatch.setattr(images, "process", lambda ws, needs, *a, **k: asked.extend(needs) or {"images": {}})
    r = image_fix.repair(tmp_path, "a film site", {}, providers=[])
    assert [n["query"] for n in asked] == ["Kyoto", "Banff"], asked
    assert sum("no poster of" in x for x in r["findings"]) == 2 and f.read_text(encoding="utf-8") == CATALOG
