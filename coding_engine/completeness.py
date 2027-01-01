"""Did the build deliver everything that was asked for?

The CLI says "success" when the model stops, not when the app is complete: a NexusFlow build ended "completed" with
the Analytics, Team and Settings pages never written and no routes. This module turns the Planner's output into a
checklist of deliverables, checks the workspace against it, and words what is missing as the next instruction.

  manifest(ui, goal, kit)   [{"kind": "file"|"page"|"dir", "name", "path", "why"}]
  markdown(items)           the checklist section of spec.md
  check(ws, items)          ["missing page: Analytics ...", ...]   (empty = complete)
  completion_prompt(miss)   the message that resumes the Claude Code session
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Dict, List, Optional

SKIP_DIRS = {"node_modules", "dist", "build", ".tandem", ".git", ".vite", "coverage", "__pycache__", ".next"}
SRC_EXT = {".js", ".jsx", ".ts", ".tsx", ".vue", ".svelte", ".mjs", ".css", ".scss", ".html", ".json"}
CODE_EXT = (".jsx", ".tsx", ".js", ".ts", ".vue", ".svelte")
CONFIG_NAMES = {"package.json", "vite.config.js", "vite.config.ts", "tsconfig.json", "index.html", ".gitignore",
                "postcss.config.js", "tailwind.config.js", "eslint.config.js", "main.jsx", "main.tsx", "main.js"}
STUB_RX = re.compile(r"coming soon|under construction|todo:?\s*(implement|build|add)|placeholder (page|content|"
                     r"component)|lorem ipsum|not implemented|to be implemented", re.I)
HOST_FILES = {"render.yaml", "vercel.json", "railway.json", "Procfile", "Dockerfile", "docker-compose.yml"}
MIN_PAGE_BYTES = 250
MIN_FILE_BYTES = 120
# words a nav item may use for a page whose file has another common name
ALIASES = {"overview": ["dashboard", "home", "overview"], "home": ["home", "dashboard", "landing"],
           "dashboard": ["dashboard", "overview", "home"],
           "authentication": ["auth", "login", "signin", "register", "signup"]}
_NOT_PAGES = {"logout", "log out", "sign out", "signout", "login", "sign in", "help", "docs", "github", "search"}


#: folders a project keeps its browser app in, beside backend/ or server/
FRONT_DIRS = ("frontend", "client", "web", "webapp", "ui")
BACK_DIRS = ("backend", "server", "api")
_NOTE_RX = re.compile(r"(?:\s+[(\[][^()\[\]]*[)\]]|\s+[-\u2013\u2014]\s+(?:updated?s?|changes?|edit(?:s|ed)?|new))\s*$", re.I)


def clean_path(p: str) -> str:
    """'src/style.css (updates)' -> 'src/style.css'. Planners add such notes to a path, and a file of that name can
    never exist: the coder was asked for it again in every round. Next.js groups, app/(auth)/, stay."""
    p = str(p or "").strip().strip("`").strip()
    while _NOTE_RX.search(p):
        p = _NOTE_RX.sub("", p)
    return p


def tidy_paths(plan, file_map: Optional[List[dict]]) -> Dict[str, str]:
    """Takes those notes out of the plan and the file map, in place; one row per file. Returns {old: new}."""
    notes: Dict[str, str] = {}

    def fix(p):
        new = clean_path(p)
        if new != p:
            notes[str(p)] = new
        return new

    for s in getattr(plan, "steps", None) or []:
        if getattr(s, "files", None):
            s.files = list(dict.fromkeys(x for x in map(fix, s.files) if x))
    rows, seen = [], set()
    for r in file_map or []:
        r["path"] = fix(r.get("path") or "")
        if r["path"] and r["path"] not in seen:
            seen.add(r["path"])
            rows.append(r)
    if file_map is not None:
        file_map[:] = rows
    return notes


def planned_front(paths, goal: str = "") -> str:
    """'frontend' when the plan (or the request) keeps the browser app in frontend/src/, '' when it is at the root."""
    m = re.search(r"(?<![\w/.-])(" + "|".join(FRONT_DIRS) + r")/(?:src/|index\.html)", goal or "")
    if m:
        return m.group(1)
    text = [str(p).replace("\\", "/").removeprefix("./") for p in paths or ()]
    if any(p.startswith("src/") for p in text):
        return ""
    for d in FRONT_DIRS:
        if any(p.startswith((d + "/src/", d + "/index.html")) for p in text):
            return d
    return ""


# ── manifest ────────────────────────────────────────────────────────────────────────────────────────────
def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(s).lower())


def _pascal(s: str) -> str:
    return "".join(w[:1].upper() + w[1:] for w in re.findall(r"[A-Za-z0-9]+", str(s)))


def _page_names_from_text(text: str) -> List[str]:
    """'Calendar & Analytics Pages', 'Team page', 'Settings view' -> Calendar, Analytics, Team, Settings."""
    out = []
    for m in re.finditer(r"((?:[A-Z][\w-]*(?:\s+[A-Z][\w-]*)?\s*(?:,|&|and|\+)\s*)*[A-Z][\w-]*(?:\s+[A-Z][\w-]*)?)"
                         r"\s+(?i:pages?|views?|screens?)\b", text or ""):
        for part in re.split(r"\s*(?:,|&|\band\b|\+)\s*", m.group(1)):
            part = part.strip()
            if part and part.lower() not in ("the", "all", "each", "every", "main", "landing", "shared", "new"):
                out.append(part)
    return out


_VERB_RX = re.compile(r"^(?:build|create|implement|add|design|polish|finish|wire|set\s*up|make|develop|write|"
                      r"complete|refine|scaffold|style|update)\s+(?:the\s+|a\s+)?", re.I)
_NAV_HEAD_RX = re.compile(r"\b(sidebar|side\s*bar|navigation|nav\s*bar|nav|menu|tabs|pages|screens|views|routes)\b",
                          re.I)
_BULLET_RX = re.compile(r"^\s*(?:[-*\u2022]|\d+[.)])\s+(.+?)\s*$")
# pages a router may hold without the user naming them
ALLOWED_EXTRA = {"notfound", "404", "error", "login", "signin", "signup", "register", "layout", "root", "index",
                 "app", "home"}


# "Order Now button" under a "Navigation:" line is a control, not a page
_CONTROL_RX = re.compile(r"\s(?:button|btn|cta|icon|logo|toggle|link|bar|badge|counter|dropdown|hamburger)s?$", re.I)


def _strip_verb(name: str) -> str:
    return _VERB_RX.sub("", name.strip()).strip()


def _short_name(text: str) -> str:
    """A bullet that is just a page name ("My Tasks", "Kanban Board"), else ''."""
    t = re.sub(r"[*_`]", "", text).strip().rstrip(".:")
    words = t.split()
    if not 1 <= len(words) <= 3 or re.search(r"[,;()/=]|\b(and|with|for|the|a|of|to)\b", t, re.I):
        return ""
    return t if t[:1].isupper() else ""


def _pages_from_goal(goal: str) -> List[str]:
    """Page names the user wrote: bullets under a sidebar/navigation/pages line, and short title lines under a
    'Required pages' heading ("Dashboard", "Projects", each followed by its own bullet list)."""
    out: List[str] = []
    lines = (goal or "").splitlines()
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        bar = re.search(r"top|header|toolbar|topbar|nav(?:igation)?\s*bar|app\s*bar", line, re.I)
        if _NAV_HEAD_RX.search(line) and not bar and (line.endswith(":") or re.match(r"^(#+\s*|\d+\.\s*)", line)):
            heading_list = not line.endswith(":")          # "4. Required pages and functionality"
            j = i + 1
            while j < len(lines):
                cur = lines[j].strip()
                if not cur:
                    j += 1
                    continue
                # the next numbered / markdown section ("sidebar with:" may have a numbered list of its own)
                if re.match(r"^(#+\s|\d+\.\s)", cur) and (heading_list or not re.match(r"\d", cur)
                                                          or not _short_name(re.sub(r"^\d+\.\s+", "", cur))):
                    break
                b = _BULLET_RX.match(lines[j])
                if b and not heading_list:
                    name = _short_name(b.group(1))
                    if name:
                        out.append(name)
                    j += 1
                    continue
                if heading_list and not b:
                    name = _short_name(cur)
                    if name:
                        out.append(name)
                    j += 1
                    continue
                if not heading_list:
                    break                                     # the list ended
                j += 1
            i = j
            continue
        i += 1
    return list(dict.fromkeys(out))


def _canon(name: str) -> str:
    """One key per page: Overview / Home / Dashboard are the same page."""
    n = _norm(name)
    return "dashboard" if n in ("overview", "home", "dashboard") else n


def mentioned(goal: str, name: str) -> bool:
    g = (goal or "").lower()
    keys = [name] + ALIASES.get(_norm(name), [])
    return any(re.search(r"(?<![a-z0-9])" + re.escape(k.lower()) + r"(?![a-z0-9])", g) for k in keys)


def _dirs_from_goal(goal: str) -> List[str]:
    """'src/components/', 'frontend/src/pages/', 'backend/routes/' listed by the user -> folders that must hold
    real code. Any other folder in front of src/ is the app's own name, and the workspace is that folder."""
    out = []
    for pre, d in re.findall(r"(?<![\w.-])((?:[\w.-]+/)*)(src/[A-Za-z0-9_-]+)/", goal or ""):
        top = pre.strip("/").split("/")[-1]
        out.append(f"{top}/{d}" if top in FRONT_DIRS + BACK_DIRS else d)
    out += re.findall(r"^\s*[-*\u2022]\s+`?((?:backend|server)/(?!src/)[A-Za-z0-9_-]+)/`?\s*$", goal or "", re.M)
    return list(dict.fromkeys(out))


