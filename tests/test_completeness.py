"""The deliverables checklist: a build that skips pages must not end as "completed".

Run: python tests/test_completeness.py      (also collected by pytest)
"""
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from coding_engine import completeness as c  # noqa: E402

NAV = ["Overview", "My Tasks", "Projects", "Kanban Board", "Calendar", "Analytics", "Team", "Settings"]
GOAL = ("Create a persistent sidebar containing:\n\n" + "".join(f"- {n}\n" for n in NAV)
        + "\nSuggested structure:\n- src/components/\n- src/pages/\n- src/hooks/\n")

PAGE = """import React from 'react';
import {{ useApp }} from '../context/AppContext';

export default function {name}() {{
  const {{ tasks }} = useApp();
  return (
    <section className="page page-{lower}">
      <h1>{name}</h1>
      <ul>{{tasks.map(t => <li key={{t.id}}>{{t.title}} - {{t.status}} - due {{t.dueDate}}</li>)}}</ul>
      <p>Everything about {lower}: filters, sorting and the details panel for each record live here.</p>
    </section>
  );
}}
"""


def _ui(file_map=None, nav=NAV, steps=(), acceptance=""):
    return NS(file_map=file_map or [], site_content={"nav": list(nav)},
              plan=NS(steps=[NS(title=t) for t in steps]), acceptance_text=acceptance)


def _app(root: Path, pages, routed=None, stubs=(), hooks=True):
    (root / "src" / "pages").mkdir(parents=True)
    (root / "package.json").write_text('{"name": "app", "scripts": {"build": "vite build"}}')
    for p in pages:
        body = "export default function %s() { return <h1>Coming soon</h1>; }\n" % p if p in stubs else \
            PAGE.format(name=p, lower=p.lower())
        (root / "src" / "pages" / f"{p}.jsx").write_text(body)
    routed = pages if routed is None else routed
    imports = "\n".join(f"import {p} from './pages/{p}';" for p in routed)
    routes = "\n".join(f'      <Route path="/{p.lower()}" element={{<{p} />}} />' for p in routed)
    (root / "src" / "App.jsx").write_text(f"{imports}\nimport {{ Routes, Route }} from 'react-router-dom';\n"
                                          f"export default function App() {{\n  return (\n    <Routes>\n{routes}\n"
                                          f"    </Routes>\n  );\n}}\n")
    (root / "src" / "components").mkdir()
    (root / "src" / "components" / "Sidebar.jsx").write_text(PAGE.format(name="Sidebar", lower="sidebar"))
    if hooks:
        (root / "src" / "hooks").mkdir()
        (root / "src" / "hooks" / "useTasks.js").write_text(
            "import { useMemo } from 'react';\nexport function useTasks(tasks, filter) {\n"
            "  return useMemo(() => tasks.filter(t => !filter || t.status === filter)\n"
            "    .sort((a, b) => a.dueDate.localeCompare(b.dueDate)), [tasks, filter]);\n}\n")


ALL = ["Dashboard", "MyTasks", "Projects", "Kanban", "Calendar", "Analytics", "Team", "Settings"]


def test_manifest_has_every_page_and_listed_folder():
    items = c.manifest(_ui(steps=["Calendar & Analytics Pages", "Team, Settings & Shared Polish"]), GOAL)
    pages = [i["name"] for i in items if i["kind"] == "page"]
    assert pages == NAV, pages                              # plan titles repeat nav pages: no duplicates
    assert [i["path"] for i in items if i["kind"] == "dir"] == ["src/components", "src/pages", "src/hooks"]
    md = c.markdown(items)
    assert "Deliverables checklist" in md and "page **Analytics**" in md and "`src/hooks/`" in md


def test_page_names_from_plan_text():
    assert c._page_names_from_text("5. Calendar & Analytics Pages") == ["Calendar", "Analytics"]
    assert c._page_names_from_text("- Team page displays member cards") == ["Team"]
    assert c._page_names_from_text("Team, Settings and Billing views") == ["Team", "Settings", "Billing"]


def test_missing_stub_and_unrouted_pages_are_reported():
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        _app(root, [p for p in ALL if p != "Analytics"], routed=[p for p in ALL if p not in ("Analytics", "Settings")],
             stubs=("Team",))
        miss = c.check(root, c.manifest(_ui(), GOAL))
        assert len(miss) == 3, miss
        assert any(m.startswith("missing page: Analytics") for m in miss)
        assert any(m.startswith("unfinished page: Team") and "Coming soon" in m for m in miss)
        assert any(m.startswith("unreachable page: Settings") for m in miss)
        assert c.summary(miss) == "Analytics, Team in src/pages/Team.jsx, Settings"


