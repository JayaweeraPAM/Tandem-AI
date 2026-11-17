"""Deterministic fixes applied by the ENGINE before any model call (no tokens, no guessing).

- sanitize(): strip soft hyphens, non-breaking hyphens, zero-width and other invisible format characters from code.
- fix_css(): move @import to the top (browsers ignore it anywhere else), drop invalid declarations, remove exact
  duplicate blocks. Validity comes from Chromium's own CSS parser (CSS.supports) when Playwright is available,
  plus explicit rules for Sass-only functions and `var() * n` outside calc() (var() makes CSS.supports say yes).
Every change is reported as a note so the run log shows what the engine did and why."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

INVISIBLE = re.compile("[­‑​‌‍⁠﻿᠎‎‏‪-‮⁦-⁩]")
SASS_FN = re.compile(r"\b(darken|lighten|saturate|desaturate|fade|fadein|fadeout|transparentize|opacify|"
                     r"adjust-hue|tint|shade|mix)\s*\(", re.I)
VAR_MATH = re.compile(r"var\([^()]*\)\s*[*/]\s*[\d.]+|[\d.]+\s*[*/]\s*var\(")
CODE_EXT = (".css", ".js", ".mjs", ".html", ".htm", ".json", ".ts", ".tsx", ".jsx", ".py")


HYPHENS = re.compile("[‐‑]")          # hyphen / non-breaking hyphen: a real '-', never deleted


def sanitize(text: str) -> Tuple[str, int]:
    text, h = HYPHENS.subn("-", text)           # "self‑discipline" -> "self-discipline", not "selfdiscipline"
    out, n = INVISIBLE.subn("", text)
    return out, n + h


SCRIPT_SRC = re.compile(r"""<script\b[^>]*\bsrc\s*=\s*['"]([^'"]+)['"]""", re.I)
# an inline <script> holding nothing but comments / whitespace / console.log - a placeholder, not code
EMPTY_SCRIPT = re.compile(r"""[ \t]*<script\b(?![^>]*\bsrc)[^>]*>(?:\s|//[^\n]*|/\*.*?\*/|console\.log\([^()]*\);?)*"""
                          r"""</script>[ \t]*\n?""", re.I | re.S)
NOT_PAGE_JS = ("vite.config.js", "eslint.config.js", "postcss.config.js", "tailwind.config.js", "webpack.config.js")


def wire_scripts(ws, html_name: str = "index.html") -> List[str]:
    """A static site's own .js files must be loaded by its page. Adds the missing <script src> tags (module when the
    file uses import/export) and drops empty placeholder <script>s. Bundler projects (package.json) are left alone."""
    ws = Path(ws)
    page = ws / html_name
    if not page.is_file() or (ws / "package.json").is_file():
        return []
    html = page.read_text(encoding="utf-8", errors="replace")
    loaded = {Path(s.split("?")[0].split("#")[0]).name for s in SCRIPT_SRC.findall(html)}
    js = [p for p in sorted(ws.glob("*.js")) if p.name not in NOT_PAGE_JS and not p.name.endswith(".min.js")
          and p.name not in loaded]
    notes, new = [], html
    new, n_empty = EMPTY_SCRIPT.subn("", new)
    if n_empty:
        notes.append(f"removed {n_empty} empty placeholder <script> block(s) from {html_name}")
    if js:
        tags = ""
        for p in js:
            src = p.read_text(encoding="utf-8", errors="replace")
            module = bool(re.search(r"^\s*(import\s[^(]|export\s)", src, re.M))
            tags += f'<script src="{p.name}"' + (' type="module"' if module else " defer") + "></script>\n"
        m = re.search(r"</body\s*>", new, re.I)
        new = new[:m.start()] + tags + new[m.start():] if m else new.rstrip() + "\n" + tags
        notes.append(f"{html_name} never loaded {', '.join(p.name for p in js)}: added the <script> tag(s)")
    if new != html:
        import write_guard
        write_guard.backup(ws, page)
        write_guard.atomic_write(page, new)
    return notes


def sanitize_file_body(path: str, body: str) -> str:
    if Path(path).suffix.lower() in CODE_EXT:
        return sanitize(body)[0]
    return body


def _strip_calc(v: str) -> str:
    out, depth, i = [], 0, 0
    low = v.lower()
    while i < len(v):
        if low.startswith("calc(", i) or low.startswith("min(", i) or low.startswith("max(", i) or low.startswith("clamp(", i):
            j = v.index("(", i)
            d, k = 1, j + 1
            while k < len(v) and d:
                d += {"(": 1, ")": -1}.get(v[k], 0)
                k += 1
            out.append(" CALC ")
            i = k
            continue
        out.append(v[i])
        i += 1
    return "".join(out)


def browser_supports(pairs: List[Tuple[str, str]]) -> Optional[List[bool]]:
    """CSS.supports(prop, value) for each pair in headless Chromium. None when Playwright is unavailable."""
    if not pairs:
        return []
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return None
    try:
        with sync_playwright() as p:
            b = p.chromium.launch(headless=True)
            try:
                page = b.new_page()
                return page.evaluate("ps => ps.map(([p, v]) => CSS.supports(p, v))", [list(x) for x in pairs])
            finally:
                b.close()
    except Exception:
        return None