_ROUTED_RX = re.compile(r"\b(?:react[- ]router|(?<!no )router|routes?|routing|multi[- ]?page|separate pages|"
                        r"required pages)\b", re.I)
# "single-page app" is not in here: an SPA with a router is one too
_ONE_PAGE_RX = re.compile(r"\b(?:one[- ]page(?:r)?|single[- ]page (?:site|website|landing)|"
                          r"(?:all|every)\b[^.\n]{0,30}\bfiles? in the root|no nested (?:component|folder)|"
                          r"no (?:react[- ])?router)\b", re.I)


def single_page(ui, goal: str, plan, pages: List[str]) -> bool:
    """A React/Vite site planned as ONE page: its nav labels are sections of App.jsx, not page files. True only
    when the Planner planned no page file, nothing asks for routes, and either the request says so or every nav
    label is a section of the Planner's own layout."""
    paths = [str(r.get("path") or "") for r in getattr(ui, "file_map", None) or []]
    for p in map(Path, paths):
        if p.suffix in CODE_EXT and (p.parent.name.lower() in ("pages", "views", "screens", "routes", "app")
                                     or re.search(r"(?:page|view|screen)$", p.stem, re.I)):
            return False
    if _ROUTED_RX.search(re.sub(r"no (?:react[- ])?router", "", goal or "", flags=re.I)):
        return False
    if _ONE_PAGE_RX.search(goal or ""):
        return True
    if not any(p.endswith(CODE_EXT) for p in paths) or any(
            _page_names_from_text(getattr(s, "title", "")) for s in getattr(plan, "steps", None) or []):
        return False
    ids = {_norm(s.get("id") or "") for s in (getattr(ui, "ui_brief", None) or {}).get("sections") or []}
    named = [p for p in pages if _norm(p) != "home"]
    return bool(named) and all(_norm(p) in ids for p in named)


