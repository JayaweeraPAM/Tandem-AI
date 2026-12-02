"""Quality scoring: four separate scores, each one only from checks that actually ran. A category with no
evidence reports "not measured" and never a pass. Run: python tests/test_quality.py"""
import os
import sys
import tempfile
from pathlib import Path

tmp = tempfile.mkdtemp()
os.environ["APPDATA"] = tmp
os.environ["USERPROFILE"] = tmp
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import lint  # noqa: E402
import quality  # noqa: E402
import verifier  # noqa: E402

# -- nothing ran: nothing is scored -------------------------------------------------------------
empty = quality.build()
assert set(empty["not_measured"]) == set(quality.CATEGORIES), empty
for cat in quality.CATEGORIES:
    d = empty["scores"][cat]
    assert d["value"] is None and d["measured"] is False, (cat, d)
assert "not measured" in quality.table(empty)
assert "no browser verification in this run" in quality.table(empty)

# -- browser checks are routed to the category they belong to -----------------------------------
assert quality.route("text contrast >= 4.5:1 (computed)") == "accessibility"
assert quality.route("tap targets >= 44px, header not over content") == "accessibility"
assert quality.route("no horizontal scroll") == "visual"
assert quality.route("no console errors / failed requests") == "technical"
assert quality.route("filter buttons change the grid") == "functional"

rep = verifier.Report(rows=[
    verifier.Row(375, "no horizontal scroll", True),
    verifier.Row(375, "text contrast >= 4.5:1 (computed)", False, "h1 2.1:1 on .hero"),
    verifier.Row(390, "filter buttons change the grid", True),
    verifier.Row(1366, "filter buttons change the grid", False, "nothing happened"),
    verifier.Row(1366, "no console errors / failed requests", True),
])
r = quality.build(verify=rep, findings=[], build_result=(True, ""))
s = r["scores"]
assert s["functional"]["checks"] == 2 and s["functional"]["failed"] == 1 and s["functional"]["value"] == 50
assert s["accessibility"]["value"] == 0 and "h1 2.1:1 on .hero" in s["accessibility"]["failures"][0]
assert s["visual"]["value"] == 100
assert s["technical"]["measured"] and s["technical"]["value"] == 100       # clean lint + a passing build
assert r["not_measured"] == []

# -- a failed build drags only the technical score ----------------------------------------------
r2 = quality.build(verify=rep, findings=[lint.Finding("script.js", 12, "x is not defined")],
                   build_result=(False, "esbuild: unexpected token"))
#  one technical check passed (no console errors), the lint error and the build failed: 1 of 3.
assert r2["scores"]["technical"]["value"] == 33 and r2["scores"]["functional"]["value"] == 50, r2["scores"]
assert any("esbuild" in f for f in r2["scores"]["technical"]["failures"])

# -- vision: a skipped critique leaves no visual score invented ---------------------------------
r3 = quality.build(verify=None, vision_skipped="skipped: no Vision model configured (Settings > Images)")
assert r3["scores"]["visual"]["measured"] is False and r3["scores"]["visual"]["value"] is None
assert "no Vision model configured" in " ".join(r3["scores"]["visual"]["notes"])

# -- vision: a rubric is reported as a note, its fixes as failed visual checks -------------------
crit = {"scores": {"hierarchy": 5, "typography": 4}, "fixes": [
    {"selector": ".hero h1", "property": "font-size", "why": "headline too small for the viewport"}]}
r4 = quality.build(verify=rep, critique=crit, visual={"cached": True, "viewports": [
    {"viewport": "375x812", "regression": True, "diff": 0.21}]})
vis = r4["scores"]["visual"]
assert vis["measured"] and any("vision rubric 90/100" in n for n in vis["notes"]), vis["notes"]
assert any("reused from the cached round" in n for n in vis["notes"])
assert any("changed 21.0% since the previous round" in n for n in vis["notes"])
assert any(".hero h1" in f for f in vis["failures"])


class Img:
    def __init__(self, purpose, alt, fallback=False):
        self.purpose, self.alt, self.fallback, self.src = purpose, alt, fallback, f"assets/{purpose}.jpg"
        self.width = self.height = 800
        self.provider = "pexels"


# -- assets: a placeholder is not a pass, missing alt text costs accessibility -------------------
r5 = quality.build(verify=rep, images={"a": Img("hero", "A roasted coffee bean close-up"),
                                       "b": Img("card", "", fallback=True)})
assert r5["scores"]["visual"]["failed"] == 1, r5["scores"]["visual"]["failures"]
assert any("placeholder" in f for f in r5["scores"]["visual"]["failures"])
#  the contrast row from `rep` plus the missing alt text: two accessibility failures.
assert r5["scores"]["accessibility"]["failed"] == 2, r5["scores"]["accessibility"]
assert any("alt text" in f for f in r5["scores"]["accessibility"]["failures"])

# -- verification that could not run is reported, not scored as failure --------------------------
broke = quality.build(verify=verifier.Report(error="Playwright is not installed"))
assert broke["scores"]["functional"]["measured"] is False
assert "could not run" in " ".join(broke["scores"]["functional"]["notes"])

# -- round trip through the workspace -----------------------------------------------------------
ws = Path(tempfile.mkdtemp())
assert quality.save(ws, r) is not None
assert quality.load(ws)["scores"]["functional"]["value"] == 50
assert quality.load(Path(tempfile.mkdtemp())) == {}          # no report yet: empty, never a fake one

print("quality tests passed")
