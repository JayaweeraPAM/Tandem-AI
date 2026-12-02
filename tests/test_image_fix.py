"""Real images for Claude Code builds (coding_engine/image_fix.py + the relevance filter in images.py).
No network: a fake provider serves generated JPEGs and a fake status function stands in for HTTP checks.

Run: python tests/test_image_fix.py      (also collected by pytest)
"""
import io
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import images  # noqa: E402
from coding_engine import image_fix  # noqa: E402

WANDERLY_GOAL = "Build a premium, modern travel booking website called **Wanderly** using HTML, CSS and JS."
CONTENT = {"site_name": "Wanderly", "items": [
    {"id": "dest-santorini-01", "type": "destination", "title": "Santorini, Greece", "location": "Oia, Santorini",
     "image": "https://images.unsplash.com/photo-1603778865205-e2b044eaf4a7?w=800&q=80"},
    {"id": "hotel-aman", "type": "hotel", "title": "Aman Tokyo", "location": "Otemachi, Tokyo, Japan",
     "image": "https://images.unsplash.com/photo-1544834131-030011090f3f?w=800&q=80"}],
    "blocks": [{"id": "hero", "heading": "Escape", "bg": "https://picsum.photos/1600/900"}]}


def _jpeg(color=(40, 90, 140), size=(1600, 1000)):
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", size, color).save(b, "JPEG")
    return b.getvalue()


class FakeProvider(images.ImageProvider):
    """Results per query; the first result is a flag (must be skipped), the second the real photo."""
    pid = "fake"

    def __init__(self):
        super().__init__("", lambda u, h: b"")
        self.queries = []

    @property
    def terms(self):
        return images.Policy("Fake", False, False, 0, "", "", "https://example.org", False, needs_key=False)

    def search(self, query, orientation="landscape", count=6):
        self.queries.append(query)
        if "nothing" in query.lower():
            return []
        return [images.Candidate("fake", "flag", 1600, 1000, "p", "f", "a", "", "", query, "", 0,
                                 {"title": query, "tags": ["flag", "banner"]}),
                images.Candidate("fake", "photo-" + query, 1600, 1000, "p", "f", "a", "", "", query, "", 1,
                                 {"title": query, "tags": ["landscape", "lake"]}),
                images.Candidate("fake", "unrelated", 1600, 1000, "p", "f", "a", "", "", "conference hall", "", 2,
                                 {"title": "Annual meeting", "tags": []})]

    def download(self, c, width):
        assert c.id.startswith("photo-"), f"picked {c.id}"
        return _jpeg()

    def license_info(self, c):
        return {"provider": "Fake", "author": "a", "license": "CC0", "page": "https://example.org",
                "credit_html": "Photo: Fake"}


def test_relevance_filter_skips_flags_and_unrelated():
    p = FakeProvider()
    cands = p.search("Banff Canada")
    kept = images.suitable(cands, "Banff Canada")
    assert [c.id for c in kept] == ["photo-Banff Canada"], [c.id for c in kept]
    # a search that asks for a flag may get one
    assert any(c.id == "flag" for c in images.suitable(cands, "Banff Canada flag banner"))
    assert images.pick(cands, {"query": "Banff Canada"}, {}).id == "photo-Banff Canada"


def test_goal_topic_and_derived_needs():
    assert image_fix.goal_topic(WANDERLY_GOAL) == "travel booking"
    needs = image_fix.derive_needs(WANDERLY_GOAL, CONTENT)
    ids = [n["id"] for n in needs]
    assert ids == ["hero", "dest-santorini-01", "hotel-aman"], ids
    sant = needs[1]
    assert "Santorini" in sant["query"] and "Greece" in sant["query"] and "http" not in sant["query"]
    assert sant["query"].lower().count("santorini") == 1                     # words are not repeated
    aman = needs[2]
    assert "hotel" in aman["query"] and aman["alt_queries"], aman
    assert all(n["purpose"] in images.PURPOSES for n in needs)
    assert image_fix.derive_needs("Build a landing page", None)[0]["id"] == "hero"


def test_attach_replaces_invented_urls_with_downloaded_files():
    needs = image_fix.derive_needs(WANDERLY_GOAL, CONTENT)
    with tempfile.TemporaryDirectory() as ws:
        res = images.process(ws, needs, {}, [FakeProvider()], limit=16)
        out = image_fix.attach(CONTENT, needs, res)
    s = repr(out)
    assert "unsplash" not in s and "picsum" not in s, s
    assert out["items"][0]["image"].startswith("images/dest-santorini-01-") and out["items"][0]["image_alt"]
    assert out["items"][1]["image"].startswith("images/hotel-aman-")
    assert CONTENT["items"][0]["image"].startswith("https://")              # the input is not modified


def test_process_tries_broader_queries_and_honours_limit():
    p = FakeProvider()
    with tempfile.TemporaryDirectory() as ws:
        res = images.process(ws, [{"id": "x", "query": "nothing here", "alt_queries": ["Kyoto temple"]}], {}, [p])
        assert not res["images"]["x"].fallback and p.queries == ["nothing here", "Kyoto temple"]
        many = [{"id": f"n{i}", "query": f"place {i}"} for i in range(20)]
        assert len(images.process(ws, many, {}, [p], limit=12)["images"]) == 12