def manifest(ui, goal: str = "", kit: bool = False, plan=None, static: bool = False,
             stack: Optional[dict] = None) -> List[dict]:
    """stack: the framework the user named (stack.wanted).
    static: a plain HTML/CSS/JS site (always so for a kit build): pages are sections or .html files."""
    static = static or kit
    items: List[dict] = []
    seen = set()

    def add(kind, name, path="", why=""):
        key = (kind, _canon(name) if kind == "page" else _norm(path or name))
        if key in seen or not _norm(name) or (kind == "page" and _CONTROL_RX.search(name)):
            return
        seen.add(key)
        items.append({"kind": kind, "name": name, "path": path, "why": why, **({"static": True} if static else {}),
                      **({"stack": stack["id"], "stack_name": stack["name"]} if stack else {})})

    goal = goal or ""
    grounded = bool(goal.strip())               # without the request text (tests, old callers) trust the plan

    def requested(name: str) -> bool:
        return not grounded or mentioned(goal, name)

    # 1. the Planner's file map: every file it planned (a kit build writes index/styles/script only, so its map
    #    of other files is not a contract)
    if not kit:
        for r in getattr(ui, "file_map", None) or []:
            p = clean_path(r.get("path"))
            p = p[2:] if p.startswith("./") else p.lstrip("/")
            # .env, .gitignore and the hosting files are Tandem's to write (fullstack.finalize)
            if p and not p.endswith("/") and not Path(p).name.startswith(".") and Path(p).name not in HOST_FILES:
                add("file", Path(p).name, p, str(r.get("role") or "")[:100])
    else:
        add("file", "index.html", "index.html", "the page")
    # 2. pages: the ones the user named, then the Planner's navigation and the pages its plan names - but only
    #    those the request mentions (a Planner once wrote a marketing nav - Pricing, Customers... - for an app,
    #    and the coder built all of them)
    for name in _pages_from_goal(goal):
        add("page", name, "", "named in the request")
    content = getattr(ui, "site_content", None)
    nav = content.get("nav") if isinstance(content, dict) else None
    for n in nav or []:
        label = n.get("label") if isinstance(n, dict) else n
        if isinstance(label, str) and label.strip() and label.strip().lower() not in _NOT_PAGES \
                and requested(label.strip()):
            add("page", label.strip(), "", "in the navigation")
    plan = plan if plan is not None else getattr(ui, "plan", None)
    texts = [getattr(s, "title", "") for s in (getattr(plan, "steps", None) or [])]
    texts.append(str(getattr(ui, "acceptance_text", "") or ""))
    for t in texts:
        for name in _page_names_from_text(t):
            name = _strip_verb(name)              # "Build Dashboard Page" -> Dashboard
            if name and requested(name):
                add("page", name, "", "named in the plan")
    pages = [it["name"] for it in items if it["kind"] == "page"]
    single = not static and bool(pages) and single_page(ui, goal, plan, pages)
    if single:
        for it in items:
            if it["kind"] == "page":
                it["single"] = True
    if grounded and len(pages) >= 2:
        # the router may hold these pages and no others (apart from NotFound, Login...)
        items.append({"kind": "scope", "name": "requested pages", "path": "", "why": "", "pages": pages,
                      **({"static": True} if static else {}), **({"single": True} if single else {})})
    # 3. folders the user asked for by name
    for d in _dirs_from_goal(goal):
        add("dir", d, d, "listed in the request")
    return items


def markdown(items: List[dict]) -> str:
    if not items:
        return ""
    static, single = is_static(items), is_single(items)
    lines = ["## Deliverables checklist (Tandem checks every line after you finish)",
             "Work down this list. Do not finish while a line is missing or a stub. This is a plain HTML/CSS/JS site: "
             "no components, no router, no build step." if static else
             "Work down this list. Do not finish while a line is missing or a stub. This is a ONE-PAGE site: every "
             "nav label is a section of that page, linked with #anchors. Write no page files, no router and no "
             "folders the file list does not name (this overrides the general rules about src/, routes and one "
             "component per file)." if single else
             "Work down this list. Do not finish while a line is missing, a stub, or (pages) not reachable from the "
             "app's navigation/router. One component per file, each under ~250 lines.", ""]
    named = next((it for it in items if it.get("stack")), None)
    if named and not static:
        lines.append(f"- [ ] built with **{named['stack_name']}**, as the user asked (Tandem checks this first)")
    for it in items:
        if it["kind"] == "page" and static:
            lines.append(f"- [ ] **{it['name']}** - a section of the page (or its own .html file when the request "
                         "asks for separate pages), linked from the navigation")
        elif it["kind"] == "page" and single:
            lines.append(f"- [ ] section **{it['name']}** - on the one page (e.g. id=\"{_slug(it['name'])}\"), "
                         "linked from the navigation")
        elif it["kind"] == "scope" and (static or single):
            lines.append("- [ ] no other pages or nav items than the ones above (the request names no others)")
        elif it["kind"] == "page" and it.get("stack") == "next":
            home = _slug(it["name"]) in ("home", "homepage", "landing", "landing-page")
            where = "src/app/page.tsx" if home else f"src/app/{_slug(it['name'])}/page.tsx"
            lines.append(f"- [ ] page **{it['name']}** - its own route folder (e.g. {where}), linked from the navigation")
        elif it["kind"] == "page" and it.get("stack"):
            lines.append(f"- [ ] page **{it['name']}** - its own route and page file, linked from the navigation")
        elif it["kind"] == "page":
            lines.append(f"- [ ] page **{it['name']}** - its own component (e.g. pages/{_pascal(it['name'])}"
                         f".jsx), routed and linked from the navigation")
        elif it["kind"] == "dir":
            lines.append(f"- [ ] folder `{it['path']}/` with real code in it")
        elif it["kind"] == "scope":
            lines.append("- [ ] no other pages, routes or nav items than the ones above (the request names no "
                         "others)")
        else:
            lines.append(f"- [ ] `{it['path']}`" + (f" - {it['why']}" if it.get("why") else ""))
    return "\n".join(lines) + "\n"