def test_complete_app_reports_nothing():
    with tempfile.TemporaryDirectory() as d:
        _app(Path(d), ALL)
        assert c.check(d, c.manifest(_ui(), GOAL)) == []


def test_empty_listed_folder_is_reported():
    with tempfile.TemporaryDirectory() as d:
        _app(Path(d), ALL, hooks=False)
        assert c.check(d, c.manifest(_ui(), GOAL)) == ["empty folder: src/hooks/ (the request lists it; put its "
                                                       "real code there)"]


def test_app_in_a_subfolder_is_found():
    with tempfile.TemporaryDirectory() as d:
        sub = Path(d) / "nexusflow"
        sub.mkdir()
        _app(sub, ALL)
        assert c.project_root(d) == sub and c.check(d, c.manifest(_ui(), GOAL)) == []


def test_icon_with_the_page_name_does_not_count_as_a_route():
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        _app(root, ["Calendar", "Kanban"], routed=["Kanban"])
        (root / "src" / "pages" / "Kanban.jsx").write_text(
            "import { Calendar } from 'lucide-react';\n" + PAGE.format(name="Kanban", lower="kanban")
            .replace("<h1>Kanban</h1>", "<h1>Kanban <Calendar size={13} /></h1>"))
        miss = c.check(root, c.manifest(_ui(nav=["Calendar", "Kanban Board"]), ""))
        assert miss and miss[0].startswith("unreachable page: Calendar"), miss


def test_file_map_files_match_other_extensions_and_stubs():
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        _app(root, ALL)
        fm = [{"path": "src/pages/Team.tsx", "role": "team page"},           # written as .jsx: fine
              {"path": "src/utils/date.js", "role": "date helpers"}]           # never written
        miss = c.check(root, c.manifest(_ui(file_map=fm, nav=[]), ""))
        assert miss == ["missing file: src/utils/date.js (date helpers)"], miss
        assert c.manifest(_ui(file_map=fm, nav=[]), "", kit=True) == []     # a kit build's map is not a contract


def test_static_site_pages_are_sections():
    with tempfile.TemporaryDirectory() as d:
        Path(d, "index.html").write_text('<section id="menu"></section><section id="about-us"></section>')
        nav = _ui(nav=["Menu", "About us", "Contact"])
        assert c.check(d, c.manifest(nav, "")) == []           # one page: nav labels are anchors, not checked
        Path(d, "gallery.html").write_text("<main></main>")
        miss = c.check(d, c.manifest(nav, ""))
        assert miss == ["missing page/section: Contact (no section or page for it)"], miss


def test_rounds_stop_when_nothing_improves():
    assert c.should_continue(["a", "b"], 0, None, 3)
    assert c.should_continue(["a"], 1, 2, 3)                 # got closer
    assert not c.should_continue(["a", "b"], 1, 2, 3)        # the round fixed nothing
    assert not c.should_continue(["a"], 3, 2, 3)             # out of rounds
    assert not c.should_continue([], 0, None, 3)
    p = c.completion_prompt(["missing page: Team (x)"], 12)
    assert "1 of 12" in p and "missing page: Team" in p and "a route" in p


def test_real_request_gives_only_the_requested_pages():
    goal = (Path(__file__).parent / "fixtures" / "nexusflow_goal.txt").read_text(encoding="utf-8")
    ui = _ui(nav=["Features", "Solutions", "Pricing", "Customers", "Resources", "Changelog"],
             steps=["Build Dashboard Page", "Build Projects Page", "My Tasks Page", "Calendar & Analytics Pages"])
    items = c.manifest(ui, goal)
    assert [i["name"] for i in items if i["kind"] == "page"] == NAV       # no marketing nav, no "Build ..."
    assert "Global search" not in str(items)                              # top-bar controls are not pages
    assert any(i["kind"] == "scope" for i in items)


def test_unrequested_pages_and_empty_feature_folders_are_reported():
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        _app(root, ALL + ["Pricing"])
        (root / "src" / "components" / "team").mkdir()
        miss = c.check(root, c.manifest(_ui(), GOAL))
        assert any(m.startswith("unrequested page: Pricing") for m in miss), miss
        assert any(m.startswith("empty folder: src/components/team/") for m in miss), miss
        assert len(miss) == 2, miss


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
    print("completeness tests passed")