PAGE = """<!doctype html><html><head><link href="https://fonts.googleapis.com/css2?family=Jost" rel="stylesheet">
<link rel="stylesheet" href="style.css"></head><body>
<img src="https://images.unsplash.com/photo-1603778865205-e2b044eaf4a7?w=800&q=80" alt="Santorini, Greece">
<img src="https://images.unsplash.com/photo-1566073771259-6a8506099945?w=800&q=80" alt="Fairmont Banff Springs hotel">
<img src="images/hero.jpg" alt="Lake Louise at sunrise">
<img src="https://via.placeholder.com/400x300" alt="Eichardt's Private Hotel">
<img src="logo.svg" alt="Wanderly">
<img src="data:image/svg+xml;utf8,<svg/>" alt="x">
</body></html>"""
SCRIPT = """const hotels = [{ title: 'Aman Tokyo', location: 'Otemachi, Tokyo',
  image: 'https://images.unsplash.com/photo-1544834131-030011090f3f?w=800&q=80' },
  { title: `x`, image: `${base}/a.jpg` }];"""
CSS = """.hero { background: url("images/hero.jpg") center/cover; } .x { background: url('bg.png'); }"""
STATUS = {"https://images.unsplash.com/photo-1603778865205-e2b044eaf4a7?w=800&q=80": 404,
          "https://images.unsplash.com/photo-1566073771259-6a8506099945?w=800&q=80": 200,
          "https://images.unsplash.com/photo-1544834131-030011090f3f?w=800&q=80": 404}


def _site(ws):
    (Path(ws) / "index.html").write_text(PAGE, encoding="utf-8")
    (Path(ws) / "script.js").write_text(SCRIPT, encoding="utf-8")
    (Path(ws) / "style.css").write_text(CSS, encoding="utf-8")
    (Path(ws) / "logo.svg").write_text("<svg xmlns='http://www.w3.org/2000/svg'/>", encoding="utf-8")


def test_find_and_classify_broken_image_references():
    with tempfile.TemporaryDirectory() as ws:
        _site(ws)
        refs = image_fix.find_refs(ws)
        urls = {(r["file"].name, r["url"]) for r in refs}
        assert not any("fonts.googleapis" in u or u.startswith("data:") or "${" in u for _, u in urls), urls
        assert ("style.css", "images/hero.jpg") in urls and ("style.css", "bg.png") in urls
        q = {r["url"]: r["query"] for r in refs if r["file"].name in ("index.html", "script.js")}
        assert q["https://via.placeholder.com/400x300"] == "Eichardt's Private Hotel"
        assert q["https://images.unsplash.com/photo-1544834131-030011090f3f?w=800&q=80"] in ("Aman Tokyo",
                                                                                           "Otemachi, Tokyo")
        bad = image_fix.broken_refs(ws, refs, status=lambda u: STATUS.get(u))
        why = {(r["file"].name, r["url"]): r["why"] for r in bad}
        assert why[("index.html", "https://images.unsplash.com/photo-1603778865205-e2b044eaf4a7?w=800&q=80")] \
            == "the URL returns HTTP 404"
        assert ("index.html", "https://images.unsplash.com/photo-1566073771259-6a8506099945?w=800&q=80") not in why
        assert "placeholder" in why[("index.html", "https://via.placeholder.com/400x300")]
        assert why[("index.html", "images/hero.jpg")] == "the file does not exist"
        assert ("index.html", "logo.svg") not in why                         # exists
        # offline: a failed request is not the page's fault
        assert not [r for r in image_fix.broken_refs(ws, refs, status=lambda u: None) if r["remote"]
                    and "placeholder" not in r["why"]]
        # URLs Tandem itself provided are never re-checked
        allowed = tuple(STATUS)
        assert not [r for r in image_fix.broken_refs(ws, refs, allowed=allowed, status=lambda u: 404)
                    if r["url"] in allowed]


def test_repair_replaces_broken_links_in_place_and_keeps_credits():
    with tempfile.TemporaryDirectory() as ws:
        _site(ws)
        (Path(ws) / "ATTRIBUTION.md").write_text("# Image credits\n\n| hero | X | y | CC0 | z |\n", encoding="utf-8")
        p = FakeProvider()
        rep = image_fix.repair(ws, WANDERLY_GOAL, {}, providers=[p], status=lambda u: STATUS.get(u))
        assert not rep["findings"], rep["findings"]
        html = (Path(ws) / "index.html").read_text(encoding="utf-8")
        js = (Path(ws) / "script.js").read_text(encoding="utf-8")
        css = (Path(ws) / "style.css").read_text(encoding="utf-8")
        assert "photo-1603778865205" not in html and "placeholder" not in html and 'src="images/hero.jpg"' not in html
        assert "photo-1566073771259" in html                                 # it loads: left alone
        assert "photo-1544834131" not in js and "images/fix-" in js
        assert "images/hero.jpg" not in css and "bg.png" not in css
        for r in rep["replaced"]:
            assert (Path(ws) / r["new"]).is_file(), r
        assert any("Santorini Greece" in q for q in p.queries), p.queries
        att = (Path(ws) / "ATTRIBUTION.md").read_text(encoding="utf-8")
        assert "| hero | X" in att and "| fix-" in att                        # earlier credits kept
        assert len(rep["changed"]) == 3
        # a second pass finds nothing left to repair
        again = image_fix.repair(ws, WANDERLY_GOAL, {}, providers=[p], status=lambda u: STATUS.get(u))
        assert not again["replaced"] and not again["findings"]


def test_repair_reports_what_it_cannot_fix():
    with tempfile.TemporaryDirectory() as ws:
        _site(ws)
        rep = image_fix.repair(ws, WANDERLY_GOAL, {}, providers=[], status=lambda u: STATUS.get(u))
        assert rep["findings"] and not rep["replaced"]
        assert any("no licensed photo" in f for f in rep["findings"])


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("image fix tests passed")