def is_static(items: List[dict]) -> bool:
    return any(it.get("static") for it in items or [])


def is_single(items: List[dict]) -> bool:
    return any(it.get("single") for it in items or [])


def _slug(name: str) -> str:
    return "-".join(re.findall(r"[a-z0-9]+", name.lower()))


def _has_section(name: str, files: List[Path]) -> bool:
    """The one page holds this section: an id for it, or a component of that name that is used."""
    keys = [k for k in _page_keys(name) if k]
    if _norm(name) == "home":
        keys += ["hero", "top"]
    for f in files:
        if f.suffix not in CODE_EXT + (".html",):
            continue
        text = _read(f)
        ids = {_norm(x) for x in re.findall(r"""\bid\s*=\s*\{?\s*["'`]([^"'`]+)["'`]""", text)}
        tags = {_norm(re.sub(r"(?:Section|View)$", "", x)) for x in re.findall(r"<([A-Z]\w*)[\s/>]", text)}
        if any(k in ids or k in tags for k in keys):
            return True
    return False


# ── check ───────────────────────────────────────────────────────────────────────────────────────────────
def project_root(ws) -> Path:
    """The workspace, or the one subfolder that holds the app (an older build scaffolded into nexusflow/)."""
    ws = Path(ws)
    if (ws / "package.json").is_file() or (ws / "index.html").is_file():
        return ws
    subs = [d for d in ws.iterdir() if d.is_dir() and d.name not in SKIP_DIRS and not d.name.startswith(".")
            and (d / "package.json").is_file()] if ws.is_dir() else []
    front = [d for d in subs if (d / "index.html").is_file()]          # client/ + server/: the app is the client
    return subs[0] if len(subs) == 1 else front[0] if len(front) == 1 else ws


def front_root(ws) -> Path:
    """Where index.html and src/ of the browser app are: the project root, or its frontend/ (client/...) folder when
    one package.json at the root serves both halves."""
    root = project_root(ws)
    if (root / "index.html").is_file() or (root / "src").is_dir() and any(
            f.is_file() for f in (root / "src").glob("main.*")) or is_next(root):
        return root
    for n in FRONT_DIRS:
        d = root / n
        if (d / "index.html").is_file() or any(f.is_file() for f in d.glob("vite.config.*")):
            return d
    return root


_IMPORT_RX = re.compile(r"""(?:\bfrom\s*|\bimport\s*\(?\s*|\brequire\(\s*)(['"])((?:\.{1,2}/|@/)[^'"\n]+)\1""")
_RESOLVE = ("", ".jsx", ".tsx", ".js", ".ts", ".mjs", ".cjs", ".json", ".vue", ".svelte", ".css", ".d.ts")


def broken_imports(ws) -> List[str]:
    """Imports of files that do not exist. One of them stops the whole app from building."""
    root = project_root(ws)
    front = front_root(ws)
    out = []
    for f in _source_files(root):
        if f.suffix not in CODE_EXT + (".mjs",) or re.search(r"\.(?:test|spec)\.", f.name):
            continue
        rel = f.relative_to(root).as_posix()
        text = re.sub(r"/\*.*?\*/|^\s*//[^\n]*", "", _read(f), flags=re.S | re.M)
        for _, spec in _IMPORT_RX.findall(text):
            path = spec.split("?")[0].split("#")[0]
            if path.startswith("@/"):
                if not (front / "src").is_dir():
                    continue
                bases = [front / "src" / path[2:], front / path[2:]]
            else:
                bases = [f.parent / path]
            # TypeScript writes './x.js' for x.ts
            tries = [Path(str(b) + e) for b in bases for e in _RESOLVE] + \
                    [b / ("index" + e) for b in bases for e in _RESOLVE[1:]] + \
                    [b.with_suffix(e) for b in bases if b.suffix in (".js", ".jsx") for e in (".ts", ".tsx")]
            if "dist" in Path(path).parts or "node_modules" in Path(path).parts or any(t.is_file() for t in tries):
                continue
            out.append(f"broken import: {rel} imports '{spec}', which does not exist (write that file, or remove the "
                       "import and everything that uses it)")
    return list(dict.fromkeys(out))


def is_next(root) -> bool:
    """A Next.js project: its routes are folders (app/movies/page.tsx), there is no router file."""
    root = Path(root)
    if any((root / f"next.config.{e}").is_file() for e in ("js", "mjs", "ts", "cjs")):
        return True
    return bool(re.search(r'"next"\s*:', _read(root / "package.json")))


