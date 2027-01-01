"""Tandem's base kit for plain HTML/CSS/JS web builds.

The local coder used to write every layout rule from prose, so each build looked different and the CSS alone took
~6k output tokens. Now Tandem copies a tested stylesheet + script into the workspace (with the design tokens on
top) and the coder only writes index.html from the kit's classes, plus a small styles.css for brand touches.
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import List, Optional

HERE = Path(__file__).resolve().parent
CSS_NAME = "tandem-base.css"
JS_NAME = "tandem-base.js"
# While the build runs the kit lives in Tandem's own hidden folder, never next to the project's files; when the
# build is done merge() folds it into styles.css / script.js and removes it.
KIT_DIR = ".tandem/kit"
CSS_HREF = f"{KIT_DIR}/{CSS_NAME}"
JS_HREF = f"{KIT_DIR}/{JS_NAME}"
CSS_TAG = f'<link rel="stylesheet" href="{CSS_HREF}">'
JS_TAG = f'<script src="{JS_HREF}" defer></script>'


DEFAULT_CSS, DEFAULT_JS = "styles.css", "script.js"
_CSS_USUAL = {"style", "styles", "main", "app", "index", "site", "global"}
_CSS_VENDOR = {"animate", "normalize", "reset", "bootstrap", "tailwind", "fontawesome", "font-awesome", "bulma"}
_JS_USUAL = {"script", "scripts", "main", "app", "index", "site"}      # "Three.js", "Next.js"... are libraries
_ASSET_RX = re.compile(r"(?<![\w./-])(?:\./)?((?:[\w-]+/){0,3}([\w-]+)\.(css|js))\b(?![\w-])")


def asset_names(goal: str = "", hints: str = "", paths=()) -> tuple:
    """(stylesheet, script) of a plain site: the names the user wrote, else the Planner's, else the defaults. The
    spec, the coder's rules and merge() all use them: a user asked for style.css and the spec said both."""
    css = js = ""
    for text in (goal or "", hints or "", "\n".join(str(p) for p in paths or ())):
        found = [(m.group(1), m.group(2).lower(), m.group(3)) for m in _ASSET_RX.finditer(text.replace("\\", "/"))]
        sheets = [(p, stem) for p, stem, ext in found if ext == "css" and stem not in _CSS_VENDOR
                  and Path(p).name != CSS_NAME]
        css = css or next((p for p, stem in sheets if stem in _CSS_USUAL), sheets[0][0] if sheets else "")
        js = js or next((p for p, stem, ext in found if ext == "js" and stem in _JS_USUAL and p[:1].islower()), "")
    return css or DEFAULT_CSS, js or DEFAULT_JS


def contract(css_name: str = DEFAULT_CSS, js_name: str = DEFAULT_JS) -> str:
    text = (HERE / "contract.md").read_text(encoding="utf-8")
    return text.replace(DEFAULT_CSS, css_name).replace(DEFAULT_JS, js_name)


def applies(ws) -> bool:
    """Plain static sites only: a project with package.json (React, Vite...) brings its own styling."""
    return not (Path(ws) / "package.json").is_file()


def install(ws, brief: Optional[dict] = None, image_result: Optional[dict] = None) -> List[str]:
    """Write tandem-base.css (tokens + kit) and tandem-base.js into the workspace. Returns the files written."""
    ws = Path(ws)
    css = (HERE / CSS_NAME).read_text(encoding="utf-8")
    if brief:
        import design_brief
        css = design_brief.apply_tokens(css, brief, image_result)
    kit = ws / KIT_DIR
    kit.mkdir(parents=True, exist_ok=True)
    (kit / CSS_NAME).write_text(css, encoding="utf-8")
    (kit / JS_NAME).write_text((HERE / JS_NAME).read_text(encoding="utf-8"), encoding="utf-8")
    return [CSS_HREF, JS_HREF]


def _insert_before(html: str, rx: str, tag: str) -> str:
    m = re.search(rx, html, re.I)
    return html[:m.start()] + tag + "\n" + html[m.start():] if m else html


