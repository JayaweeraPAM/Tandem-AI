"""Route check + design drift for React builds (coding_engine/app_check.py).

Run: python tests/test_app_check.py      (also collected by pytest)
The live browser test runs only when TANDEM_VITE_NODE_MODULES points at a node_modules folder that holds vite,
react, react-dom and react-router-dom (e.g. a finished Tandem React build).
"""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

APP = """import { Routes, Route, Navigate } from 'react-router-dom';
import Layout from './layouts/Layout';
import Dashboard from './pages/Dashboard';
import Team from './pages/Team';
export default function App() {
  return (
    <Routes>
      <Route path="/" element={<Layout />}>
        <Route index element={<Navigate to="/dashboard" replace />} />
        <Route path="dashboard" element={<Dashboard />} />
        <Route path="team" element={<Team />} />
        <Route path="projects/:id" element={<Dashboard />} />
      </Route>
      <Route path="*" element={<Navigate to="/" />} />
    </Routes>
  );
}
"""
NAV = """const items = [{ to: '/dashboard', label: 'Dashboard' }, { to: '/calendar', label: 'Calendar' }];
export default function Sidebar() { return <nav>{items.map(i => <a key={i.to}>{i.label}</a>)}</nav>; }
"""


def _project(d: Path):
    (d / "src" / "pages").mkdir(parents=True)
    (d / "src" / "components").mkdir()
    (d / "package.json").write_text('{"name": "t", "type": "module", "scripts": {"dev": "vite"}}')
    (d / "src" / "App.jsx").write_text(APP)
    (d / "src" / "components" / "Sidebar.jsx").write_text(NAV)


def test_routes_from_router_and_nav():
    from coding_engine import app_check as a
    with tempfile.TemporaryDirectory() as d:
        _project(Path(d))
        assert a.find_routes(d) == ["/", "/dashboard", "/team", "/calendar"]   # no * and no :id


def test_style_findings_flag_colours_inline_styles_and_missing_page_frame():
    from coding_engine import app_check as a
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        _project(root)
        inline = "\n".join(f'      <p style={{{{ color: "#22c55e", margin: {i} }}}}>x</p>' for i in range(9))
        (root / "src" / "pages" / "Team.jsx").write_text(
            "export default function Team() {\n  return (\n    <div>\n" + inline + "\n    </div>\n  );\n}\n")
        (root / "src" / "pages" / "Dashboard.jsx").write_text(
            'export default function Dashboard() { return <div className="page"><header className="page-header">'
            '<h1>Dashboard</h1></header></div>; }\n')
        (root / "src" / "styles").mkdir()
        (root / "src" / "styles" / "tandem-ui.css").write_text(".btn { color: #ffffff; background: #000; } " * 5)
        f = a.style_findings(d)
        team = [x for x in f if "Team.jsx" in x]
        assert any("hardcodes 9 colours" in x and "#22c55e x9" in x for x in team), f
        assert any("9 inline style" in x for x in team), f
        assert any("page frame" in x for x in team), f
        assert not [x for x in f if x.startswith(("design: src/pages/Dashboard", "design: src/styles/tandem-ui"))], f


def test_no_vite_skips_softly():
    from coding_engine import app_check as a
    with tempfile.TemporaryDirectory() as d:
        _project(Path(d))
        r = a.check_routes(d)
        assert r["skipped"] and not r["findings"], r


def test_findings_are_grouped_across_routes():
    from coding_engine import app_check as a
    ev = [("layout", r, 375, "at 375px the page is 753px wide (sideways scroll)") for r in ("/", "/a", "/b", "/c")]
    ev += [("crash", "/team", 1440, "crashed: x is not defined at src/pages/Team.jsx:3"),
           ("crash", "/team", 375, "crashed: x is not defined at src/pages/Team.jsx:3"),
           ("http", "", 0, "/src/script.js returns HTTP 404")]
    out = a._group(ev, 4)
    assert out[0] == "route /team crashed: x is not defined at src/pages/Team.jsx:3"      # crashes first, once
    assert any(x.startswith("every route (4 of 4) at 375px") and "shared layout" in x for x in out), out
    assert "/src/script.js returns HTTP 404" in out


def test_transformed_line_maps_back_to_the_source():
    from coding_engine import app_check as a
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        _project(root)
        (root / "src" / "pages" / "Team.jsx").write_text(
            "import { useMemo } from 'react';\n\nexport default function Team() {\n"
            "  const [q, setQ] = useState('');\n  return <p>{q}</p>;\n}\n")
        stack = "ReferenceError: useState is not defined\n    at Team (http://127.0.0.1:5555/src/pages/Team.jsx?t=1:323:9)"
        assert a._source_ref(stack, "http://127.0.0.1:5555", root, "useState is not defined") == "src/pages/Team.jsx:4"


def test_live_route_crash_is_reported_with_file_and_line():
    nm = os.environ.get("TANDEM_VITE_NODE_MODULES", "")
    if not nm or not (Path(nm) / ".bin").is_dir():
        print("  (live route test skipped: set TANDEM_VITE_NODE_MODULES)")
        return
    from coding_engine import app_check as a
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        (root / "src" / "pages").mkdir(parents=True)
        (root / "package.json").write_text('{"name": "t", "type": "module"}')
        (root / "index.html").write_text('<!doctype html><html><body><div id="root"></div>'
                                         '<script type="module" src="/src/main.jsx"></script></body></html>')
        (root / "vite.config.js").write_text("export default {};\n")
        (root / "src" / "main.jsx").write_text(
            "import { createRoot } from 'react-dom/client';\nimport { BrowserRouter, Routes, Route } from "
            "'react-router-dom';\nimport Good from './pages/Good';\nimport Bad from './pages/Bad';\n"
            "createRoot(document.getElementById('root')).render(<BrowserRouter><Routes>"
            "<Route path=\"/\" element={<Good />} /><Route path=\"/bad\" element={<Bad />} />"
            "</Routes></BrowserRouter>);\n")
        (root / "src" / "pages" / "Good.jsx").write_text(
            "export default function Good() { return <main><h1>Everything works here</h1><p>A real page with "
            "enough text to not count as blank.</p></main>; }\n")
        (root / "src" / "pages" / "Bad.jsx").write_text(
            "export default function Bad() {\n  const items = undefined;\n  return <ul>{items.map(i => <li>{i}</li>)}"
            "</ul>;\n}\n")
        import _winapi
        _winapi.CreateJunction(nm, str(root / "node_modules"))
        try:
            r = a.check_routes(root, widths=(1440,), extra=False)
        finally:
            os.rmdir(root / "node_modules")                      # remove the junction, not its target
        assert not r["skipped"], r["skipped"]
        crash = [f for f in r["findings"] if f.startswith("route /bad crashed")]
        assert crash and "src/pages/Bad.jsx" in crash[0], r["findings"]
        assert not [f for f in r["findings"] if f.startswith("route / ")], r["findings"]
        assert r["ok_routes"] == 1


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
    print("app check tests passed")
