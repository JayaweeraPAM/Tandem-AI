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
MIN_PAGE_BYTES = 250
MIN_FILE_BYTES = 120
# words a nav item may use for a page whose file has another common name
ALIASES = {"overview": ["dashboard", "home", "overview"], "home": ["home", "dashboard", "landing"],
           "dashboard": ["dashboard", "overview", "home"]}
_NOT_PAGES = {"logout", "log out", "sign out", "signout", "login", "sign in", "help", "docs", "github", "search"}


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


def _dirs_from_goal(goal: str) -> List[str]:
    """'src/components/', 'src/hooks/' listed by the user -> folders that must hold real code."""
    found = re.findall(r"\b(src/[A-Za-z0-9_-]+)/", goal or "")
    return list(dict.fromkeys(found))


def manifest(ui, goal: str = "", kit: bool = False, plan=None) -> List[dict]:
    items: List[dict] = []
    seen = set()

    def add(kind, name, path="", why=""):
        key = (kind, _norm(path or name))
        if key in seen or not _norm(name):
            return
        seen.add(key)
        items.append({"kind": kind, "name": name, "path": path, "why": why})

    # 1. the Planner's file map: every file it planned (a kit build writes index/styles/script only, so its map
    #    of other files is not a contract)
    if not kit:
        for r in getattr(ui, "file_map", None) or []:
            p = str(r.get("path") or "").strip().lstrip("./")
            if p and not p.endswith("/"):
                add("file", Path(p).name, p, str(r.get("role") or "")[:100])
    # 2. pages: the navigation the Planner wrote, plus pages named in the plan and the acceptance checks
    content = getattr(ui, "site_content", None)
    nav = content.get("nav") if isinstance(content, dict) else None
    for n in nav or []:
        label = n.get("label") if isinstance(n, dict) else n
        if isinstance(label, str) and label.strip() and label.strip().lower() not in _NOT_PAGES:
            add("page", label.strip(), "", "in the navigation")
    plan = plan if plan is not None else getattr(ui, "plan", None)
    texts = [getattr(s, "title", "") for s in (getattr(plan, "steps", None) or [])]
    texts.append(str(getattr(ui, "acceptance_text", "") or ""))
    for t in texts:
        for name in _page_names_from_text(t):
            add("page", name, "", "named in the plan")
    # 3. folders the user asked for by name
    for d in _dirs_from_goal(goal):
        add("dir", d, d, "listed in the request")
    return items


def markdown(items: List[dict]) -> str:
    if not items:
        return ""
    lines = ["## Deliverables checklist (Tandem checks every line after you finish)",
             "Work down this list. Do not finish while a line is missing, a stub, or (pages) not reachable from the "
             "app's navigation/router. One component per file, each under ~250 lines.", ""]
    for it in items:
        if it["kind"] == "page":
            lines.append(f"- [ ] page **{it['name']}** - its own component (e.g. pages/{_pascal(it['name'])}"
                         f".jsx), routed and linked from the navigation")
        elif it["kind"] == "dir":
            lines.append(f"- [ ] folder `{it['path']}/` with real code in it")
        else:
            lines.append(f"- [ ] `{it['path']}`" + (f" - {it['why']}" if it.get("why") else ""))
    return "\n".join(lines) + "\n"


# ── check ───────────────────────────────────────────────────────────────────────────────────────────────
def project_root(ws) -> Path:
    """The workspace, or the one subfolder that holds the app (an older build scaffolded into nexusflow/)."""
    ws = Path(ws)
    if (ws / "package.json").is_file() or (ws / "index.html").is_file():
        return ws
    subs = [d for d in ws.iterdir() if d.is_dir() and d.name not in SKIP_DIRS and not d.name.startswith(".")
            and (d / "package.json").is_file()] if ws.is_dir() else []
    return subs[0] if len(subs) == 1 else ws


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
    code = [f for f in files if f.suffix in CODE_EXT]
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


def check(ws, items: List[dict]) -> List[str]:
    if not items:
        return []
    root = project_root(ws)
    files = _source_files(root)
    framework = (root / "package.json").is_file()
    out = []
    for it in items:
        kind = it["kind"]
        if kind == "file":
            f = _find_file(root, it["path"], files)
            if f is None:
                out.append(f"missing file: {it['path']}" + (f" ({it['why']})" if it.get("why") else ""))
                continue
            why = stub_reason(f)
            if why:
                out.append(f"unfinished file: {f.relative_to(root).as_posix()} ({why})")
        elif kind == "page":
            if not framework:
                pages_html = [f for f in files if f.suffix == ".html"]
                if len(pages_html) < 2:
                    continue          # a one-page site: nav labels point at sections under other names
                html = " ".join(_read(f) for f in files if f.suffix == ".html").lower()
                keys = _page_keys(it["name"])
                if not any(re.search(r'id=["\']' + k, re.sub(r"-", "", html)) for k in keys) and \
                        not any(_norm(f.stem) in keys for f in files if f.suffix == ".html"):
                    out.append(f"missing page/section: {it['name']} (no section or page for it)")
                continue
            f = _page_file(it["name"], files)
            if f is None:
                out.append(f"missing page: {it['name']} (no pages/{_pascal(it['name'])}.jsx or similar)")
                continue
            rel = f.relative_to(root).as_posix()
            why = stub_reason(f, page=True)
            if why:
                out.append(f"unfinished page: {it['name']} in {rel} ({why})")
            elif not _reachable(f, files):
                out.append(f"unreachable page: {it['name']} ({rel} is not imported by the router or layout)")
        elif kind == "dir":
            d = root / it["path"]
            real = [f for f in files if d in f.parents and f.suffix in CODE_EXT + (".css", ".scss")
                    and not stub_reason(f)]
            if not real:
                out.append(f"empty folder: {it['path']}/ (the request lists it; put its real code there)")
    return out


def completion_prompt(missing: List[str], total: int) -> str:
    lines = [f"Tandem checked the project against the deliverables checklist: {len(missing)} of {total} are missing "
             "or unfinished. Write each of them now:", ""]
    lines += [f"- {m}" for m in missing]
    lines += ["", "Rules for this round:",
              "- One Write per file; keep each file under ~250 lines (split a big page into child components).",
              "- Every page gets its own component, a route, and a link in the navigation.",
              "- Do not rewrite files that already work, do not restart the project, do not re-read whole files.",
              "- When all are written, run the project's build once (npm run build) and fix any error it reports."]
    return "\n".join(lines)


def summary(missing: List[str], limit: int = 6) -> str:
    names = []
    for m in missing[:limit]:
        names.append(re.sub(r"^(missing|unfinished|unreachable|empty) (page/section|page|file|folder): ", "", m)
                     .split(" (")[0])
    return ", ".join(names) + (f" and {len(missing) - limit} more" if len(missing) > limit else "")


def should_continue(missing: List[str], done: int, prev: Optional[int], max_rounds: int) -> bool:
    """Another completion round? Only while something is missing, rounds are left, and the last round got closer
    (a round that fixed nothing would only repeat itself)."""
    return bool(missing) and done < max_rounds and (prev is None or len(missing) < prev)