def invalid_reason(prop: str, value: str) -> str:
    """Reasons we can tell WITHOUT a browser."""
    if INVISIBLE.search(prop + value):
        return "contains invisible characters"
    if SASS_FN.search(value):
        return f"{SASS_FN.search(value).group(1)}() is Sass, not CSS"
    if VAR_MATH.search(_strip_calc(value)):
        return "arithmetic on var() outside calc()"
    return ""


DECL_BLOCK = re.compile(r"([^{}]*)\{([^{}]*)\}")


def fix_css(css: str, supports: Optional[Callable[[List[Tuple[str, str]]], Optional[List[bool]]]] = browser_supports
            ) -> Tuple[str, List[str]]:
    notes: List[str] = []
    css, n = sanitize(css)
    if n:
        notes.append(f"removed {n} invisible character(s) (soft/non-breaking hyphens, zero-width)")
    # @import must come first (after @charset) or the browser ignores it
    # whole rules: a Google Fonts URL has ';' inside it (wght@400;600;700), so quoted / url(...) parts are kept whole
    imports = [m.group(0) for m in re.finditer(
        r"""@import\s+(?:url\(\s*(?:"[^"]*"|'[^']*'|[^)]*)\s*\)|"[^"]*"|'[^']*')[^;{}]*;""", css, re.I)]
    if imports:
        first_rule = re.search(r"[^\s/][^{;]*\{", re.sub(r"/\*.*?\*/", lambda m: " " * len(m.group(0)), css, flags=re.S))
        misplaced = first_rule is not None and any(css.find(i) > first_rule.start() for i in imports)
        if misplaced:
            body = css
            for i in imports:
                body = body.replace(i, "", 1)
            charset = re.match(r"\s*@charset[^;]+;", body)
            head = charset.group(0).strip() + "\n" if charset else ""
            body = body[charset.end():] if charset else body
            css = head + "\n".join(dict.fromkeys(imports)) + "\n" + body.lstrip("\n")
            notes.append("moved @import to the top of the file (browsers ignore it anywhere else)")
    # collect declarations
    decls: List[Tuple[str, str]] = []
    for m in DECL_BLOCK.finditer(css):
        for d in m.group(2).split(";"):
            if ":" in d:
                p, v = d.split(":", 1)
                p, v = p.strip(), v.strip()
                if p and v and not p.startswith("--"):
                    decls.append((p.lower(), re.sub(r"\s*!important\s*$", "", v, flags=re.I)))
    uniq = list(dict.fromkeys(decls))
    bad: Dict[Tuple[str, str], str] = {}
    for p, v in uniq:
        r = invalid_reason(p, v)
        if r:
            bad[(p, v)] = r
    rest = [x for x in uniq if x not in bad]
    res = supports(rest) if supports else None
    if res:
        for (p, v), ok in zip(rest, res):
            if not ok:
                bad[(p, v)] = "not valid CSS (rejected by the browser's parser)"

    def clean_block(m):
        sel, body = m.group(1), m.group(2)
        kept = []
        for d in body.split(";"):
            if ":" in d:
                p, v = d.split(":", 1)
                key = (p.strip().lower(), re.sub(r"\s*!important\s*$", "", v.strip(), flags=re.I))
                if key in bad:
                    notes.append(f"dropped invalid `{p.strip()}: {v.strip()}` in `{sel.strip()[:40]}` ({bad[key]})")
                    continue
            kept.append(d)
        return sel + "{" + ";".join(kept) + "}"
    if bad:
        css = DECL_BLOCK.sub(clean_block, css)
    # exact duplicate blocks (same selector + same declarations): keep the last one
    seen, blocks = {}, list(DECL_BLOCK.finditer(css))
    drop = []
    for m in blocks:
        key = (re.sub(r"\s+", " ", m.group(1).strip()), re.sub(r"\s+", "", m.group(2)))
        if key[0] and not key[0].startswith("@") and key in seen:
            drop.append(seen[key])
        seen[key] = m
    if drop:
        for m in sorted(drop, key=lambda x: -x.start()):
            css = css[:m.start()] + css[m.end():]
        notes.append(f"removed {len(drop)} exact duplicate rule block(s)")
    return css, notes


def fix_file(ws, rel: str, supports=browser_supports) -> List[str]:
    """Apply the deterministic fixes to one file in place. Returns the notes ([] = nothing changed)."""
    p = Path(ws) / rel
    if not p.is_file():
        return []
    text = p.read_text(encoding="utf-8", errors="replace")
    if rel.lower().endswith((".html", ".htm")) and Path(rel).name == rel:
        notes = wire_scripts(ws, rel)
        if notes:
            text = p.read_text(encoding="utf-8", errors="replace")
        new, n = sanitize(text)
        if n:
            notes.append(f"removed {n} invisible character(s)")
        if new != text:
            import write_guard
            write_guard.atomic_write(p, new)
        return notes
    if rel.lower().endswith(".css"):
        new, notes = fix_css(text, supports)
    else:
        new, n = sanitize(text)
        notes = [f"removed {n} invisible character(s)"] if n else []
    if new != text:
        import write_guard
        write_guard.backup(ws, p)
        write_guard.atomic_write(p, new)
        return notes
    return []