def _kit_tokens(ws) -> set:
    try:
        head = (Path(ws) / KIT_DIR / CSS_NAME).read_text(encoding="utf-8").split("/* end design tokens */")[0]
    except OSError:
        return set()
    return set(re.findall(r"(--[\w-]+)\s*:", head))


def strip_tokens(css: str, tokens: set) -> str:
    """Drop declarations of the kit's own tokens from :root / theme blocks in a page stylesheet (the coder's own
    extra custom properties stay); a block left empty goes."""
    if not tokens:
        return css

    def clean(m):
        kept = [d.strip() for d in m.group("body").split(";")
                if d.strip() and d.split(":")[0].strip() not in tokens]
        return "" if not kept else m.group("sel") + "{ " + "; ".join(kept) + "; }"
    return _TOKEN_BLOCK_RX.sub(clean, css)


_TOKEN_BLOCK_RX = re.compile(r"(?:(?<=[{}])|^)(?P<sel>[^{}]*(?::root|\[data-theme)[^{}]*)\{(?P<body>[^{}]*)\}", re.M)


def wire(ws, html_name: str = "index.html") -> List[str]:
    """After the coder: make sure the page loads the kit (CSS before the page's own stylesheets, the script
    deferred) and that styles.css did not redefine the tokens. Returns notes of what was changed."""
    ws = Path(ws)
    page = ws / html_name
    if not page.is_file() or not (ws / KIT_DIR / CSS_NAME).is_file():
        return []
    notes = []
    html = page.read_text(encoding="utf-8", errors="replace")
    # a link to the kit by its bare name (not where it lives) would load nothing
    new = re.sub(r'(href|src)=(["\'])(?:\./)?(' + re.escape(CSS_NAME) + "|" + re.escape(JS_NAME) + r')\2',
                 lambda m: f"{m.group(1)}={m.group(2)}{KIT_DIR}/{m.group(3)}{m.group(2)}", html)
    if CSS_NAME not in new:
        first_css = r'<link[^>]+rel=["\']?stylesheet["\']?[^>]*href=["\'](?!https?:)[^"\']+\.css'
        new = _insert_before(new, first_css, CSS_TAG) if re.search(first_css, new, re.I) else \
            _insert_before(new, r"</head\s*>", "  " + CSS_TAG)
        notes.append(f"linked {CSS_NAME}")
    if JS_NAME not in new:
        new = _insert_before(new, r"</head\s*>", "  " + JS_TAG)
        notes.append(f"loaded {JS_NAME}")
    if new != html:
        page.write_text(new, encoding="utf-8")
    for css in sorted({*ws.glob("*.css"), *ws.glob("*/*.css")}):
        if css.name == CSS_NAME:
            continue
        text = css.read_text(encoding="utf-8", errors="replace")
        stripped = strip_tokens(text, _kit_tokens(ws))
        if stripped != text:
            css.write_text(stripped, encoding="utf-8")
            notes.append(f"removed token blocks from {css.name} (the kit owns them)")
    return notes


def _local_tag(html: str, rx: str):
    for m in re.finditer(rx, html, re.I):
        src = m.group("src")
        if not re.match(r"(?i)(https?:)?//", src) and Path(src).name not in (CSS_NAME, JS_NAME):
            return m, src
    return None, ""


_CSS_LINK = r'<link\b[^>]*\brel=["\']?stylesheet["\']?[^>]*\bhref=["\'](?P<src>[^"\']+\.css)["\'][^>]*>'
_JS_TAG = r'<script\b[^>]*\bsrc=["\'](?P<src>[^"\']+\.js)["\'][^>]*>\s*</script>'
_KIT_CSS_TAG = r'\s*<link\b[^>]*href=["\'][^"\']*' + re.escape(CSS_NAME) + r'["\'][^>]*>'
_KIT_JS_TAG = r'\s*<script\b[^>]*src=["\'][^"\']*' + re.escape(JS_NAME) + r'["\'][^>]*>\s*</script>'


