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
                     r"adjust-hue|tint|shade|(?<![\w-])mix)\s*\(", re.I)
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


LINK_HREF = re.compile(r"""<link\b[^>]*\bhref\s*=\s*['"]([^'"]+)['"][^>]*>""", re.I)
STYLE_BLOCK = re.compile(r"[ \t]*<style\b[^>]*>(.*?)</style>[ \t]*\n?", re.I | re.S)
NOT_PAGE_CSS = ("tailwind.css",)


def wire_styles(ws, html_name: str = "index.html") -> List[str]:
    """A static site's own .css files must be LOADED by its page, or every later CSS fix is invisible.

    The model sometimes writes the whole stylesheet inline in <style> and never links style.css. The page then
    renders from the inline copy, so the browser checks keep failing and each fix round rewrites a style.css
    nothing reads - "no progress on style.css", round after round, until the step gives up. The engine links
    the file and folds the inline rules into the end of it, where they keep winning ties exactly as they did
    when they were inline. Bundler projects (package.json) are left alone."""
    ws = Path(ws)
    page = ws / html_name
    if not page.is_file() or (ws / "package.json").is_file():
        return []
    html = page.read_text(encoding="utf-8", errors="replace")
    linked = {Path(h.split("?")[0].split("#")[0]).name for h in LINK_HREF.findall(html)
              if not h.lower().startswith(("http:", "https:", "//", "data:"))}
    css = [p for p in sorted(ws.glob("*.css")) if p.name not in NOT_PAGE_CSS and p.name not in linked]
    if not css:
        return []
    css.sort(key=lambda p: p.name != "style.css")           # style.css first: it is the one the plan writes
    notes, new = [], html
    inline = "\n".join(m.group(1).strip() for m in STYLE_BLOCK.finditer(html) if m.group(1).strip())
    if inline:
        target = css[0]
        body = target.read_text(encoding="utf-8", errors="replace")
        merged, _ = dedupe_css(body.rstrip() + "\n\n/* moved out of the page's inline <style> by the engine */\n"
                               + inline + "\n")
        import write_guard
        if not write_guard.truncation_problem(target.name, merged):
            write_guard.backup(ws, target)
            write_guard.atomic_write(target, merged)
            new = STYLE_BLOCK.sub("", new)
            notes.append(f"{html_name} styled itself with an inline <style> and never linked {target.name}: "
                         f"moved those rules into {target.name}")
    tags = "".join(f'<link rel="stylesheet" href="{p.name}">\n' for p in css)
    m = re.search(r"</head\s*>", new, re.I)
    new = new[:m.start()] + tags + new[m.start():] if m else tags + new
    notes.append(f"{html_name} never loaded {', '.join(p.name for p in css)}: added the <link> tag(s)")
    if new != html:
        import write_guard
        write_guard.backup(ws, page)
        write_guard.atomic_write(page, new)
        return notes
    return []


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


RULE_HEAD = re.compile(r"^([^{]+)\{(.*)\}\s*$", re.S)


def split_decls(body: str) -> List[Tuple[str, str]]:
    """[(prop, value)] of a rule body, keeping order and ignoring empty fragments."""
    out = []
    for part in re.split(r";(?![^(]*\))", body):
        if ":" in part:
            k, _, v = part.partition(":")
            if k.strip() and v.strip():
                out.append((k.strip(), v.strip()))
    return out


def _norm_sel(sel: str) -> str:
    return re.sub(r"\s+", " ", sel.replace("\n", " ")).strip().lower()


def merge_rule_text(rules: List[str]) -> str:
    """One rule out of several for the same selector: later declarations win, order is kept.
    The cascade is preserved because the merged rule is emitted at the LAST one's position."""
    sel, merged = "", {}
    for text in rules:
        m = RULE_HEAD.match(text.strip())
        if not m:
            continue
        sel = sel or m.group(1).strip()
        for k, v in split_decls(m.group(2)):
            merged[k.lower()] = (k, v)
    body = "".join(f"\n  {k}: {v};" for k, v in merged.values())
    return f"{sel} {{{body}\n}}"


def split_rules(css: str) -> Tuple[List[Tuple[str, str]], str]:
    """([(gap, rule_text)], tail) at brace depth 0, such that joining it all returns `css` exactly.
    `gap` is the comments/blank lines before the rule. ([], css) when it cannot be split losslessly."""
    parts, depth, start, i, n = [], 0, 0, 0, len(css)
    while i < n:
        c = css[i]
        if css.startswith("/*", i):
            j = css.find("*/", i + 2)
            i = n if j < 0 else j + 2
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth < 0:
                return [], css
            if depth == 0:
                chunk = css[start:i + 1]
                head = 0                                 # leading blank lines AND section comments are the gap,
                while head < len(chunk):                 # so a rule's selector is never read as "/* Utilities */ .x"
                    if chunk[head].isspace():
                        head += 1
                    elif chunk.startswith("/*", head):
                        j2 = chunk.find("*/", head + 2)
                        if j2 < 0:
                            break
                        head = j2 + 2
                    else:
                        break
                parts.append((chunk[:head], chunk[head:]))
                start = i + 1
        i += 1
    if depth:
        return [], css
    tail = css[start:]
    return (parts, tail) if "".join(g + r for g, r in parts) + tail == css else ([], css)