def next_pages(root) -> Dict[str, Path]:
    """{'/movies': page file, '/movie/[id]': ...} of the App Router and the Pages Router."""
    root = Path(root)
    out: Dict[str, Path] = {}
    for base in (root / "src" / "app", root / "app", root / "src" / "pages", root / "pages"):
        if not base.is_dir():
            continue
        router = base.name == "app"
        for f in sorted(base.rglob("*")):
            rel = f.relative_to(base)
            if f.suffix not in CODE_EXT or not f.is_file() or (rel.parts[0] == "api"):
                continue
            if router:
                if f.stem != "page":
                    continue
                parts = rel.parts[:-1]
                if any(x.startswith(("@", "_", "(.")) for x in parts):       # slots, private folders, intercepts
                    continue
                parts = [x for x in parts if not x.startswith("(")]          # (group) is not in the address
            else:
                if f.stem.startswith("_") or f.stem in ("404", "500"):
                    continue
                parts = list(rel.parts[:-1]) + ([] if f.stem == "index" else [f.stem])
            out.setdefault("/" + "/".join(parts), f)
    return out


def _next_page(name: str, pages: Dict[str, Path]) -> Optional[Path]:
    keys = _page_keys(name)
    if _norm(name) in ("home", "homepage", "landing", "landingpage") and "/" in pages:
        return pages["/"]
    for k in keys:
        same = {k, k + "s", k[:-1] if k.endswith("s") and len(k) > 3 else k}
        for route, f in pages.items():
            if any(_norm(x) in same for x in route.split("/") if x):
                return f
    return pages.get("/") if "home" in keys else None


def _source_files(root: Path) -> List[Path]:
    out = []
    stack = [root]
    while stack:
        d = stack.pop()
        try:
            entries = list(d.iterdir())
        except OSError:
            continue
        for e in entries:
            if e.is_dir():
                if e.name not in SKIP_DIRS and not e.name.startswith("."):
                    stack.append(e)
            elif e.suffix.lower() in SRC_EXT:
                out.append(e)
    return out


