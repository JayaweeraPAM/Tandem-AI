"""Manifest integrity + on-demand install. Run: python tests/test_reactbits.py [--live]"""
import json
import os
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

tmp = tempfile.mkdtemp()
os.environ["APPDATA"] = tmp
os.environ["USERPROFILE"] = tmp
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reactbits as rb  # noqa: E402

# ── manifest ───────────────────────────────────────────────────────────────
comps = rb.components()
assert 25 <= len(comps) <= 30, len(comps)
need = {"id", "category", "file", "deps", "props", "weight", "use_when", "avoid_when",
        "usage_snippet", "registry", "import"}
assert len({c["id"] for c in comps}) == len(comps)
for c in comps:
    assert need <= set(c), (c["id"], need - set(c))
    assert c["category"] in ("text", "background", "component", "effect"), c["id"]
    assert c["weight"] in ("light", "medium", "heavy"), c["id"]
    assert c["use_when"] and c["avoid_when"] and c["usage_snippet"].startswith("<"), c["id"]
    assert c["file"] == f"src/components/reactbits/{c['id']}.tsx"
    assert all(rb.package_name_ok(rb.split_dep(d)[0]) for d in c["deps"]), c["deps"]
    assert c["props"] and all({"name", "type", "default"} <= set(p) for p in c["props"])
heavy = {c["id"] for c in comps if c["weight"] == "heavy"}
assert heavy == {"Aurora", "Particles", "DotGrid", "RippleGrid", "Grainient", "MetaBalls"}, heavy
assert {c["category"] for c in comps} == {"text", "background", "component", "effect"}
for must in ("SplitText", "BlurText", "GradientText", "CountUp", "ScrollReveal", "Aurora", "Particles",
             "SpotlightCard", "TiltedCard", "Magnet", "Dock", "Stepper", "AnimatedList", "MagicBento"):
    assert rb.get(must), must
# licence: NO React Bits source is bundled in the app
bundled = [p for p in (Path(rb.ASSET_DIR)).rglob("*") if p.suffix in (".tsx", ".ts", ".jsx", ".js", ".css")]
assert not bundled, bundled
assert rb.split_dep("@gsap/react@^2.1.2") == ("@gsap/react", "^2.1.2") and rb.split_dep("gsap") == ("gsap", "*")

# planner summary: id, weight, use_when only
summ = rb.planner_summary()
assert "SplitText [medium]:" in summ and "usage" not in summ.lower() and len(summ.splitlines()) == len(comps)
assert "Aurora" not in rb.planner_summary(["SplitText"])

# ── mock registry ───────────────────────────────────────────────────────────
SRC = "'use client';\nimport React from 'react';\nexport default function X() { return <div/>; }\n"
served = {"n": 0}
mode = {"extra_dep": False}


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        served["n"] += 1
        name = self.path.rsplit("/", 1)[-1]
        if name == "LICENSE.md":
            body = b"MIT + Commons Clause test license"
        elif name.endswith("-TS-TW.json"):
            c = rb.get(name[:-len("-TS-TW.json")])
            if not c:
                self.send_response(404); self.end_headers(); return
            deps = list(c["deps"]) + (["evil-pkg@1.0.0"] if mode["extra_dep"] else [])
            body = json.dumps({"name": name[:-5], "dependencies": deps,
                               "files": [{"path": f"{c['id']}/{c['id']}.tsx",
                                          "content": SRC.replace("X", c["id"])}]}).encode()
        else:
            self.send_response(404); self.end_headers(); return
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


srv = HTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
os.environ["TANDEM_REACTBITS_BASE"] = f"http://127.0.0.1:{srv.server_port}/r"
rb.LICENSE_URL = f"http://127.0.0.1:{srv.server_port}/LICENSE.md"

proj = Path(tempfile.mkdtemp())
try:
    rb.install("SplitText", proj)
    raise SystemExit("expected error: no package.json yet")
except rb.ReactBitsError as e:
    assert "package.json" in str(e)

(proj / "package.json").write_text(json.dumps({"name": "site", "dependencies": {"react": "^19.0.0"}}))
r = rb.install("SplitText", proj)
f = proj / "src" / "components" / "reactbits" / "SplitText.tsx"
assert f.is_file() and "export default" in f.read_text(encoding="utf-8")
assert r["deps_added"] == ["gsap", "@gsap/react"], r
pj = json.loads((proj / "package.json").read_text())
assert pj["dependencies"]["gsap"].startswith("^3") and pj["dependencies"]["react"] == "^19.0.0"
assert "Commons Clause" in (f.parent / "LICENSE-react-bits.md").read_text(encoding="utf-8")

# second install: cached (no second download), existing deps untouched, nothing re-added
n = served["n"]
r2 = rb.install("SplitText", proj)
assert served["n"] == n and r2["deps_added"] == [], (served, r2)

# dependency-free component adds nothing
assert rb.install("SpotlightCard", proj)["deps_added"] == []

# unknown ids never reach the network or the filesystem
try:
    rb.install("../../etc/passwd", proj)
    raise SystemExit("expected refusal")
except rb.ReactBitsError as e:
    assert "not in the component manifest" in str(e)

# a registry that suddenly asks for an unknown npm package is refused
mode["extra_dep"] = True
try:
    rb.install("BlurText", proj)
    raise SystemExit("expected refusal of extra dependency")
except rb.ReactBitsError as e:
    assert "evil-pkg" in str(e)
assert not (proj / "src/components/reactbits/BlurText.tsx").exists()
mode["extra_dep"] = False

# offline with a warm cache still works; offline cold gives a clear error
os.environ["TANDEM_REACTBITS_BASE"] = "http://127.0.0.1:9/r"
assert rb.install("SplitText", proj)["id"] == "SplitText"
try:
    rb.install("Magnet", proj)
    raise SystemExit("expected download error")
except rb.ReactBitsError as e:
    assert "could not download Magnet" in str(e)

print("reactbits (mock registry) tests passed")

# ── optional: the real registry ────────────────────────────────────────────────
if "--live" in sys.argv:
    os.environ.pop("TANDEM_REACTBITS_BASE")
    rb.CACHE_DIR = Path(tempfile.mkdtemp())
    rb.LICENSE_URL = "https://raw.githubusercontent.com/DavidHDev/react-bits/main/LICENSE.md"
    live = Path(tempfile.mkdtemp())
    (live / "package.json").write_text(json.dumps({"name": "site", "dependencies": {}}))
    for cid in ("SplitText", "Aurora", "SpotlightCard", "Stepper", "MagicBento"):
        r = rb.install(cid, live)
        src = (live / rb.get(cid)["file"]).read_text(encoding="utf-8")
        assert "export default" in src and len(src) > 3000, cid
    assert "Commons Clause" in (live / "src/components/reactbits/LICENSE-react-bits.md").read_text(encoding="utf-8")
    print("reactbits LIVE registry test passed:", sorted(json.loads((live / "package.json").read_text())["dependencies"]))