def merge(ws, html_name: str = "index.html", css_name: str = DEFAULT_CSS, js_name: str = DEFAULT_JS) -> List[str]:
    """The finished project should look like any hand-made site: index.html, styles.css, script.js (or the names
    the user asked for, when the page links no stylesheet / script of its own yet). Fold the kit
    into the page's own files in the order the browser applied them (kit CSS first, then the page's CSS; kit JS
    first, then the page's script) and delete tandem-base.*. Run once, after the last browser check."""
    ws = Path(ws)
    page = ws / html_name
    kit_css, kit_js = ws / KIT_DIR / CSS_NAME, ws / KIT_DIR / JS_NAME
    if not page.is_file() or not (kit_css.is_file() or kit_js.is_file()):
        return []
    import design_brief
    html = page.read_text(encoding="utf-8", errors="replace")
    notes = []
    if kit_css.is_file():
        base = kit_css.read_text(encoding="utf-8")
        m, src = _local_tag(html, _CSS_LINK)
        target = ws / (src or css_name)
        target.parent.mkdir(parents=True, exist_ok=True)
        own = target.read_text(encoding="utf-8", errors="replace") if target.is_file() else ""
        head = [h.group(0).strip() for h in design_brief.HEAD_RX.finditer(own)]   # @import/@charset stay first
        own = design_brief.HEAD_RX.sub("", own)
        target.write_text(("\n".join(head) + "\n" if head else "") + base.rstrip() + "\n\n/* ---- page styles ---- */\n"
                          + own.lstrip(), encoding="utf-8")
        if m:
            html = re.sub(_KIT_CSS_TAG, "", html, count=1, flags=re.I)
        else:
            html = re.sub(_KIT_CSS_TAG, "\n  " + CSS_TAG.replace(CSS_HREF, css_name), html, count=1, flags=re.I)
        kit_css.unlink()
        notes.append(f"folded {CSS_NAME} into {target.name}")
    if kit_js.is_file():
        base = kit_js.read_text(encoding="utf-8")
        # wait for the DOM whatever tag ends up loading it (the page's own script may be in <head> without defer)
        base = ("(function (run) { if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', "
                "run); else run(); })(function () {\n" + base.rstrip() + "\n});\n")
        m, src = _local_tag(html, _JS_TAG)
        target = ws / (src or js_name)
        target.parent.mkdir(parents=True, exist_ok=True)
        own = target.read_text(encoding="utf-8", errors="replace") if target.is_file() else ""
        target.write_text(base + ("\n/* ---- page script ---- */\n" + own if own.strip() else ""), encoding="utf-8")
        if m:
            html = re.sub(_KIT_JS_TAG, "", html, count=1, flags=re.I)
        else:
            html = re.sub(_KIT_JS_TAG, "\n  " + JS_TAG.replace(JS_HREF, js_name), html, count=1, flags=re.I)
        kit_js.unlink()
        notes.append(f"folded {JS_NAME} into {target.name}")
    page.write_text(html, encoding="utf-8")
    try:
        (ws / KIT_DIR).rmdir()                        # empty now
    except OSError:
        pass
    return notes


# ── apps (React / Vite...): a design-system stylesheet the app keeps ──────────────────────────────────────
APP_CSS = "app-ui.css"
APP_TARGET = "src/styles/tandem-ui.css"
APP_IMPORT = "import './styles/tandem-ui.css';"