def dedupe_css(css: str) -> Tuple[str, int]:
    """Merge top-level rules that repeat a selector. Returns (css, rules_merged).

    The model re-sends a whole rule when a step asks it to ADD to the stylesheet, so the file grows
    four copies of .logo with different values and the later one silently wins. Merging is done in
    code: the model has proved it cannot do this by hand, and the result is deterministic. The
    merged rule is emitted where the LAST copy was, so the cascade against other selectors holds."""
    parts, tail = split_rules(css)
    if not parts:
        return css, 0
    by_sel: Dict[str, List[int]] = {}
    for idx, (_gap, rule) in enumerate(parts):
        m = RULE_HEAD.match(rule.strip())
        if m and not m.group(1).strip().startswith("@"):
            by_sel.setdefault(_norm_sel(m.group(1)), []).append(idx)
    dup = {s: v for s, v in by_sel.items() if len(v) > 1}
    if not dup:
        return css, 0
    drop, merged_at, count = set(), {}, 0
    for sel, idxs in dup.items():
        merged_at[idxs[-1]] = merge_rule_text([parts[i][1] for i in idxs])
        drop |= set(idxs[:-1])
        count += len(idxs) - 1
    out = []
    for idx, (gap, rule) in enumerate(parts):
        if idx in drop:
            continue
        out.append(gap + merged_at.get(idx, rule))
    new = re.sub(r"\n{3,}", "\n\n", "".join(out) + tail)
    import write_guard                                  # never hand back a stylesheet we just broke
    if write_guard.truncation_problem("x.css", new):
        return css, 0
    return new, count


MODULE_EXT = (".tsx", ".ts", ".jsx", ".mjs", ".js")
DEFAULT_EXPORT_RX = re.compile(r"^[ \t]*export[ \t]+default\b", re.M)


def dedupe_default_export(src: str) -> Tuple[str, int]:
    """A module may hold ONE `export default`. Keep the LAST one and drop the earlier declarations.

    The scaffold's placeholder App.tsx is a stand-in the real page is meant to replace; when a step adds
    its code instead, esbuild stops the whole dev server with 'Multiple exports with the same name
    "default"' and nothing runs. The later block is the real page, so the earlier copies go."""
    starts = [m.start() for m in DEFAULT_EXPORT_RX.finditer(src or "")]
    if len(starts) < 2:
        return src, 0
    out, dropped = src, 0
    for start in reversed(starts[:-1]):
        end = _decl_end(out, start)
        if end <= start:
            continue
        out = out[:_comment_start(out, _line_start(out, start))] + out[end:].lstrip("\n")
        dropped += 1
    return (out, dropped) if dropped else (src, 0)


def _line_start(text: str, i: int) -> int:
    return text.rfind("\n", 0, i) + 1


def _comment_start(text: str, i: int) -> int:
    """Walk back over the `//` comment lines that belong to the declaration starting at `i`.

    The declaration being dropped is usually the scaffold's placeholder, whose comment ("Replace this
    placeholder...") would otherwise be left behind as a lie about the file below it."""
    while i > 0:
        prev = _line_start(text, i - 1)
        if not text[prev:i].lstrip().startswith("//"):
            break
        i = prev
    return i


def _decl_end(text: str, start: int) -> int:
    """End of the `export default ...` declaration at `start`: its balanced body, else its line."""
    brace = text.find("{", start)
    nl = text.find("\n", start)
    if brace < 0 or (0 <= nl < brace):          # `export default Foo` / `export default foo()` - one line
        return len(text) if nl < 0 else nl + 1
    depth, i = 0, brace
    while i < len(text):
        c = text[i]
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                j = text.find("\n", i)
                return len(text) if j < 0 else j + 1
        i += 1
    return -1                                    # unbalanced: leave the file alone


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
        new, merged = dedupe_css(new)                 # repeated selectors are merged in code, never by the model
        if merged:
            notes.append(f"merged {merged} duplicate rule(s)")
    else:
        new, n = sanitize(text)
        notes = [f"removed {n} invisible character(s)"] if n else []
        if rel.lower().endswith(MODULE_EXT):
            new, dropped = dedupe_default_export(new)
            if dropped:
                notes.append(f"dropped {dropped} superseded `export default` declaration(s)")
    if new != text:
        import write_guard
        write_guard.backup(ws, p)
        write_guard.atomic_write(p, new)
        return notes
    return []
