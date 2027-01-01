"""Open every route of a React/Vite build in a real browser, and check the code for design drift.

Static checks pass a NexusFlow build whose My Tasks and Team pages crash the moment they render: every import was
valid, the bug was `undefined.filter` at runtime. So after the coder, Tandem starts the project's own Vite dev
server (readable stack traces, no build step), visits each route at desktop and phone width and reports:

  crash      a pageerror / console.error, with the source file and line from the dev server's URLs
  compile    Vite's error overlay is on the page
  blank      #root holds almost no text
  layout     sideways overflow, and verifier_extra's checks (broken images, text over photos, clipping, gaps)

style_findings() flags the drift that makes pages look like different products: hardcoded colours and walls of
inline style={{...}} instead of the UI base classes (webkit/app-ui.css).

  check_routes(ws) -> {"skipped": str, "findings": [str], "routes": [str], "rows": [...], "shots": [(label, png)]}
  style_findings(ws) -> [str]
"""
from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Dict, List, Optional

from .completeness import CODE_EXT, SKIP_DIRS, _source_files, front_root, is_next, next_pages, project_root

MAX_ROUTES = 20
BLANK_CHARS = 30
UI_BASE = "tandem-ui.css"


# ── routes ──────────────────────────────────────────────────────────────────────────────────────────────
def _read(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def find_routes(root) -> List[str]:
    """Paths the app can show: <Route path>, { path: '...' } route objects and nav links to="/...".
    Relative child paths hang off "/"; catch-alls and :params are skipped."""
    root = Path(root)
    if is_next(root):                       # /movie/[id] is opened later, through the first link that matches it
        pages = [r for r in next_pages(root) if "[" not in r]
        return (["/"] + sorted(r for r in pages if r != "/"))[:MAX_ROUTES]
    found: List[str] = ["/"]
    for f in _source_files(root):
        if f.suffix not in CODE_EXT or f.relative_to(root).parts[0] in ("server", "backend", "api"):
            continue
        text = _read(f)
        if "path" not in text and "to=" not in text and "to:" not in text:
            continue
        cands = re.findall(r"<Route\b[^>]*?\bpath\s*=\s*[\"']([^\"']*)[\"']", text)
        if re.search(r"createBrowserRouter|createHashRouter|useRoutes|RouterProvider|routes\s*=", text):
            cands += re.findall(r"\bpath\s*:\s*[\"']([^\"']*)[\"']", text)
        cands += re.findall(r"<(?:NavLink|Link)\b[^>]*?\bto\s*=\s*[\"'](/[^\"']*)[\"']", text)
        cands += re.findall(r"\b(?:to|path|href)\s*:\s*[\"'](/[^\"'#?]*)[\"']", text)   # nav item arrays
        for c in cands:
            c = c.strip()
            if not c or "*" in c or ":" in c or c.startswith(("http", "//", "#", "mailto")):
                continue
            c = "/" + c.strip("/")
            if c not in found:
                found.append(c)
    return found[:MAX_ROUTES]


def _dynamic_routes(root: Path) -> Dict[str, "re.Pattern"]:
    """{'/movie/[id]': pattern of a real address} for a Next.js project."""
    if not is_next(root):
        return {}
    out = {}
    for r in next_pages(root):
        if "[" not in r:
            continue
        rx = "".join("(?:/.+)?" if s.startswith("[[...") else "/.+" if s.startswith("[...") else
                     "/[^/]+" if s.startswith("[") else "/" + re.escape(s) for s in r.split("/") if s)
        out[r] = re.compile(rx + "$")
    return out


# ── dev server ──────────────────────────────────────────────────────────────────────────────────────────
def _vite_bin(root: Path, tool: str = "vite") -> Optional[Path]:
    b = root / "node_modules" / ".bin"
    for name in ((tool + ".cmd", tool) if os.name == "nt" else (tool,)):
        if (b / name).is_file():
            return b / name
    return None


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _kill_tree(proc) -> None:
    if proc is None or proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True, timeout=15)
        else:
            proc.terminate()
            proc.wait(5)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def _start_next(root: Path, timeout: float = 120.0):
    """`next dev` for a Next.js project (its first page is compiled on request, so it gets longer)."""
    exe = _vite_bin(root, "next")
    if exe is None:
        return None, "no node_modules/.bin/next (the dependencies are not installed)"
    import tempfile
    flags = subprocess.CREATE_NEW_PROCESS_GROUP | getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    port = _free_port()
    with tempfile.TemporaryFile() as errf:
        try:
            proc = subprocess.Popen([str(exe), "dev", "-H", "127.0.0.1", "-p", str(port)], cwd=str(root),
                                    stdout=errf, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                    creationflags=flags, shell=False, env={**os.environ, "NEXT_TELEMETRY_DISABLED": "1"})
        except OSError as e:
            return None, f"could not start next: {e}"
        url = f"http://127.0.0.1:{port}"
        res = _wait_up(proc, url, timeout, "next", 30)
        if res is True:
            return proc, url
        _kill_tree(proc)
        errf.seek(0)
        err = re.sub(r"\x1b\[[0-9;]*m", "", errf.read().decode("utf-8", "replace"))
    line = next((l.strip() for l in err.splitlines() if re.search(r"(?i)error|another", l)), err.strip()[-200:])
    return None, f"{res}: {line[:200]}" if line else str(res)