def app_contract(stack: Optional[dict] = None, sub: str = "") -> str:
    """stack: the framework the user named (coding_engine.stack.wanted); None = React on Vite, as the file is written.
    sub: the folder the browser app lives in ('frontend'), '' for the project root."""
    if sub:
        return re.sub(r"(?<![\w./-])src/", sub + "/src/", app_contract(stack))
    text = (HERE / "app-contract.md").read_text(encoding="utf-8").replace("\r\n", "\n")
    if not stack:
        return text
    if stack["id"] != "next":
        entry = "src/main.js" if stack["id"] in ("vue", "svelte") else "the app's root layout or entry file"
        return (f"This project uses {stack['name']}: the classes below are the same, the JSX samples show the markup only "
                f"(write it as {stack['name']} templates).\n\n"
                + text.replace("`src/main.jsx`: `import './styles/tandem-ui.css';`", entry if " " in entry else f"`{entry}`")
                .replace("KanbanColumn.jsx", "KanbanColumn").replace("pages in\n  `src/pages/` stay", "pages\n  stay")
                .replace("in JSX or CSS", "in templates or CSS"))
    for old, new in (("`src/main.jsx`: `import './styles/tandem-ui.css';`",
                      "`src/app/layout.tsx`: `import '../styles/tandem-ui.css';`"),
                     ("KanbanColumn.jsx", "KanbanColumn.tsx"),
                     ("pages in\n  `src/pages/` stay", "pages\n  (`src/app/<route>/page.tsx`) stay"),
                     ("Shell (layouts/AppLayout.jsx):", "Shell (src/components/layout/AppShell.tsx; starts with 'use client', "
                      "the layout passes the page as children;\n`path` is usePathname() from next/navigation, Link is next/link):"),
                     ("<NavLink key={n.to} to={n.to} className={({isActive}) => `nav-item ${isActive ? 'is-active' : ''}`}>",
                      "<Link key={n.href} href={n.href} className={`nav-item ${path === n.href ? 'is-active' : ''}`}>"),
                     ("</NavLink>", "</Link>"), ("<Outlet />", "{children}")):
        text = text.replace(old, new)
    return text


def install_app(ws, brief: Optional[dict] = None, image_result: Optional[dict] = None, sub: str = "") -> str:
    """Write src/styles/tandem-ui.css (Tandem's app design system, with the brief's tokens) into the project.
    Unlike the static kit it stays in the app: the app imports it from main.jsx. Returns the path written."""
    from coding_engine.completeness import front_root
    css = (HERE / APP_CSS).read_text(encoding="utf-8")
    if brief:
        import design_brief
        css = design_brief.apply_tokens(css, brief, image_result) + design_brief.sidebar_css(brief)
    target = (Path(ws) / sub if sub else front_root(ws)) / APP_TARGET
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(css, encoding="utf-8")
    return str(target)


def wire_app(ws) -> List[str]:
    """After the coder: main.jsx imports the design system first (before any other stylesheet). Returns notes."""
    from coding_engine.completeness import front_root, is_next
    root = front_root(ws)
    if not (root / APP_TARGET).is_file():
        return []
    for name in ("main.jsx", "main.tsx", "main.js", "index.jsx", "index.tsx"):
        entry = root / "src" / name
        if not entry.is_file():
            continue
        text = entry.read_text(encoding="utf-8", errors="replace")
        if "tandem-ui.css" in text:
            return []
        lines = text.splitlines(keepends=True)
        # before the first stylesheet import (the app's own CSS may override it), else after the last import
        css_at = next((i for i, l in enumerate(lines) if re.match(r"\s*import\s+['\"][^'\"]+\.css['\"]", l)), None)
        last_import = max((i for i, l in enumerate(lines) if re.match(r"\s*import\b", l)), default=-1)
        at = css_at if css_at is not None else last_import + 1
        lines.insert(at, APP_IMPORT + "\n")
        entry.write_text("".join(lines), encoding="utf-8")
        return [f"imported {APP_TARGET} in src/{name}"]
    if is_next(root):                              # Next.js: the root layout is the entry
        for d in (root / "src" / "app", root / "app"):
            layout = next((d / f"layout.{e}" for e in ("tsx", "jsx", "js") if (d / f"layout.{e}").is_file()), None)
            if layout is None:
                continue
            if any("tandem-ui.css" in f.read_text(encoding="utf-8", errors="replace") for f in [layout, *d.glob("*.css")]):
                return []
            rel = Path(os.path.relpath(root / APP_TARGET, d)).as_posix()
            text = layout.read_text(encoding="utf-8", errors="replace")
            m = re.match(r"\s*['\"]use \w+['\"];?[ \t]*\n", text)         # a directive stays the first line
            at = m.end() if m else 0
            layout.write_text(text[:at] + f'import "{rel}";\n' + text[at:], encoding="utf-8")
            return [f"imported {APP_TARGET} in {layout.relative_to(root).as_posix()}"]
    return []