def _read(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def stub_reason(p: Path, page: bool = False) -> str:
    """'' when the file looks real; else why it is a stub."""
    text = _read(p)
    body = re.sub(r"^\s*(import|export \{)[^\n]*\n", "", text, flags=re.M)
    if not body.strip():
        return "empty"
    m = STUB_RX.search(body)
    if m:
        return f'says "{m.group(0)}"'
    limit = MIN_PAGE_BYTES if page else (40 if p.name in CONFIG_NAMES else MIN_FILE_BYTES)
    if len(body.encode("utf-8")) < limit:
        return f"only {len(body.encode('utf-8'))} bytes"
    # a component whose whole output is one element of plain text: <h1>Analytics</h1>
    if p.suffix in (".jsx", ".tsx") and re.search(
            r"return\s*\(?\s*<(\w+)[^>]*>[^<{]*</\1>\s*\)?\s*;?\s*\}?\s*(export default \w+;?\s*)?$", body.strip()):
        return "renders only a title"
    return ""


def _find_file(root: Path, rel: str, files: List[Path]) -> Optional[Path]:
    if "*" in rel:                                   # "server/**/*.test.js": any file of that pattern
        pat = rel.replace("\\", "/").lstrip("/").replace("[", "[[]")            # app/[id]/ is a folder name
        return next((f for p in (pat, "src/" + pat) for f in root.glob(p) if f.is_file()
                     and not any(x in SKIP_DIRS for x in f.relative_to(root).parts)), None)
    exact = root / rel
    if exact.is_file():
        return exact
    # the Planner said .tsx and the coder wrote .jsx (or the folder moved): same stem under the same parent name
    stem, parent = Path(rel).stem.lower(), Path(rel).parent.name.lower()
    same = [f for f in files if f.stem.lower() == stem and (f.suffix in CODE_EXT or f.suffix == Path(rel).suffix)]
    near = [f for f in same if f.parent.name.lower() == parent] or same
    return near[0] if near else None


def _page_keys(name: str) -> List[str]:
    n = _norm(name)
    words = [w for w in re.findall(r"[a-z0-9]+", name.lower()) if w not in ("my", "the", "all")]
    keys = [n, "".join(words)] + ALIASES.get(n, [])
    if len(words) > 1:
        keys.append(words[0])                      # "Kanban Board" -> kanban
    return [k for k in dict.fromkeys(keys) if k]


def _page_file(name: str, files: List[Path]) -> Optional[Path]:
    keys = _page_keys(name)
    # server/routes/orders.js is not the Orders page
    code = [f for f in files if f.suffix in CODE_EXT and not {"server", "backend"} & {p.name for p in f.parents}]
    for k in keys:
        for f in code:
            s = _norm(f.stem)
            if s in (k, k + "page", k + "view", k + "screen") and (f.parent.name.lower() in (
                    "pages", "views", "screens", "routes", "app") or s.endswith(("page", "view", "screen"))):
                return f
    for k in keys:                                 # a page folder: pages/analytics/index.jsx
        for f in code:
            if _norm(f.parent.name) in (k, k + "page") and f.stem.lower() in ("index", "page", _norm(f.parent.name)):
                return f
    return None


def _reachable(page: Path, files: List[Path]) -> bool:
    """Another source file imports or names the page component (a router, the layout, a page switch)."""
    stem = page.stem if page.stem.lower() not in ("index", "page") else page.parent.name
    s = re.escape(stem)
    # an import of its file (static, lazy or a re-export), or the component used as <Stem ...> / element: Stem
    rx = re.compile(r"""(?:from|import\s*\(|require\()\s*['"][^'"]*/""" + s + r"""(?:/index)?(?:\.\w+)?['"]"""
                    r"|<" + s + r"[\s/>]|\b(?:element|component|Component)\s*[:=]\s*\{?\s*<?" + s + r"\b")
    for f in files:
        if f == page or f.suffix not in CODE_EXT:
            continue
        text = _read(f)
        if not rx.search(text):
            continue
        # <Calendar /> may be lucide's icon: a name imported from a package here is not the page
        pkg = re.search(r"import\s*\{[^}]*\b" + s + r"\b[^}]*\}\s*from\s*['\"](?![./])", text)
        if pkg and not re.search(r"""(?:from|import\s*\(|require\()\s*['"][^'"]*/""" + s, text):
            continue
        return True
    return False


def _nothing_built(root: Path) -> bool:
    """Only what Tandem put there itself (.tandem/, images/, ATTRIBUTION.md): the coder wrote no file."""
    for d, dirs, names in os.walk(root):
        dirs[:] = [x for x in dirs if x not in SKIP_DIRS and not x.startswith(".")
                   and not (Path(d) == root and x == "images")]
        if any(n != "ATTRIBUTION.md" for n in names):
            return False
    return True


def tally(ws, items: List[dict], missing: List[str]) -> str:
    """'5 of 6 deliverables present' for the log. The scope line is a rule, not a deliverable, and the sections of
    a one-page site are said to be unchecked instead of counted as present."""
    todo = [it for it in items if it["kind"] != "scope"]
    root = project_root(ws)
    unchecked = 0
    if not (root / "package.json").is_file() and \
            len([f for f in _source_files(root) if f.suffix == ".html"]) == 1:
        unchecked = len([it for it in todo if it["kind"] == "page"])
    total = len(todo) - unchecked
    bad = len([m for m in missing if re.match(r"(missing|unfinished|unreachable|empty) ", m)])
    out = f"{max(0, total - bad)} of {total} deliverables present"
    if unchecked:
        out += f"; {unchecked} page section(s) not checked by name"
    return out + ("; missing: " + "; ".join(missing) if missing else "")


def check(ws, items: List[dict]) -> List[str]:
    if not items:
        return []
    root = project_root(ws)
    files = _source_files(root)
    framework = (root / "package.json").is_file()
    nothing = _nothing_built(root)
    routes = next_pages(root) if framework and is_next(root) else None      # Next.js: the folder is the route
    out = broken_imports(ws)
    for it in items:
        kind = it["kind"]
        if kind == "file":
            f = _find_file(root, it["path"], files)
            if f is None:
                out.append(f"missing file: {it['path']}" + (f" ({it['why']})" if it.get("why") else ""))
                continue
            why = stub_reason(f)
            if why and not (it.get("static") and "coming soon" in why.lower()):     # page copy, not a stub
                out.append(f"unfinished file: {f.relative_to(root).as_posix()} ({why})")
        elif kind == "page":
            if not framework:
                pages_html = [f for f in files if f.suffix == ".html"]
                if nothing or (it.get("static") and not pages_html):
                    out.append(f"missing page/section: {it['name']} (no page was written)")
                    continue
                if len(pages_html) < 2:
                    continue          # a one-page site: nav labels point at sections under other names
                html = " ".join(_read(f) for f in files if f.suffix == ".html").lower()
                keys = _page_keys(it["name"])
                if not any(re.search(r'id=["\']' + k, re.sub(r"-", "", html)) for k in keys) and \
                        not any(_norm(f.stem) in keys for f in files if f.suffix == ".html"):
                    out.append(f"missing page/section: {it['name']} (no section or page for it)")
                continue
            if it.get("single"):
                if not _has_section(it["name"], files):
                    out.append(f"missing page/section: {it['name']} (no section for it on the page)")
                continue
            f = _next_page(it["name"], routes) if routes is not None else _page_file(it["name"], files)
            if f is None and routes is not None:
                out.append(f"missing page: {it['name']} (no route folder with a page file for it, e.g. "
                           f"app/{_slug(it['name'])}/page.tsx)")
                continue
            if f is None:
                out.append(f"missing page: {it['name']} (no pages/{_pascal(it['name'])}.jsx or similar)")
                continue
            rel = f.relative_to(root).as_posix()
            why = stub_reason(f, page=True)
            if why:
                out.append(f"unfinished page: {it['name']} in {rel} ({why})")
            elif routes is None and not _reachable(f, files):
                out.append(f"unreachable page: {it['name']} ({rel} is not imported by the router or layout)")
        elif kind == "dir":
            d = root / it["path"]
            if not d.is_dir() and (Path(ws) / it["path"]).is_dir():      # client/src/... and the app root is client/
                d = Path(ws) / it["path"]
            real = [f for f in _source_files(d) if f.suffix in CODE_EXT + (".css", ".scss")
                    and not stub_reason(f)] if d.is_dir() else []
            # backend/config.js does the job of backend/config/
            real = real or [f for e in CODE_EXT for f in [d.with_suffix(e)] if f.is_file() and not stub_reason(f)]
            if not real:
                out.append(f"empty folder: {it['path']}/ (the request lists it; put its real code there)")
        elif kind == "scope" and framework and routes is None:
            out += _unrequested(root, files, it.get("pages") or [], [x["path"] for x in items if x["kind"] == "file"])
    if framework:
        listed = {Path(it["path"]).as_posix() for it in items if it["kind"] == "dir"}
        out += [m for m in _empty_dirs(root) if m.split(": ", 1)[1].split("/ ")[0].rstrip("/") not in listed]
    return out


def _empty_dirs(root: Path) -> List[str]:
    """Folders under src/ with no source file in them (the coder made them with mkdir and moved on)."""
    src = front_root(root) / "src"
    if not src.is_dir():
        return []
    out = []
    for d in sorted(p for p in src.rglob("*") if p.is_dir() and not any(x in SKIP_DIRS for x in p.parts)):
        if any(f.is_file() for f in d.rglob("*")):
            continue
        rel = d.relative_to(root).as_posix()
        if any(o.split(": ", 1)[1].startswith(rel + "/") for o in out):
            continue
        feature = d.name
        out.append(f"empty folder: {rel}/ (move the {feature} parts out of its page into components here, e.g. "
                   f"{rel}/{_pascal(feature)}Card.jsx, or delete the folder)")
    # keep the outermost empty folder only
    keep = []
    for m in out:
        rel = m.split(": ", 1)[1].split("/ ")[0]
        if not any(rel.startswith(k.split(": ", 1)[1].split("/ ")[0] + "/") for k in keep):
            keep.append(m)
    return keep


def _unrequested(root: Path, files: List[Path], pages: List[str], planned: List[str] = ()) -> List[str]:
    """Routed page files the request never names: the coder invented them. Not a file the plan itself lists, and not
    a part of a requested page (ProductForm, ProductDetail of Products): deleting those took the create form out of
    an inventory app, and the next check then asked for the same files back."""
    wanted = set()
    listed = {_norm(Path(p).stem) for p in planned}
    for p in pages:
        wanted.update(_page_keys(p))
    out = []
    for f in files:
        if f.suffix not in CODE_EXT or f.parent.name.lower() not in ("pages", "views", "screens"):
            continue
        s = _norm(f.stem)
        base = re.sub(r"(page|view|screen)$", "", s)
        if base in ALLOWED_EXTRA or s in ALLOWED_EXTRA or base in wanted or s in wanted or s in listed:
            continue
        stems = {re.sub(r"ies$", "y", w) if w.endswith("ies") else w[:-1] if w.endswith("s") else w for w in wanted}
        if any(len(w) > 3 and w in s for w in stems):
            continue
        if not _reachable(f, files):
            continue
        out.append(f"unrequested page: {f.stem} ({f.relative_to(root).as_posix()}) - the request does not ask for "
                   f"it; delete the file together with its import, its route and every link to it")
    return out


def nothing_written_prompt(items: List[dict], files: List[str], visual: bool = False) -> str:
    """The one retry after a turn that ended without creating or changing any file."""
    lines = ["Tandem checked the workspace: your last turn ended without creating or changing any file, so the task "
             "is not done. Your tools work and their results do arrive (\"Launching skill\" means the skill is "
             "loaded). Do the work now: start with a Write or Edit tool call, not with an explanation or a plan."]
    names = list(dict.fromkeys(list(files) + [it["path"] for it in items or [] if it["kind"] == "file"]))[:30]
    if names:
        lines += ["", "Files to write, one per Write call, each complete:"] + [f"- {n}" for n in names]
    lines += ["", "Follow the task" + (" and the build spec" if items or files else "") + " from the first message."]
    if not visual:
        lines.append("If the task really needs no file change, say why in one sentence and stop.")
    return "\n".join(lines)


_ASK_RX = re.compile(
    r"\b(?:how would you like|would you like me to|do you want|which (?:one |option |way |of these )?(?:do|would|should) (?:you|i)|"
    r"should i\b|shall i\b|want me to|let me know (?:which|how|what|whether|if you(?:'d| would) (?:like|prefer) me to)|"
    r"tell me (?:which|how|what|if|when|whether|to)|(?:before|until) (?:i|you) (?:start|keep|go on|continue|carry on|proceed|confirm|decide)|"
    r"need(?:s)? your (?:call|go-ahead|decision|input|approval|answer)|waiting for (?:you|your)|i(?:'ll| will) wait|"
    r"(?:one|a|quick) (?:scope |quick )?(?:question|check) (?:before|for you)|paused as|stopped,? as you)", re.I)
_OPTION_RX = re.compile(r"^\s*(?:[-*]\s*)?\**\(?(?:[A-D]|[1-4])[.):]?\)?\**\s*[.):\u2013\u2014-]?\s*\S", re.M)


def asks_user(text: str) -> bool:
    """The coder's last message ends by asking the user something, instead of by reporting finished work."""
    text = re.sub(r"```.*?```", "", text or "", flags=re.S).strip()
    if not text:
        return False
    tail = text[-1500:]
    if text.rstrip("*_ )").endswith("?"):
        return True
    asks = [m.end() for m in _ASK_RX.finditer(tail)]
    if not asks:
        return False
    after = tail[asks[-1]:]
    # the question is the end of the message, or only its options and a recommendation follow
    return len(after) < 260 or len(_OPTION_RX.findall(after)) >= 2 or \
        ("?" in tail and len(_OPTION_RX.findall(tail)) >= 2)


def busy_prompt() -> str:
    """After a turn the model service cut off (overloaded, gateway error)."""
    return ("Your last turn was cut off because the model service was busy. It answers again. Nothing was refused and "
            "nobody can answer questions. Continue exactly where you stopped: finish the edit you were making, fix any "
            "error your last build or test showed, then write what is still missing from the spec. Do not start over.")


def is_blocker(problem: str) -> bool:
    """A problem that leaves the user without a working app."""
    return bool(re.match(r"broken import:|build:|server: `npm start` (?:stopped|runs but)|npm install fails", problem)
                or re.search(r"\bcrashed:|shows an error:|renders a blank page|development server does not start", problem))


def go_on_prompt(missing: List[str]) -> str:
    """After a turn that ended with a question."""
    missing = sorted(missing, key=lambda m: not is_blocker(m))
    lines = ["A reply without a tool call ends the build, and the app is not finished. Nobody can answer questions during this build, and the user has already approved the whole task. No tool "
             "call was refused by the user. Take the option you recommend yourself, in full, and continue now with a tool "
             "call. Do not ask again and do not offer options."]
    if missing:
        lines += ["", f"Still missing or unfinished ({len(missing)}):"] + [f"- {m}" for m in missing[:40]]
    lines += ["", "Write new files wherever they are needed, 3-5 related files per reply. Then run the project's tests and "
              "build once if it has them. If everything is already finished, reply with a one-line summary."]
    return "\n".join(lines)


def completion_prompt(missing: List[str], total: int, static: bool = False, single: bool = False) -> str:
    lines = [f"Tandem checked the project against the deliverables checklist: {len(missing)} of {total} are missing "
             "or unfinished. Write each of them now:", ""]
    lines += [f"- {m}" for m in missing]
    if static:
        lines += ["", "Rules for this round:",
                  "- Plain HTML, CSS and JavaScript only: no components, no router, no npm.",
                  "- One Write per file. Every section or page is linked from the navigation.",
                  "- Do not rewrite files that already work and do not re-read whole files."]
        return "\n".join(lines)
    lines += ["", "Rules for this round:",
              "- One Write per file; keep each file under ~250 lines (split a big page into child components).",
              "- This is a one-page site: add each missing section to that page and link it from the navigation; "
              "no page files, no router." if single else
              "- Every page gets its own component, a route, and a link in the navigation.",
              "- Do not rewrite files that already work, do not restart the project, do not re-read whole files.",
              "- When you delete or rename a file, change every import, route and link that uses it in the same reply.",
              "- When all are written, run the project's build (npm run build) and repeat until it passes."]
    return "\n".join(lines)


def summary(missing: List[str], limit: int = 6) -> str:
    names = []
    for m in missing[:limit]:
        names.append(re.sub(r"^(missing|unfinished|unreachable|empty|unrequested) (page/section|page|file|folder): ", "", m)
                     .split(" (")[0])
    return ", ".join(names) + (f" and {len(missing) - limit} more" if len(missing) > limit else "")


EXTRA_ROUNDS = 3        # more rounds for an app that does not build, start or open


def should_continue(missing: List[str], done: int, prev: Optional[int], max_rounds: int, before=()) -> bool:
    """Another completion round? Only while something is missing, rounds are left, and the last round got closer
    (a round that fixed nothing would only repeat itself). before: the problems of the round before; new problems in
    place of old ones are progress too. An app that does not build or open gets EXTRA_ROUNDS more: a build once
    ended with one missing import because fixing five things had uncovered five others."""
    if not missing or max_rounds <= 0:
        return False
    if any(map(is_blocker, missing)):
        return done < max_rounds + EXTRA_ROUNDS
    fixed = bool(set(before) - set(missing))
    return done < max_rounds and (prev is None or len(missing) < prev or fixed)


def app_round_prompt(missing: List[str], routes: List[str], style: List[str], total: int,
                     server: List[str] = ()) -> str:
    """One message with everything Tandem measured on the app, most important first."""
    crash = [r for r in routes if re.search(r"crashed|blank page|build error|did not load", r)]
    other_routes = [r for r in routes if r not in crash]
    remove = [m for m in missing if m.startswith("unrequested page")]
    empty = [m for m in missing if m.startswith("empty folder")]
    broken = [m for m in [*missing, *server] if is_blocker(m)]
    server = [s for s in server if s not in broken]
    todo = [m for m in missing if m not in remove and m not in empty and m not in broken]
    n = len(missing) + len(routes) + len(style) + len(server)
    parts = [f"Tandem checked the running app and the deliverables checklist ({total} items). {n} problem(s) to fix "
             "now, in this order:"]

    def sec(title, rows):
        if rows:
            parts.append("")
            parts.append(f"{title}:")
            parts.extend(f"- {r}" for r in rows)
    sec("The app does not build or start (fix this first, then run `npm run build` again until it passes)", broken)
    sec("1. Crashes (fix first: the page shows nothing until these are gone)", crash)
    sec("Backend, security and hosting (as important as crashes)", server)
    sec("2. Missing or unfinished", todo)
    sec("3. Remove (the request does not ask for these)", remove)
    sec("4. Empty folders (fill them by moving the feature's parts out of its page, or delete them)", empty)
    sec("5. Layout in the browser", other_routes)
    sec("6. Design consistency (use src/styles/tandem-ui.css classes and var(--...) tokens)", style)
    parts += ["", "Rules for this round:",
              "- Fix exactly these; do not rewrite files that already work and do not add pages, routes or nav items.",
              "- A crash with a file:line: open only that part of the file (Read with offset/limit) and fix it.",
              "- One Write/Edit per file; keep files under ~250 lines.",
              "- When you delete or rename a file, change every import, route and link that uses it in the same reply.",
              "- Do not start a dev server (Tandem does that); run `npm run build` at the end and repeat until it "
              "passes. Do not stop before that: a reply without a tool call ends the round."]
    return "\n".join(parts)