def _vite_setup(root: Path):
    """(vite, folder to run it in, extra arguments): the way the project's own scripts start it. Vite run at the root
    of an app that lives in frontend/ answers 404 on every address, and no page was ever opened."""
    front = front_root(root)
    cwd, args = root, []
    if front != root and not any(f.is_file() for f in root.glob("vite.config.*")):
        try:
            scripts = json.loads(_read(root / "package.json")).get("scripts") or {}
        except (ValueError, AttributeError):
            scripts = {}
        m = next((m for k in ("dev", "client", "dev:client", "build") for m in [re.search(
            r"\bvite\b[^&|;]*?(?:--config|-c)[= ]+[\"']?([\w./\\-]+)", str(scripts.get(k) or ""))] if m), None)
        if m and (root / m.group(1)).is_file():
            args = ["--config", m.group(1)]
        else:
            cwd = front
    return _vite_bin(cwd) or _vite_bin(root), cwd, args


def start_dev_server(root: Path, timeout: float = 60.0):
    """(process, base_url) or (None, reason)."""
    if is_next(root):
        return _start_next(root)
    vite, cwd, args = _vite_setup(Path(root))
    if vite is None:
        return None, "no node_modules/.bin/vite (the dependencies are not installed, or this is not a Vite app)"
    import tempfile
    flags = subprocess.CREATE_NEW_PROCESS_GROUP | getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    extra: List[str] = []
    for attempt in range(2):
        port = _free_port()
        errf = tempfile.TemporaryFile()
        try:
            proc = subprocess.Popen([str(vite), "--host", "127.0.0.1", "--port", str(port), "--strictPort"] + args + extra,
                                    cwd=str(cwd), stdout=subprocess.DEVNULL, stderr=errf,
                                    stdin=subprocess.DEVNULL, creationflags=flags, shell=False)
        except OSError as e:
            return None, f"could not start vite: {e}"
        url = f"http://127.0.0.1:{port}"
        res = _wait_up(proc, url, timeout)
        if res is True:
            return proc, url
        errf.seek(0)
        err = re.sub(r"\x1b\[[0-9;]*m", "", errf.read().decode("utf-8", "replace"))
        errf.close()
        _kill_tree(proc)
        # Vite 7 refuses a second dev server for one project: the coder left its own running
        if "--bypass-lock" in err and not extra:
            m = re.search(r"Found another Vite dev process[^\n]*", err)
            start_dev_server.left_running = m.group(0) if m else "another Vite dev server"
            extra = ["--bypass-lock"]
            continue
        line = next((l.strip() for l in err.splitlines() if l.strip() and "error" in l.lower()), err.strip()[:200])
        return None, f"{res}: {line[:200]}" if line else str(res)
    return None, "vite could not start"


start_dev_server.left_running = ""


def _wait_up(proc, url: str, timeout: float, tool: str = "vite", per_try: float = 3):
    """True once the server answers; else why not."""
    t0, missing = time.time(), 0.0
    while time.time() - t0 < timeout:
        if missing and time.time() - missing > 8:
            return f"{tool} answers 404 on / (it does not find index.html: check `root` in its config)"
        if proc.poll() is not None:
            return f"{tool} exited with code {proc.returncode}"
        try:
            with urllib.request.urlopen(url + "/", timeout=per_try) as r:
                if r.status == 200:
                    return True
        except urllib.error.HTTPError as e:
            if e.code == 404:
                missing = missing or time.time()
            if tool == "next":              # it is up and its first page fails: the browser check says why
                return True
            time.sleep(0.5)
        except Exception:
            time.sleep(0.5)
    return f"{tool} did not answer within {int(timeout)} s"


