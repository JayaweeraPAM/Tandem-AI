"""Next.js builds are checked by their route folders, and film posters are never swapped for stock photos.

Run: python -m pytest tests/test_nextjs_checks.py
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import settings  # noqa: E402
import webkit  # noqa: E402
from coding_engine import app_check, completeness as C, image_fix  # noqa: E402

PAGE = "export default function Page() {\n  return <main><h1>Films</h1><p>" + "A real page with real text. " * 12 + "</p></main>;\n}\n"


def _app(ws: Path) -> Path:
    root = ws / "app"
    for rel in ("page.tsx", "movies/page.tsx", "movie/[id]/page.tsx", "(shop)/discover/page.tsx", "auth/[...mode]/page.tsx",
                "api/movies/route.ts", "@modal/page.tsx"):
        f = root / "src" / "app" / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(PAGE)
    (root / "package.json").write_text('{"dependencies": {"next": "16.5.3"}}')
    (root / "src/components/ui").mkdir(parents=True)
    (root / "src/components/ui/button.tsx").write_text(PAGE)
    return root


def _page(name):
    return {"kind": "page", "name": name, "path": "", "why": ""}


def test_route_folders_are_the_pages(tmp_path):
    root = _app(tmp_path)
    assert C.project_root(tmp_path) == root and C.is_next(root)
    assert sorted(C.next_pages(root)) == ["/", "/auth/[...mode]", "/discover", "/movie/[id]", "/movies"]
    items = [_page(n) for n in ("Home", "Movies", "Discover", "Authentication")]
    items += [{"kind": "file", "name": "ui", "path": "components/ui/*.tsx", "why": ""},
              {"kind": "scope", "name": "requested pages", "path": "", "why": "", "pages": ["Home", "Movies"]}]
    assert C.check(tmp_path, items) == []
    gone = C.check(tmp_path, [_page("Pricing")])
    assert len(gone) == 1 and "app/pricing/page.tsx" in gone[0]


def test_routes_to_open_and_dynamic_ones(tmp_path):
    root = _app(tmp_path)
    assert app_check.find_routes(root) == ["/", "/discover", "/movies"]
    rx = app_check._dynamic_routes(root)
    assert rx["/movie/[id]"].match("/movie/27205") and not rx["/movie/[id]"].match("/movie/1/cast")
    assert rx["/auth/[...mode]"].match("/auth/login")


def test_a_vite_app_is_still_checked_through_its_router(tmp_path):
    (tmp_path / "src/pages").mkdir(parents=True)
    (tmp_path / "package.json").write_text('{"dependencies": {"react": "19", "next-themes": "1"}}')
    (tmp_path / "src/pages/Movies.jsx").write_text(PAGE)
    assert not C.is_next(tmp_path)
    assert C.check(tmp_path, [_page("Movies")])[0].startswith("unreachable page: Movies")


def test_photos_beside_the_app_move_to_its_public_folder(tmp_path):
    root = _app(tmp_path)
    (tmp_path / "images").mkdir()
    (tmp_path / "images/hero-960.jpg").write_bytes(b"x")
    assert app_check.public_images(tmp_path) == 1
    assert (root / "public/images/hero-960.jpg").is_file()
    (root / "src/hero.tsx").write_text('const HERO = { image: "/images/hero-960.jpg", alt: "lobby" };')
    assert image_fix.broken_refs(tmp_path) == []


def test_tmdb_posters_are_checked_at_tmdb_and_never_replaced(tmp_path):
    root = _app(tmp_path)
    good, bad = "/9gk7adHYeDvHkCSEqAvQNLV5Uge.jpg", "/" + "a" * 27 + ".jpg"
    f = root / "src/demo.ts"
    f.write_text(f'export const BASE = "https://image.tmdb.org/t/p";\nexport const films = [\n'
                 f'  {{ title: "Inception", poster: "{good}" }},\n  {{ title: "The Matrix", poster: "{bad}" }},\n];\n')
    before, asked = f.read_text(), []

    def status(u):
        asked.append(u)
        return 200 if good in u else 404
    res = image_fix.repair(tmp_path, "a film site", {}, providers=[], status=status)
    assert all(u.startswith("https://image.tmdb.org/t/p/") for u in asked) and len(asked) == 2
    assert f.read_text() == before and not res["replaced"]
    assert len(res["findings"]) == 1 and bad in res["findings"][0]


def test_the_ui_base_is_imported_in_the_root_layout(tmp_path):
    root = _app(tmp_path)
    (root / "src/styles").mkdir()
    (root / "src/styles/tandem-ui.css").write_text("a{}")
    layout = root / "src/app/layout.tsx"
    layout.write_text(PAGE)
    assert webkit.wire_app(tmp_path) and layout.read_text().startswith('import "../styles/tandem-ui.css";')
    assert webkit.wire_app(tmp_path) == []


def test_waiting_for_a_go_ahead_counts_as_a_question():
    assert C.asks_user("To continue I'd run `npm run build` in `app/` and fix what it reports; tell me when to proceed.")


def test_default_models_match_the_default_preset():
    js = (ROOT / "webui/js/agent-presets.js").read_text(encoding="utf-8")
    roles = settings.default_settings()["roles"]
    for role, (pid, model) in settings.DEFAULT_MODELS.items():
        assert roles[role]["provider"] == pid and roles[role]["model"] == model
        assert re.search(rf'{role}: {{ kind: "cloud", provider: "{pid}", model: "{re.escape(model)}" }}', js), role