# ── browser ─────────────────────────────────────────────────────────────────────────────────────────────
def _source_ref(stack: str, base: str, root: Optional[Path] = None, message: str = "") -> str:
    """The first frame in the project's own src/ ('src/pages/Team.jsx:20'), from a dev-server stack. Vite serves
    transformed code, so a line past the end of the source file is replaced by the first source line that uses
    the name the error is about ('useState is not defined' -> the line that calls useState)."""
    host = re.escape(base.split("//", 1)[-1])
    m = re.search(host + r"/((?:src)/[^\s?:)]+)(?:\?[^\s:)]*)?:(\d+)(?::\d+)?", stack or "")
    if not m:
        return ""
    rel, line = m.group(1), int(m.group(2))
    if root is not None:
        front = front_root(root)
        lines = _read(front / rel).splitlines()
        if front != Path(root) and lines:
            rel = (front / rel).relative_to(root).as_posix()
        if lines and line > len(lines):
            name = re.match(r"(?:ReferenceError: )?([A-Za-z_$][\w$]*) is not defined", message or "")
            hit = 0
            if name:
                rx = re.compile(r"\b" + re.escape(name.group(1)) + r"\b")
                hit = next((i for i, l in enumerate(lines, 1)
                            if rx.search(l) and not l.lstrip().startswith(("import", "//"))), 0)
            return f"{rel}:{hit}" if hit else rel
    return f"{rel}:{line}"


JS_STATE = """() => {
  const overlay = document.querySelector('vite-error-overlay');
  let overlayText = '';
  if (overlay) {
    const r = overlay.shadowRoot;
    overlayText = ((r && (r.querySelector('.message') || r.querySelector('pre'))) || overlay).textContent || 'error';
  }
  for (const p of document.querySelectorAll('nextjs-portal')) {
    const d = p.shadowRoot && p.shadowRoot.querySelector('[data-nextjs-dialog]');
    if (d) overlayText = ((d.querySelector('#nextjs__container_errors_desc') || d).textContent || 'error');
  }
  const root = document.querySelector('#root') || document.body;
  return {links: [...document.querySelectorAll('a[href^="/"]')].map(a => a.getAttribute('href').split(/[?#]/)[0]),
          overlay: overlayText.trim().slice(0, 300), text: (root.innerText || '').trim().length,
          sw: document.documentElement.scrollWidth, iw: innerWidth};
}"""


def _slug(route: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", route.lower()).strip("-") or "home"


def image_prefix(ws) -> str:
    """The address of Tandem's photos in the browser: '/images/', or '/' when the Vite config serves the images
    folder itself as its public folder."""
    front = front_root(ws)
    for f in front.glob("vite.config.*"):
        m = re.search(r"publicDir\s*:[^\n]*?['\"]([^'\"\n]+)['\"]", _read(f))
        if m and m.group(1).rstrip("/").split("/")[-1] == "images":
            return "/"
    return "/images/"


def public_images(ws) -> int:
    """Tandem's photos live in images/, and Vite's build copies only public/ (Next.js serves nothing else at all): <img src="/images/x.jpg"> works in
    development and is missing on the host. Moves them to public/images/ (same address); copies them instead when
    code imports them by relative path. Returns how many."""
    root = front_root(ws)
    src = root / "images"
    if not src.is_dir():
        src = project_root(ws) / "images"
    if not src.is_dir():                    # the app was made in a subfolder; the photos are beside it
        src = Path(ws) / "images"
    if image_prefix(ws) == "/":             # served from where they are
        return 0
    if not src.is_dir() or not (is_next(root) or any((root / f"vite.config.{e}").is_file() for e in ("js", "ts", "mjs"))
                               or root != project_root(ws)):
        return 0
    rel_ref = re.compile(r"""["'(]\.{1,2}/[^"')]*images/""")
    keep = any(rel_ref.search(_read(f)) for f in _source_files(root))
    keep = keep or bool(re.search(r"""["'](?:\./)?images/""", _read(root / "index.html")))
    n = 0
    for f in [p for p in src.rglob("*") if p.is_file()]:
        to = root / "public" / "images" / f.relative_to(src)
        if keep and to.is_file():
            continue
        to.parent.mkdir(parents=True, exist_ok=True)
        (shutil.copy2 if keep else shutil.move)(str(f), str(to))
        n += 1
    if not keep and not any(p.is_file() for p in src.rglob("*")):
        shutil.rmtree(src, ignore_errors=True)
    return n


_GUEST_ROUTE = re.compile(r"sign-?_?(?:in|up)|log-?_?in|regist|create-?account|forgot|reset", re.I)
_SIGNUP_ROUTE = re.compile(r"sign-?_?up|regist|create-?account", re.I)


def _sign_up(browser, url: str, api: str, routes: List[str]) -> Optional[dict]:
    """Makes a test account through the app's own sign-up page; the browser state of the signed-in user, or None.
    Without it every page behind the sign-in was only ever checked as a redirect to the sign-in form."""
    path = next((r for r in routes if _SIGNUP_ROUTE.search(r)), "")
    if not path:
        return None
    ctx = browser.new_context(viewport={"width": 1440, "height": 900})
    try:
        page = ctx.new_page()
        page.route(re.compile(re.escape(url) + r"/api/"), lambda r: r.continue_(url=api + r.request.url[len(url):]))
        page.goto(url + path, wait_until="load", timeout=20000)
        page.wait_for_timeout(800)
        for box in page.locator("form input:visible").all():
            kind, name = (box.get_attribute("type") or "text").lower(), " ".join(
                box.get_attribute(a) or "" for a in ("name", "id", "placeholder", "autocomplete")).lower()
            if kind in ("checkbox", "radio"):
                box.check(force=True)
            elif kind == "email" or "email" in name:
                box.fill("check@tandem-check.test")
            elif kind == "password" or "password" in name:
                box.fill("Tandem-check-2468!")
            elif kind in ("text", "search"):
                box.fill("tandemcheck" if "user" in name else "Tandem Check")
            elif kind == "tel":
                box.fill("5550100200")
        button = page.locator("form button[type=submit]:visible, form input[type=submit]:visible")
        (button if button.count() else page.locator("form button:visible")).last.click()
        for _ in range(20):
            page.wait_for_timeout(500)
            if not _GUEST_ROUTE.search(urllib.parse.urlsplit(page.url).path):
                page.wait_for_timeout(800)
                return ctx.storage_state()
    except Exception:
        pass
    finally:
        ctx.close()
    return None


def check_routes(ws, widths=(1440, 375), log=lambda s: None, extra: bool = True, api: str = "",
                 sign_up: bool = False) -> Dict:
    """api: the address of the project's running backend; the pages' /api requests go there. sign_up: that backend
    uses a throw-away database, so a test account may be made there to open the pages behind the sign-in."""
    out: Dict = {"signed_in": False, "skipped": "", "findings": [], "routes": [], "rows": [], "shots": [], "ok_routes": 0}
    root = project_root(ws)
    if not (root / "package.json").is_file():
        out["skipped"] = "not a package.json project"
        return out
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        out["skipped"] = "Playwright is not installed"
        return out
    routes = find_routes(root)
    out["routes"] = routes
    start_dev_server.left_running = ""
    proc, url = start_dev_server(root)
    if proc is None:
        out["skipped"] = url
        return out
    events: List[tuple] = []            # (kind, route, width, text) - grouped across routes at the end
    if start_dev_server.left_running:
        events.append(("server", "", 0, f"a dev server was left running ({start_dev_server.left_running}); stop "
                                         f"every server you start before you finish"))
    bad_routes = set()
    dynamic = _dynamic_routes(root)
    tool = "Next.js" if is_next(root) else "Vite"
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                session = _sign_up(browser, url, api, routes) if api and sign_up else None
                out["signed_in"] = bool(session)
                for route in routes:
                    for w in widths:
                        h = 900 if w >= 1024 else 812
                        guest = not session or bool(_GUEST_ROUTE.search(route))
                        page = browser.new_page(viewport={"width": w, "height": h},
                                                storage_state=None if guest else session)
                        errs: List[tuple] = []
                        if api:
                            page.route(re.compile(re.escape(url) + r"/api/"),
                                       lambda r: r.continue_(url=api + r.request.url[len(url):]))
                        page.on("pageerror", lambda e, errs=errs: errs.append(
                            ("crash", str(getattr(e, "message", e)), getattr(e, "stack", "") or "")))
                        page.on("console", lambda m, errs=errs: errs.append(("console", m.text, ""))
                                if m.type == "error" else None)
                        page.on("response", lambda r, errs=errs: errs.append(("http", f"{r.status} {r.url}", ""))
                                if r.status >= 400 else None)
                        try:
                            page.goto(url + route, wait_until="load", timeout=20000)
                            try:
                                page.wait_for_load_state("networkidle", timeout=8000)
                            except Exception:
                                pass
                            page.wait_for_timeout(400)
                            st = page.evaluate(JS_STATE)
                        except Exception as e:
                            events.append(("load", route, w, f"did not load ({type(e).__name__}: {str(e)[:120]})"))
                            bad_routes.add(route)
                            page.close()
                            continue
                        crashed = False
                        for pat in [k for k, rx in dynamic.items() if len(routes) < MAX_ROUTES]:
                            hit = next((x for x in st.get("links") or [] if dynamic[pat].match(x)), "")
                            if hit:                         # one real address of /movie/[id]
                                del dynamic[pat]
                                if hit not in routes:
                                    routes.append(hit)
                        for kind, msg, stack in errs:
                            first = msg.splitlines()[0] if msg else ""
                            if kind == "http":
                                status, u = (first.split(" ", 1) + [""])[:2]
                                path = "/" + u.split("//", 1)[-1].split("/", 1)[-1].split("?")[0]
                                if path == route:
                                    events.append(("crash", route, w, f"does not open: the server answers HTTP {status}"))
                                    crashed = True
                                    continue
                                if path == "/_next/image":              # next/image: name the picture itself
                                    pic = urllib.parse.parse_qs(urllib.parse.urlsplit(u).query).get("url", [path])[0]
                                    events.append(("http", "", 0, f"the image {pic[:120]} does not load (HTTP {status})"))
                                    continue
                                if path.startswith("/api/"):
                                    # signed out (401), no database yet (503): normal here, the page must cope
                                    if api and status in ("404", "500"):
                                        events.append(("api", route, w, f"calls {path}, and the server answers {status}" + (
                                            " (no such route: the page and the server disagree on the address)"
                                            if status == "404" else " (an error in the route's code)")))
                                    continue
                                if not re.search(r"favicon|\.map$|/@vite/|__vite", path):
                                    events.append(("http", "", 0, f"{path} returns HTTP {status} (a file the app "
                                                                  f"links to does not exist)"))
                                continue
                            if kind == "console" and (re.search(r"Failed to load resource|Download the React DevTools|"
                                                                r"\[vite\]|sourcemap|favicon", first, re.I)):
                                continue
                            if kind == "console" and not re.search(r"Uncaught|is not defined|is not a function|"
                                                                   r"Cannot read|undefined|The above error", first):
                                events.append(("warning", route, w, "React warning: " + _react_text(msg)))
                                continue
                            ref = _source_ref(stack or msg, url, root, first)
                            events.append(("crash", route, w, f"crashed: {first[:200]}" + (f" at {ref}" if ref else "")))
                            crashed = True
                        if st.get("overlay"):
                            events.append(("crash", route, w, f"{tool} shows an error: {st['overlay']}"))
                            crashed = True
                        if st.get("text", 0) < BLANK_CHARS and not crashed:
                            events.append(("blank", route, w, "renders a blank page (#root has almost no text)"))
                            crashed = True
                        if st.get("sw", 0) > st.get("iw", 0) + 1:
                            events.append(("layout", route, w, f"at {w}px the page is {st['sw']}px wide "
                                                               f"(sideways scroll)"))
                        if extra and not crashed:
                            try:
                                import verifier_extra
                                for r in verifier_extra.check(page, w):
                                    out["rows"].append(r)
                                    if not r.ok and not getattr(r, "advisory", False):
                                        events.append(("layout", route, w, f"at {w}px {r.check}: {r.detail}"))
                            except Exception as e:
                                log(f"route checks skipped for {route}: {type(e).__name__}")
                        if crashed:
                            bad_routes.add(route)
                        if w == max(widths):
                            try:
                                out["shots"].append((f"route-{_slug(route)}",
                                                     page.screenshot(full_page=True, timeout=15000)))
                            except Exception:
                                pass
                        page.close()
            finally:
                browser.close()
    finally:
        _kill_tree(proc)
    out["findings"] = _group(events, len(routes))
    out["ok_routes"] = len([r for r in routes if r not in bad_routes])
    return out


ORDER = {"crash": 0, "load": 0, "api": 1, "blank": 1, "server": 2, "http": 3, "layout": 4, "warning": 5}


def _react_text(msg: str) -> str:
    """React's console warnings carry %s placeholders; keep the readable sentence."""
    first = re.sub(r"%[sdo]", "...", (msg or "").splitlines()[0])
    return re.sub(r"\s+", " ", first)[:180]


def _group(events: List[tuple], n_routes: int) -> List[str]:
    """One line per problem, naming every route it shows on ('on all 9 routes' when it is the layout itself)."""
    groups: Dict[tuple, List[str]] = {}
    for kind, route, w, text in events:
        groups.setdefault((kind, text), [])
        if route and route not in groups[(kind, text)]:
            groups[(kind, text)].append(route)
    out = []
    for (kind, text), routes in sorted(groups.items(), key=lambda kv: ORDER.get(kv[0][0], 9)):
        if not routes:
            out.append(text)
        elif len(routes) == 1:
            out.append(f"route {routes[0]} {text}")
        elif len(routes) >= max(3, n_routes - 1):
            out.append(f"every route ({len(routes)} of {n_routes}) {text} - fix it once in the shared layout/CSS")
        else:
            out.append(f"routes {', '.join(routes)} {text}")
    return out


# ── design drift ────────────────────────────────────────────────────────────────────────────────────────
_COLOR_RX = re.compile(r"#[0-9a-fA-F]{6}\b|#[0-9a-fA-F]{3}\b|\brgba?\(\s*\d+\s*,\s*\d+\s*,\s*\d+")


#: pages with a layout of their own: a landing page or a sign-in card inside the app's page frame looks broken
_OWN_LAYOUT = re.compile(r"landing|marketing|welcome|sign-?(?:in|up)|log-?in|register|auth|password|not-?found|404|error", re.I)


def style_findings(ws) -> List[str]:
    root, base = front_root(ws), project_root(ws)
    out = []
    for f in _source_files(root):
        rel = f.relative_to(base).as_posix()
        if root / "src" not in f.parents or f.name == UI_BASE:
            continue
        text = _read(f)
        if f.suffix in (".css", ".scss"):
            body = re.sub(r":root[^{]*\{[^}]*\}|\[data-theme[^{]*\{[^}]*\}", "", text)   # token blocks are fine
            body = re.sub(r"/\*.*?\*/", "", body, flags=re.S)
        elif f.suffix in (".jsx", ".tsx"):
            body = re.sub(r"//[^\n]*|/\*.*?\*/", "", text, flags=re.S)
        else:
            continue
        colors = _COLOR_RX.findall(body)
        if len(colors) > 3:
            top: Dict[str, int] = {}
            for c in colors:
                top[c.lower()] = top.get(c.lower(), 0) + 1
            common = ", ".join(f"{c} x{n}" for c, n in sorted(top.items(), key=lambda x: -x[1])[:4])
            out.append(f"design: {rel} hardcodes {len(colors)} colours ({common}); use the var(--...) tokens of "
                       f"src/styles/{UI_BASE} so every page shares one palette")
        if f.suffix in (".jsx", ".tsx"):
            n_inline = len(re.findall(r"style=\{\{", body))
            if n_inline > 8:
                out.append(f"design: {rel} has {n_inline} inline style={{{{...}}}} objects; use the UI base classes "
                           f"(.card, .btn, .page-header, .grid-3...) and keep inline styles for dynamic values only")
            if f.parent.name.lower() in ("pages", "views", "screens") and not _OWN_LAYOUT.search(f.stem) and 'className="page' not in body \
                    and "className='page" not in body and "className={`page" not in body:
                out.append(f"design: {rel} does not use the page frame; wrap it in <div className=\"page\"> with a "
                           f"<header className=\"page-header\"> like the other pages")
    return out
