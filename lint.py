"""Cross-file consistency lint for plain HTML/CSS/JS projects. Pure code, no model, no browser.

Every finding is `file:line message (hint: one-line fix)` and becomes the failure message the Coder is
shown, so it never has to guess what is wrong. `lint_project(ws, only_files=None)` returns Findings;
errors block, warnings are informational."""
from __future__ import annotations

import difflib
import re
import shutil
import subprocess
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

import autofix
import write_guard

VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
OPTIONAL_END = {"p", "li", "dt", "dd", "tr", "td", "th", "option", "thead", "tbody", "tfoot", "html", "body", "head"}


@dataclass
class Finding:
    file: str
    line: int
    msg: str
    hint: str = ""
    sev: str = "error"          # error | warn
    code: str = ""

    def text(self) -> str:
        return f"{self.file}:{self.line} {self.msg}" + (f" (hint: {self.hint})" if self.hint else "")


# ── HTML ──────────────────────────────────────────────────────────────────────────────────────────
class HtmlInfo(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.classes: Dict[str, int] = {}
        self.ids: Dict[str, int] = {}
        self.tags: Dict[str, int] = {}
        self.refs: List[Tuple[int, str]] = []
        self.errors: List[Tuple[int, str]] = []
        self.fonts: Set[str] = set()
        self.hamburger = False
        self._stack: List[Tuple[str, int]] = []

    def handle_starttag(self, tag, attrs):
        ln = self.getpos()[0]
        a = dict(attrs)
        self.tags[tag] = self.tags.get(tag, 0) + 1
        for c in (a.get("class") or "").split():
            self.classes.setdefault(c, ln)
        if a.get("id"):
            self.ids.setdefault(a["id"], ln)
        blob = " ".join([a.get("id") or "", a.get("class") or "", a.get("aria-label") or ""]).lower()
        if tag == "button" and re.search(r"hamburger|burger|menu-toggle|nav-toggle|menu-btn|toggle menu|menu", blob):
            self.hamburger = True
        for k, v in attrs:
            if k in ("src", "href", "poster") and v:
                self.refs.append((ln, v))
        if tag == "link" and "fonts.googleapis.com" in (a.get("href") or ""):
            for fam in re.findall(r"family=([^&:]+)", a["href"]):
                self.fonts.add(fam.replace("+", " ").strip().lower())
        if tag not in VOID:
            self._stack.append((tag, ln))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if self._stack and self._stack[-1][0] == tag and tag not in VOID:
            self._stack.pop()

    def handle_endtag(self, tag):
        ln = self.getpos()[0]
        if tag in VOID:
            return
        for i in range(len(self._stack) - 1, -1, -1):
            if self._stack[i][0] == tag:
                for t, l in self._stack[i + 1:]:
                    if t not in OPTIONAL_END:
                        self.errors.append((l, f"<{t}> is never closed"))
                del self._stack[i:]
                return
        self.errors.append((ln, f"unexpected </{tag}>"))

    def finish(self):
        for t, l in self._stack:
            if t not in OPTIONAL_END:
                self.errors.append((l, f"<{t}> is never closed"))


def parse_html(text: str) -> HtmlInfo:
    h = HtmlInfo()
    try:
        h.feed(text)
        h.close()
    except Exception as e:                       # a parser crash is itself a finding
        h.errors.append((1, f"HTML could not be parsed ({e})"))
    h.finish()
    return h


# ── CSS (a small real parser: comments, strings, nested at-rules, declarations) ─────────────────
KNOWN_PROPS = set("""
text-wrap text-wrap-mode text-wrap-style overscroll-behavior-x overscroll-behavior-y overscroll-behavior-inline overscroll-behavior-block
scroll-padding-inline scroll-padding-block scroll-padding-left scroll-padding-right scroll-padding-bottom scroll-margin
scroll-margin-inline scroll-margin-block scroll-snap-stop accent-color caret-color container container-type container-name
content-visibility contain-intrinsic-size field-sizing interpolate-size
align-content align-items align-self all animation animation-delay animation-direction animation-duration animation-fill-mode
animation-iteration-count animation-name animation-play-state animation-timing-function aspect-ratio backdrop-filter
backface-visibility background background-attachment background-blend-mode background-clip background-color background-image
background-origin background-position background-position-x background-position-y background-repeat background-size block-size
border border-block border-block-end border-block-start border-bottom border-bottom-color border-bottom-left-radius
border-bottom-right-radius border-bottom-style border-bottom-width border-collapse border-color border-image border-inline
border-inline-end border-inline-start border-left border-left-color border-left-style border-left-width border-radius
border-right border-right-color border-right-style border-right-width border-spacing border-style border-top border-top-color
border-top-left-radius border-top-right-radius border-top-style border-top-width border-width bottom box-decoration-break
box-shadow box-sizing break-after break-before break-inside caption-side caret-color clear clip clip-path color color-scheme
column-count column-fill column-gap column-rule column-span column-width columns content contain counter-increment
counter-reset cursor direction display empty-cells filter flex flex-basis flex-direction flex-flow flex-grow flex-shrink
flex-wrap float font font-family font-feature-settings font-kerning font-display font-size font-size-adjust font-stretch
font-style font-variant font-variant-numeric font-variation-settings font-weight gap grid grid-area grid-auto-columns
grid-auto-flow grid-auto-rows grid-column grid-column-end grid-column-gap grid-column-start grid-gap grid-row grid-row-end
grid-row-gap grid-row-start grid-template grid-template-areas grid-template-columns grid-template-rows hanging-punctuation
height hyphens image-rendering inset inset-block inset-inline isolation justify-content justify-items justify-self left
letter-spacing line-break line-height list-style list-style-image list-style-position list-style-type margin margin-block
margin-block-end margin-block-start margin-bottom margin-inline margin-inline-end margin-inline-start margin-left margin-right
margin-top mask max-block-size max-height max-inline-size max-width min-block-size min-height min-inline-size min-width
mix-blend-mode object-fit object-position offset opacity order orphans outline outline-color outline-offset outline-style
outline-width overflow overflow-anchor overflow-wrap overflow-x overflow-y overscroll-behavior padding padding-block
padding-block-end padding-block-start padding-bottom padding-inline padding-inline-end padding-inline-start padding-left
padding-right padding-top page-break-after page-break-before page-break-inside perspective perspective-origin place-content
place-items place-self pointer-events position quotes resize right rotate row-gap scale scroll-behavior scroll-margin
scroll-margin-top scroll-padding scroll-padding-top scroll-snap-align scroll-snap-type scrollbar-color scrollbar-width
shape-outside src stroke stroke-width fill table-layout tab-size text-align text-align-last text-decoration
text-decoration-color text-decoration-line text-decoration-style text-decoration-thickness text-indent text-overflow
text-shadow text-transform text-underline-offset top touch-action transform transform-origin transform-style transition
transition-delay transition-duration transition-property transition-timing-function translate unicode-bidi unicode-range
user-select vertical-align visibility white-space widows width will-change word-break word-spacing word-wrap writing-mode
z-index zoom inline-size accent-color appearance inherit initial unset""".split())
GENERIC_FONTS = {"serif", "sans-serif", "monospace", "cursive", "fantasy", "system-ui", "ui-sans-serif", "ui-serif",
                 "ui-monospace", "ui-rounded", "inherit", "initial", "unset"}
SYSTEM_FONTS = {"arial", "helvetica", "helvetica neue", "georgia", "times new roman", "times", "verdana", "tahoma",
                "trebuchet ms", "courier new", "courier", "segoe ui", "-apple-system", "blinkmacsystemfont",
                "system-ui", "impact", "palatino", "garamond", "menlo", "monaco", "consolas"}
NAMED = {"white": "#ffffff", "black": "#000000", "red": "#ff0000", "transparent": None, "gray": "#808080", "grey": "#808080",
         "silver": "#c0c0c0", "navy": "#000080", "blue": "#0000ff", "green": "#008000", "yellow": "#ffff00",
         "orange": "#ffa500", "brown": "#a52a2a", "beige": "#f5f5dc", "ivory": "#fffff0"}


@dataclass
class Rule:
    selector: str
    decls: List[Tuple[str, str, int]]
    line: int
    media: str = ""


def _strip_comments(css: str) -> str:
    """Replace comments with spaces, keeping newlines so line numbers survive."""
    return re.sub(r"/\*.*?\*/", lambda m: re.sub(r"[^\n]", " ", m.group(0)), css, flags=re.S)


def parse_css(css: str):
    """-> (rules, problems[(line,msg,hint)]). Handles @media/@supports nesting; @font-face/@keyframes are skipped."""
    text = _strip_comments(css)
    rules: List[Rule] = []
    problems: List[Tuple[int, str, str]] = []
    n = len(text)

    def line_at(i):
        return text.count("\n", 0, i) + 1

    def block_end(i):
        depth, q = 0, ""
        j = i
        while j < n:
            c = text[j]
            if q:
                if c == "\\":
                    j += 1
                elif c == q:
                    q = ""
            elif c in "\"'":
                q = c
            elif c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    return j
            j += 1
        return -1

    def parse_range(a, b, media):
        i = a
        while i < b:
            while i < b and text[i].isspace():
                i += 1
            if i >= b:
                return
            j = text.find("{", i, b)
            semi = text.find(";", i, b)
            if j == -1:
                tail = text[i:b].strip()
                if tail and not tail.startswith("@"):
                    problems.append((line_at(i), f"stray text '{tail[:40]}'", "remove it or finish the rule"))
                return
            if 0 <= semi < j and text[i] == "@":          # @import / @charset
                i = semi + 1
                continue
            sel = text[i:j].strip()
            e = block_end(j)
            if e == -1 or e >= b + 1:
                problems.append((line_at(j), f"unclosed block for '{sel[:50]}'", "add the missing }"))
                return
            body_a, body_b = j + 1, e
            if sel.startswith("@"):
                low = sel.lower()
                if low.startswith(("@media", "@supports", "@layer", "@container")):
                    parse_range(body_a, body_b, sel if low.startswith("@media") else media)
            else:
                decls = parse_decls(body_a, body_b)
                rules.append(Rule(sel, decls, line_at(i + (len(text[i:j]) - len(text[i:j].lstrip()))), media))
            i = e + 1

    def parse_decls(a, b):
        out, i, depth, q, start = [], a, 0, "", a
        while i <= b:
            c = text[i] if i < b else ";"
            if q:
                if c == "\\":
                    i += 1
                elif c == q:
                    q = ""
            elif c in "\"'":
                q = c
            elif c == "(":
                depth += 1
            elif c == ")":
                depth -= 1
            elif c == ";" and depth <= 0:
                chunk = text[start:i]
                if chunk.strip():
                    if ":" not in chunk:
                        problems.append((line_at(start + len(chunk) - len(chunk.lstrip())),
                                         f"invalid declaration '{chunk.strip()[:40]}'", "use property: value;"))
                    else:
                        p, v = chunk.split(":", 1)
                        out.append((p.strip(), v.strip(), line_at(start + len(chunk) - len(chunk.lstrip()))))
                start = i + 1
            i += 1
        return out
    parse_range(0, n, "")
    if text.count("{") != text.count("}") and not any("unclosed" in p[1] for p in problems):
        problems.append((line_at(n), "braces are unbalanced", "every { needs a matching }"))
    return rules, problems


def _strip_calc(v: str) -> str:
    out, i = [], 0
    while i < len(v):
        m = re.match(r"(calc|min|max|clamp)\(", v[i:], re.I)
        if m:
            depth, j = 0, i + len(m.group(0)) - 1
            while j < len(v):
                depth += v[j] == "("
                depth -= v[j] == ")"
                if depth == 0:
                    break
                j += 1
            out.append("X")
            i = j + 1
        else:
            out.append(v[i])
            i += 1
    return "".join(out)


def parse_color(v: str, vars_: Dict[str, str], depth=0) -> Optional[Tuple[int, int, int]]:
    v = (v or "").strip().lower()
    m = re.match(r"var\(\s*(--[\w-]+)\s*(?:,\s*(.+))?\)$", v)
    if m and depth < 6:
        return parse_color(vars_.get(m.group(1)) or (m.group(2) or ""), vars_, depth + 1)
    if v in NAMED:
        return parse_color(NAMED[v], vars_, depth + 1) if NAMED[v] else None
    m = re.match(r"#([0-9a-f]{3,8})$", v)
    if m:
        h = m.group(1)
        if len(h) in (3, 4):
            h = "".join(c * 2 for c in h[:3])
        if len(h) >= 6:
            return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    m = re.match(r"rgba?\(\s*(\d+)[ ,]+(\d+)[ ,]+(\d+)", v)
    if m:
        return int(m.group(1)), int(m.group(2)), int(m.group(3))
    m = re.match(r"hsla?\(\s*([\d.]+)(?:deg)?[ ,]+([\d.]+)%[ ,]+([\d.]+)%", v)
    if m:
        import colorsys
        r, g, b = colorsys.hls_to_rgb(float(m.group(1)) / 360 % 1, float(m.group(3)) / 100, float(m.group(2)) / 100)
        return round(r * 255), round(g * 255), round(b * 255)
    return None


def luminance(c) -> float:
    def ch(x):
        x /= 255
        return x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4
    return 0.2126 * ch(c[0]) + 0.7152 * ch(c[1]) + 0.0722 * ch(c[2])


def contrast(a, b) -> float:
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def _first_color(v: str, vars_) -> Optional[Tuple[int, int, int]]:
    for tok in re.findall(r"var\([^)]*\)|#[0-9a-fA-F]{3,8}|rgba?\([^)]*\)|hsla?\([^)]*\)|[a-zA-Z]+", v):
        c = parse_color(tok, vars_)
        if c:
            return c
    return None


# ── JS ─────────────────────────────────────────────────────────────────────────────────────────────
SEL_CALL = re.compile(r"""(?P<fn>querySelectorAll|querySelector|closest|matches)\(\s*(?P<q>['"`])(?P<sel>[^'"`]+)(?P=q)""")
ID_CALL = re.compile(r"""getElementById\(\s*(['"`])([\w-]+)\1""")
CLASSLIST = re.compile(r"""classList\.(add|remove|toggle|contains|replace)\(([^)]*)\)""")
ASSIGN = re.compile(r"""(?:const|let|var)\s+(\w+)\s*=\s*[^;\n]*?(?:querySelector|getElementById|closest)\(""")


def _selector_parts(sel: str) -> Tuple[Set[str], Set[str]]:
    s = re.sub(r"\([^)]*\)", "", sel)                       # drop :not(...) / :nth-child(...) arguments
    return set(re.findall(r"\.([\w-]+)", s)), set(re.findall(r"#([\w-]+)", s))


def _is_guarded(js: str, var: str, from_line: int, lines: List[str]) -> bool:
    tail = "\n".join(lines[from_line - 1:])
    return bool(re.search(rf"(if\s*\(\s*!?\s*{re.escape(var)}\b|\b{re.escape(var)}\s*(&&|\?\.|\?\s)|if\s*\(\s*{re.escape(var)}\s*\)|"
                          rf"!\s*{re.escape(var)}\b|{re.escape(var)}\s*(===|!==|==|!=)\s*null)", tail))


def _created_classes(js: str) -> Set[str]:
    """Classes JS creates itself (so a selector for them is not 'missing from the HTML')."""
    out = set()
    for m in re.finditer(r"className\s*=\s*['\"`]([^'\"`]+)|class=\\?['\"]([^'\"]+)|classList\.add\(([^)]*)\)", js):
        blob = " ".join(g for g in m.groups() if g)
        out.update(re.findall(r"[\w-]+", blob))
    # `toast-${type}` leaves the prefix 'toast-': a class assembled at run time, not one named here
    return {c for c in out if not c.endswith("-")}


LANDMARK_RX = re.compile(r"<(header|footer|nav)\b([^>]*)>(.*?)</\1\s*>", re.S | re.I)
CHILD_RX = re.compile(r"<(?!/)(?!(?:br|hr|meta|link|img|input|source|path|circle|line|rect|svg|span|em|strong|a\b)"
                      r")([a-zA-Z][\w-]*)\b([^>]*)>", re.S)
ROW_PROPS = ("display:flex", "display:grid", "display:inline-flex", "display:inline-grid")


def _decls_for(rules_by_file, tag: str, classes) -> str:
    """Declarations that apply to this one element outside a media query: `tag`, `.cls`, `tag.cls`.
    Normalised to 'prop:value;...' with no spaces, for substring tests."""
    want = {tag.lower()} | {f".{c.lower()}" for c in classes} | {f"{tag.lower()}.{c.lower()}" for c in classes}
    out = []
    for rules in rules_by_file.values():
        for r in rules:
            if r.media:
                continue
            if any(p.strip().lower() in want for p in (r.selector or "").split(",")):
                out += [f"{k.strip().lower()}:{v.strip().lower()}" for k, v, _ in r.decls]
    return ";".join(out).replace(" ", "")


def _stacked_header(html_text: str, rules_by_file) -> List[Finding]:
    """A <header>/<nav> whose own children are block elements with no flex/grid anywhere.

    They then stack one per line, flush against the viewport edge with no container width - the
    logo on one row, the links on the next, the buttons on a third."""
    out: List[Finding] = []
    for m in LANDMARK_RX.finditer(html_text or ""):
        tag, attrs, inner = m.group(1).lower(), m.group(2), m.group(3)
        kids = []                                    # direct element children: (tag, [classes])
        for c in CHILD_RX.finditer(inner):
            before = inner[:c.start()]
            if len(re.findall(r"<(?!/)[a-zA-Z]", before)) == len(re.findall(r"</[a-zA-Z]", before)):
                kids.append((c.group(1).lower(),
                             " ".join(re.findall(r"class\s*=\s*[\"']([^\"']+)[\"']", c.group(2))).split()))
        if len(kids) < 2:
            continue
        # The ROW must be the landmark itself. A child being a flex container of its own says
        # nothing about how the landmark places its children.
        own = " ".join(re.findall(r"class\s*=\s*[\"']([^\"']+)[\"']", attrs)).split()
        if any(p in _decls_for(rules_by_file, tag, own) for p in ROW_PROPS):
            continue
        line = (html_text[:m.start()].count("\n") + 1)
        out.append(Finding("index.html", line,
                           f"<{tag}> has {len(kids)} block-level children ({', '.join(k for k, _ in kids[:4])}) "
                           f"but no display:flex/grid of its own, so they stack one per line",
                           f"give the {tag}'s row `display: flex; align-items: center; "
                           f"justify-content: space-between` (and a .container for the max width), or the items "
                           f"stack one per line against the left edge", code="layout-stacked"))
    return out[:3]


JS_KEYWORDS = {
    "if", "else", "for", "while", "do", "switch", "case", "default", "break", "continue", "return", "function",
    "class", "extends", "super", "new", "delete", "typeof", "instanceof", "in", "of", "this", "true", "false",
    "null", "undefined", "var", "let", "const", "try", "catch", "finally", "throw", "void", "yield", "await",
    "async", "static", "get", "set", "import", "export", "from", "as", "with", "debugger", "arguments"}
JS_GLOBALS = {
    "window", "document", "console", "navigator", "location", "history", "screen", "performance", "crypto",
    "localStorage", "sessionStorage", "globalThis", "self", "top", "parent", "frames", "name", "closed",
    "Math", "JSON", "Date", "Array", "Object", "String", "Number", "Boolean", "RegExp", "Promise", "Symbol",
    "Set", "Map", "WeakMap", "WeakSet", "Proxy", "Reflect", "BigInt", "Intl", "Error", "TypeError",
    "RangeError", "SyntaxError", "ReferenceError", "NaN", "Infinity", "isNaN", "isFinite", "parseInt",
    "parseFloat", "encodeURIComponent", "decodeURIComponent", "encodeURI", "decodeURI", "structuredClone",
    "fetch", "Headers", "Request", "Response", "AbortController", "FormData", "URL", "URLSearchParams",
    "setTimeout", "setInterval", "clearTimeout", "clearInterval", "queueMicrotask",
    "requestAnimationFrame", "cancelAnimationFrame", "requestIdleCallback", "matchMedia", "getComputedStyle",
    "IntersectionObserver", "MutationObserver", "ResizeObserver", "DOMParser", "XMLHttpRequest", "WebSocket",
    "Element", "HTMLElement", "Node", "NodeList", "Event", "CustomEvent", "KeyboardEvent", "MouseEvent",
    "Image", "Audio", "Video", "Blob", "File", "FileReader", "Notification", "Worker", "CSS", "customElements",
    "alert", "confirm", "prompt", "scrollTo", "scrollBy", "open", "close", "print", "postMessage",
    "module", "exports", "require", "process", "define",
    "Motion", "gsap", "ScrollTrigger", "anime", "Swiper", "Chart", "L", "THREE", "lucide", "feather", "AOS"}
IDENT = r"[A-Za-z_$][\w$]*"


def _js_code_only(src: str) -> str:
    """The script with comments and the inside of strings blanked, so scans never read them as code.

    Template literals keep their ${...} expressions as code (they ARE code) and blank only the text around
    them, at any depth: `${ok ? `<div data-id="${id}">` : ''}` must not leave `div`, `data` or `id` looking
    like identifiers. `exprs` holds the brace depth of each open ${...}."""
    src = src or ""
    out, i, n = [], 0, len(src)
    exprs: List[int] = []
    in_tpl = False
    while i < n:
        if in_tpl:                                       # inside the text part of a template literal
            c = src[i]
            if c == "\\":
                out.append("".join(ch if ch == "\n" else " " for ch in src[i:i + 2]))
                i += 2
            elif c == "`":
                out.append("`")
                i += 1
                in_tpl = False
            elif src.startswith("${", i):
                out.append(" (")
                i += 2
                exprs.append(0)
                in_tpl = False
            else:
                out.append(c if c == "\n" else " ")
                i += 1
            continue
        c = src[i]
        if c == "`":
            out.append("`")
            i += 1
            in_tpl = True
            continue
        if exprs and c == "{":
            exprs[-1] += 1
        elif exprs and c == "}":
            if exprs[-1] == 0:                           # the end of a ${...}: back into the template text
                exprs.pop()
                out.append(")")
                i += 1
                in_tpl = True
                continue
            exprs[-1] -= 1
        if src.startswith("//", i):
            j = src.find("\n", i)
            j = n if j < 0 else j
            out.append(" " * (j - i))
            i = j
        elif src.startswith("/*", i):
            j = src.find("*/", i + 2)
            j = n if j < 0 else j + 2
            out.append("".join(ch if ch == "\n" else " " for ch in src[i:j]))
            i = j
        elif c in "\"'":
            j, q = i + 1, c
            while j < n:
                if src[j] == "\\":
                    j += 2
                    continue
                if src[j] == q or (src[j] == "\n" and q != "`"):
                    break
                j += 1
            j = min(j + 1, n)
            out.append(c + "".join(ch if ch == "\n" else " " for ch in src[i + 1:j]))
            i = j
        else:
            out.append(c)
            i += 1
    return "".join(out)


def _declared_names(code: str) -> Set[str]:
    names: Set[str] = set()
    for m in re.finditer(r"\b(?:const|let|var)\s+([^=;\n]+?)(?:=|;|\n|\bof\b|\bin\b)", code):
        names |= set(re.findall(IDENT, m.group(1)))
    names |= set(re.findall(rf"\bfunction\s*\*?\s*({IDENT})", code))
    names |= set(re.findall(rf"\bclass\s+({IDENT})", code))
    names |= set(re.findall(rf"\bcatch\s*\(\s*({IDENT})", code))
    for m in re.finditer(r"\(([^()]*)\)\s*=>", code):            # arrow params
        names |= set(re.findall(IDENT, m.group(1)))
    # (?:IDENT)? : the name is optional - `IDENT?` would only make IDENT's last `*` lazy, and every
    # anonymous `function (task, i) {...}` callback's parameters were then reported as undeclared
    for m in re.finditer(rf"\bfunction\s*\*?\s*(?:{IDENT})?\s*\(([^()]*)\)", code):
        names |= set(re.findall(IDENT, m.group(1)))
    names |= set(re.findall(rf"(?:^|[(,{{\s])({IDENT})\s*=>", code, re.M))   # single-param arrow
    for m in re.finditer(rf"(?:^|[\s;{{}}])(?:get\s+|set\s+|async\s+|\*\s*)?({IDENT})\s*\(([^()]*)\)\s*\{{",
                         code, re.M):                                        # class / object methods
        if m.group(1) in ("if", "for", "while", "switch", "catch", "with", "return"):
            continue                                     # `if (a && b) {` is a test, not a definition
        names.add(m.group(1))
        names |= set(re.findall(IDENT, m.group(2)))
    names |= set(re.findall(rf"\bimport\s+(?:\*\s+as\s+)?({IDENT})", code))
    return names - JS_KEYWORDS


def undefined_identifiers(src: str) -> List[Tuple[str, int]]:
    """[(name, line)] for identifiers this file uses but never declares, and that are not browser
    globals. One of these throws a ReferenceError on load and kills every line after it."""
    code = _js_code_only(src)
    declared = _declared_names(code) | JS_KEYWORDS | JS_GLOBALS
    seen, out = set(), []
    for m in re.finditer(rf"(?<![.\w$]){IDENT}", code):
        name = m.group(0)
        if name in declared or name in seen:
            continue
        rest = code[m.end():m.end() + 2]
        if rest[:1] == ":" or (rest[:1].isspace() and rest[1:2] == ":"):   # object key / label
            continue
        if re.match(rf"\s*{IDENT}", code[m.end():]):      # `new Foo`, `class X extends Y` handled by globals
            continue
        seen.add(name)
        out.append((name, code[:m.start()].count("\n") + 1))
    return out[:6]


def _repeated_blocks(src: str) -> List[Tuple[int, str]]:
    """(line, description) for each top-level block that repeats earlier code in the same file.

    An append step that resends the whole script leaves the page registering every listener twice
    or more: the cart then counts one click as four. Names and comments differ between the copies,
    so the comparison is on normalised code."""
    import file_mode
    blocks = file_mode._top_blocks(src)
    if len(blocks) < 2:
        return []
    out, seen, pos, ready = [], [], 0, 0
    for b in blocks:
        start, pos = pos, pos + len(b)
        nb = file_mode._norm_js(b)
        if len(nb) < 120:                                 # too small to judge
            continue
        line = src[:start].count("\n") + 1
        # A second top-level DOMContentLoaded handler is the signature of a re-appended script:
        # the copies are rewritten (different names, different order), so text similarity alone
        # misses them, but the page still runs every listener in each copy.
        if re.search(r"addEventListener\(\s*['\"]DOMContentLoaded", b):
            ready += 1
            if ready > 1:
                out.append((line, f"DOMContentLoaded handler (number {ready} in this file)"))
                continue
        if any(nb == s or file_mode._similar(nb, s) >= file_mode.JS_DUP_RATIO for s in seen):
            head = re.sub(r"\s+", " ", b.strip())[:40]
            out.append((line, f"block ({head}...)"))
        else:
            seen.append(nb)
    return out[:4]


def js_syntax(path: Path) -> Optional[str]:
    node = shutil.which("node")
    if node:
        try:
            r = subprocess.run([node, "--check", str(path)], capture_output=True, text=True, timeout=20)
            if r.returncode != 0:
                return (r.stderr or r.stdout).strip().splitlines()[0][:200]
            return None
        except (OSError, subprocess.SubprocessError):
            pass
    prob = write_guard.truncation_problem(path.name, path.read_text(encoding="utf-8", errors="replace"))
    return prob or None


# ── the lint ────────────────────────────────────────────────────────────────────────────────────────
def _html_elements(html_text: str) -> list:
    """[(tag, id, classes, parent_index)] for every element, in document order."""
    from html.parser import HTMLParser
    VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
    els, stack = [], []

    class P(HTMLParser):
        def handle_starttag(self, tag, attrs):
            a = dict(attrs)
            els.append((tag, a.get("id") or "", set((a.get("class") or "").split()), stack[-1] if stack else -1))
            if tag not in VOID:
                stack.append(len(els) - 1)

        def handle_endtag(self, tag):
            for k in range(len(stack) - 1, -1, -1):
                if els[stack[k]][0] == tag:
                    del stack[k:]
                    break
    P().feed(html_text)
    return els


def _matches(el, sel: str) -> bool:
    tag, eid, classes, _ = el
    m = re.fullmatch(r"([a-zA-Z][\w-]*)?((?:[#.][\w-]+)*)", sel.strip())
    if not m:
        return False
    if m.group(1) and m.group(1).lower() != tag:
        return False
    for kind, name in re.findall(r"([#.])([\w-]+)", m.group(2)):
        if (kind == "#" and eid != name) or (kind == "." and name not in classes):
            return False
    return True


NESTED_ASSIGN = re.compile(r"(?:const|let|var)\s+(\w+)\s*=\s*document\.(?:getElementById\(\s*['\"]([\w-]+)['\"]\s*\)|"
                           r"querySelector\(\s*['\"]([^'\"]+)['\"]\s*\))")


def _nested_lookup_checks(name: str, src: str, html_text: str) -> List[Finding]:
    """`el.querySelector(sel)` where el ITSELF matches sel and has no descendant that does -> always null.
    (e.g. #nav-menu is also .nav-links, so navMenu.querySelector('.nav-links') returns null.)"""
    els = _html_elements(html_text)
    out = []

    def descendants(i):
        kids, frontier = [], {i}
        for k, e in enumerate(els):
            if e[3] in frontier:
                kids.append(k)
                frontier.add(k)
        return kids
    for m in NESTED_ASSIGN.finditer(src):
        var, eid, sel = m.group(1), m.group(2), m.group(3)
        idx = next((k for k, e in enumerate(els) if (eid and e[1] == eid) or (sel and _matches(e, sel))), None)
        if idx is None:
            continue
        for c in re.finditer(rf"\b{re.escape(var)}\??\.querySelector(All)?\(\s*['\"]([^'\"]+)['\"]", src):
            inner = c.group(2)
            if _matches(els[idx], inner) and not any(_matches(els[k], inner) for k in descendants(idx)):
                ln = src[:c.start()].count("\n") + 1
                what = f"#{eid}" if eid else sel
                out.append(Finding(name, ln, f"{var}.querySelector{c.group(1) or ''}('{inner}') is always "
                                   f"{'empty' if c.group(1) else 'null'}: {what} itself is '{inner}' and has no "
                                   f"descendant matching it", f"use {var} directly instead of looking inside it",
                                   code="js-nested-self"))
    return out


RANDOM_IMG = re.compile(r"(?:picsum\.photos|source\.unsplash\.com|loremflickr\.com|placekitten\.com|placeimg\.com|"
                        r"dummyimage\.com|via\.placeholder\.com|placehold\.co)", re.I)
SCRIPT_SRC_RX = re.compile(r"""<script\b[^>]*\bsrc\s*=\s*['"]([^'"]+)['"]""", re.I)
FILTER_ATTR = re.compile(r"""data-(?:filter|category|cat)\s*=\s*['"]([^'"]+)['"]""", re.I)
CATEGORY_FIELD = re.compile(r"""\bcategory\s*:\s*['"`]([^'"`]{1,40})['"`]""")
COMPOUND = re.compile(r"\.([A-Za-z_][\w-]*)\.([A-Za-z_][\w-]*)")
THEME_CLASS = re.compile(r"(?:dark|light)(?:-mode|-theme)?|theme-(?:dark|light)")
STATE_ONLY = re.compile(r"(?:js|is|has)-[\w-]+|hidden|active|open|show|shown|visible|selected|expanded")
# declarations that make content invisible on the page (display:none is left out: menus and dialogs use it
# legitimately, and a reveal for those is usually a media query this check cannot read)
HIDES_CONTENT = re.compile(r"(?:^|;)\s*(?:opacity\s*:\s*0(?:\.0*)?\s*(?:;|$)|visibility\s*:\s*hidden)", re.I | re.M)


def _contract_checks(ws: Path, html_text: str, h, css_text: Dict[str, str], js_text: Dict[str, str]) -> List[Finding]:
    """The contracts BETWEEN files that a per-file check cannot see (each one broke a real build): the page loads
    its scripts; classes the script builds are styled; state classes the CSS waits for are set by the script;
    filter tabs match the data's categories; no random photo services."""
    out: List[Finding] = []
    all_css = "\n".join(css_text.values())
    js_all = "\n".join(js_text.values())
    css_name = sorted(css_text)[0] if css_text else ""
    bundled = (ws / "package.json").is_file()
    # 1. every page script is loaded
    if h is not None and js_text and not bundled:
        loaded = {Path(s.split("?")[0]).name for s in SCRIPT_SRC_RX.findall(html_text)}
        for name in sorted(js_text):
            if name.endswith((".min.js", ".config.js")) or name in loaded:
                continue
            out.append(Finding("index.html", 1, f"{name}: never loaded - index.html has no <script src=\"{name}\">, "
                               "so none of its features run", f'add <script src="{name}" defer></script> before </body>',
                               code="js-not-loaded"))
    # 2. classes the script builds (className =, class="..." in templates, classList.add) are styled
    if css_text and js_text:
        html_classes = set(h.classes) if h is not None else set()
        missing: List[Tuple[str, str]] = []
        for name, src in js_text.items():
            for cls in sorted(_created_classes(src)):
                if cls in html_classes or STATE_ONLY.fullmatch(cls) or any(c == cls for c, _ in missing) \
                        or re.match(r"(?:language|lang|hljs|token)-", cls) \
                        or re.search(rf"\.{re.escape(cls)}(?![\w-])", all_css):
                    continue
                missing.append((cls, name))
        for cls, name in missing[:10]:
            out.append(Finding(css_name, css_text[css_name].count("\n") + 1,
                               f"{name}: builds elements with class '{cls}' but {css_name} has no .{cls} rule "
                               "(they render unstyled)", f"append .{cls} {{ ... }} matching the design",
                               code="css-missing-class"))
    # 3. state classes the CSS depends on are actually set by the script
    if css_text and js_text:
        reported = set()
        bare = re.sub(r"/\*.*?\*/|@import[^;]*;|url\([^)]*\)|\"[^\"\n]*\"|'[^'\n]*'", "", all_css, flags=re.S)
        selectors = " , ".join(s for s in re.findall(r"([^{};]+)\{", bare) if not s.strip().startswith("@"))
        for m in COMPOUND.finditer(selectors):
            base, state = m.group(1), m.group(2)
            if state in reported or (h is not None and state in h.classes) or re.fullmatch(r"\d.*", state):
                continue
            if re.search(rf"""['"`\s.]{re.escape(state)}['"`\s]""", js_all):
                continue
            reported.add(state)
            out.append(Finding(sorted(js_text)[0], 1, f"{css_name} styles '.{base}.{state}', but no script ever adds "
                               f"the class '{state}', so that state (e.g. an open modal) never appears",
                               f"add el.classList.add('{state}') where it opens and remove it where it closes",
                               code="js-state-missing"))
    # 4. filter tabs match the data's categories (compared the way pages filter: case-insensitive equality)
    if html_text and js_all:
        cats = {c.strip().lower() for c in CATEGORY_FIELD.findall(js_all)}
        cat_file = next((n for n, src in js_text.items() if CATEGORY_FIELD.search(src)), "the script")
        if cats:
            for m in FILTER_ATTR.finditer(html_text):
                val = m.group(1).strip().lower()
                if val in ("all", "*", "") or val in cats:
                    continue
                out.append(Finding("index.html", html_text[:m.start()].count("\n") + 1,
                                   f"filter '{m.group(1)}' matches none of the categories in "
                                   f"{cat_file}: ({', '.join(sorted(cats))}), so that tab always shows an empty list",
                                   "use exactly the categories in the data for the tabs", code="filter-data"))
    # 5b. content the stylesheet hides by default that nothing ever reveals
    #     (.fade-in { opacity: 0 } + .fade-in.visible { opacity: 1 }, while the script observes .reveal: every
    #     one of those sections stays invisible, and check 3 above misses it because some OTHER element's
    #     script does use the word 'visible')
    if h is not None and css_text:
        reported = set()
        for name, css in css_text.items():
            for _gap, rule in autofix.split_rules(css)[0]:
                m = autofix.RULE_HEAD.match(rule.strip())
                if not m or m.group(1).strip().startswith("@"):
                    continue
                body = rule[rule.index("{") + 1:rule.rindex("}")] if "{" in rule and "}" in rule else ""
                if not HIDES_CONTENT.search(body):
                    continue
                for part in m.group(1).split(","):
                    cm = re.fullmatch(r"\.([A-Za-z_][\w-]*)", part.strip())
                    cls = cm.group(1) if cm else ""
                    if not cls or cls in reported or cls not in h.classes:
                        continue
                    # revealed by the page itself (hover/focus/checked/target/media query), or by a script that
                    # knows about this class at all - either is enough; we only report the hopeless case
                    if re.search(rf"\.{re.escape(cls)}(?![\w-])\s*[:\[]", css) or \
                            re.search(rf"""['"`.\s]{re.escape(cls)}['"`\s]""", js_all):
                        continue
                    reported.add(cls)
                    out.append(Finding(name, css[:css.index(rule)].count("\n") + 1 if rule in css else 1,
                                       f"elements with class '{cls}' are hidden by this rule and nothing ever "
                                       f"reveals them: no script mentions '{cls}', so that content never appears",
                                       f"either drop the hiding declaration, or have the script add the class "
                                       f"that reveals .{cls}", code="css-hidden-forever"))
    # 5. no random photo services (an unrelated picture on every load)
    for name, src in [("index.html", html_text)] + list(js_text.items()) + list(css_text.items()):
        mm = RANDOM_IMG.search(src or "")
        if mm:
            out.append(Finding(name, src[:mm.start()].count("\n") + 1,
                               f"uses a random photo service ({mm.group(0)}): it shows an unrelated picture",
                               "use a CSS gradient in the palette (or the engine's images) instead", code="random-image"))
    return out


def lint_project(ws, only_files: Optional[List[str]] = None, final: bool = False) -> List[Finding]:
    """Lint index.html + *.css + *.js in `ws`. `only_files` keeps findings that must be fixed in those files.
    `final=True` also reports references to files that do not exist yet (use after all files are written)."""
    ws = Path(ws)
    out: List[Finding] = []
    html_p = ws / "index.html"
    html_text = html_p.read_text(encoding="utf-8", errors="replace") if html_p.is_file() else ""
    h = parse_html(html_text) if html_text else None
    css_files = sorted(p for p in ws.glob("*.css") if p.is_file())
    js_files = sorted(p for p in ws.glob("*.js") if p.is_file())
    css_text = {p.name: p.read_text(encoding="utf-8", errors="replace") for p in css_files}
    js_text = {p.name: p.read_text(encoding="utf-8", errors="replace") for p in js_files}

    # HTML
    if html_text:
        end = re.search(r"</html\s*>", html_text, re.I)
        after = html_text[end.end():].strip() if end else ""
        if after:
            out.append(Finding("index.html", html_text[:end.end()].count("\n") + 1,
                               f"{len(after)} characters of markup come after </html> "
                               f"(starting with {after[:60].strip()!r})",
                               "move it inside <body>, or delete it if the page already has that section",
                               code="html-after-end"))
    if h:
        for ln, msg in h.errors[:6]:
            out.append(Finding("index.html", ln, f"HTML error: {msg}", "fix the markup nesting", code="html"))
        if final:
            for ln, ref in h.refs:
                if re.match(r"^(https?:|//|mailto:|tel:|data:|#|javascript:)", ref):
                    continue
                if not (ws / ref.split("#")[0].split("?")[0]).exists():
                    out.append(Finding("index.html", ln, f"references {ref} which does not exist",
                                       "create the file or use an inline SVG / CSS gradient instead", code="ref"))

    # CSS
    all_rules: List[Rule] = []
    var_defs: Dict[str, str] = {}
    # while a build runs the base kit (tokens + layout) lives in .tandem/kit and the page links it from there:
    # its custom properties are defined for the page even though the file is not at the root
    for kit_css in sorted((ws / ".tandem" / "kit").glob("*.css")) if (ws / ".tandem" / "kit").is_dir() else []:
        try:
            for r in parse_css(kit_css.read_text(encoding="utf-8", errors="replace"))[0]:
                for prop, val, _ln in r.decls:
                    if prop.startswith("--"):
                        var_defs.setdefault(prop, val)
        except OSError:
            pass
    loaded_fonts: Set[str] = set(h.fonts) if h else set()
    for name, css in css_text.items():
        rules, problems = parse_css(css)
        for ln, msg, hint in problems:
            out.append(Finding(name, ln, f"CSS error: {msg}", hint, code="css"))
        for m in re.finditer(r"@font-face\s*\{[^}]*font-family\s*:\s*['\"]?([^;'\"}]+)", css, re.I):
            loaded_fonts.add(m.group(1).strip().lower())
        for r in rules:
            for prop, val, ln in r.decls:
                if prop.startswith("--"):
                    var_defs[prop] = val
        for r in rules:
            for prop, val, ln in r.decls:
                p = prop.lower()
                if not p.startswith(("--", "-webkit-", "-moz-", "-ms-", "-o-")) and p not in KNOWN_PROPS:
                    near = difflib.get_close_matches(p, KNOWN_PROPS, 1, 0.75)
                    out.append(Finding(name, ln, f"unknown CSS property '{prop}'",
                                       f"did you mean '{near[0]}'?" if near else "remove it", code="css-prop"))
                flat = _strip_calc(val)
                if re.search(r"\)\s*\*\s*[\d.]+|[\d.]+\s*\*\s*var\(|var\([^)]*\)\s*\*", flat):
                    out.append(Finding(name, ln, f"invalid value '{prop}: {val[:50]}': arithmetic outside calc()",
                                       f"write {prop}: calc({val[:40].replace(';', '')})", code="css-calc"))
                if val.count("(") != val.count(")"):
                    out.append(Finding(name, ln, f"unbalanced parentheses in '{prop}: {val[:40]}'", "close the )", code="css"))
                import autofix
                why = autofix.invalid_reason(prop, val)
                if why and "var()" not in why:
                    out.append(Finding(name, ln, f"invalid value '{prop}: {autofix.sanitize(val)[0][:50]}': {why}",
                                       "the engine drops it; use a token or a plain CSS value", code="css-invalid"))
        first_rule = re.search(r"^[^@\s/][^{;]*\{", re.sub(r"/\*.*?\*/", "", css, flags=re.S), re.M)
        for m in re.finditer(r"@import[^;]+;", css):
            if first_rule and css.find(m.group(0)) > css.find(first_rule.group(0)):
                out.append(Finding(name, css[:m.start()].count("\n") + 1, "@import after other rules is ignored by "
                                   "the browser", "move it to the top of the file", code="css-import"))
    rules_by_file = {name: parse_css(css)[0] for name, css in css_text.items()}
    for name, rules in rules_by_file.items():
        for r in rules:
            for prop, val, ln in r.decls:
                for m in re.finditer(r"var\(\s*(--[\w-]+)\s*(,)?", val):
                    if m.group(1) not in var_defs and not m.group(2):
                        out.append(Finding(name, ln, f"var({m.group(1)}) is not defined",
                                           f"define {m.group(1)} in :root or add a fallback", code="css-var"))
                if prop.lower() == "font-family":
                    fams = [f.strip().strip("'\"") for f in val.split(",")]
                    first = fams[0].lower() if fams else ""
                    has_generic = any(f.lower() in GENERIC_FONTS for f in fams)
                    if first and first not in GENERIC_FONTS and first not in SYSTEM_FONTS and not first.startswith("var(") \
                            and first not in loaded_fonts:
                        out.append(Finding(name, ln, f"font '{fams[0]}' is not loaded",
                                           "add a <link> / @font-face for it, or use a system font stack",
                                           "warn" if has_generic else "error", "font"))

    # the same selector written twice in one file: two sources of truth, and the later one quietly wins
    for name, css in css_text.items():
        seen_sel: Dict[str, Tuple[int, Set[str]]] = {}
        for r in rules_by_file.get(name, []):
            # a rule inside @media overriding the same selector is intended, so the media query is part of the key
            sel = (r.media or "") + "|" + re.sub(r"\s+", " ", (r.selector or "").strip()).lower()
            props = {p.lower() for p, _v, _l in r.decls}
            if not (r.selector or "").strip() or sel.startswith("|@") or not props:
                continue
            ln = r.decls[0][2] if r.decls else 1
            if sel in seen_sel:
                first_ln, first_props = seen_sel[sel]
                clash = sorted(props & first_props)
                if clash:
                    # warn, never error: autofix.dedupe_css repairs this in code on the next write or fix
                    # round, so failing the step on it only burns the model's retries (it cannot do it by hand).
                    out.append(Finding(name, ln, f"'{r.selector.strip()}' is defined again here (first at line "
                                                 f"{first_ln}) and sets {', '.join(clash[:4])} a second time",
                                       "keep ONE rule per selector: merge the two, so the value has a single "
                                       "source of truth", "warn", "css-dup-selector"))
                seen_sel[sel] = (first_ln, first_props | props)
            else:
                seen_sel[sel] = (ln, props)

    # a landmark whose children just stack: the header items end up on three lines, flush left
    if h and css_text:
        out += _stacked_header(html_text, rules_by_file)

    if html_text and js_text:                        # Motion One calls with no library tag: nothing animates
        import motion_web
        msg = motion_web.missing_tag_finding(html_text, js_text)
        if msg:
            out.append(Finding("index.html", 1, msg,
                               f"add {motion_web.TAG} in <head> (the engine normally does this)",
                               code="motion-missing"))

    # inline style="..." in the markup uses the same tokens, and is just as broken when they are missing
    if html_text and var_defs:
        for m in re.finditer(r"\bstyle\s*=\s*\"([^\"]*)\"|\bstyle\s*=\s*'([^']*)'", html_text):
            for v in re.finditer(r"var\(\s*(--[\w-]+)\s*(,)?", m.group(1) or m.group(2) or ""):
                if v.group(1) not in var_defs and not v.group(2):
                    out.append(Finding("index.html", html_text[:m.start()].count("\n") + 1,
                                       f"inline style uses var({v.group(1)}), which is not defined",
                                       f"use a token that exists, or define {v.group(1)} in :root",
                                       code="css-var"))

    # CSS <-> HTML
    all_css = "\n".join(css_text.values())
    js_all = "\n".join(js_text.values())
    if h and css_text:
        hooks = set()
        for src in js_text.values():
            for m in SEL_CALL.finditer(src):
                hooks |= _selector_parts(m.group("sel"))[0]
            for m in CLASSLIST.finditer(src):
                hooks |= set(re.findall(r"['\"`]([\w-]+)['\"`]", m.group(2)))
        first_css = sorted(css_text)[0]
        undefined = [(c, ln) for c, ln in h.classes.items()
                     if not re.search(rf"\.{re.escape(c)}(?![\w-])", all_css) and c not in hooks]
        for c, ln in undefined[:12]:
            out.append(Finding(first_css, 1, f"class '{c}' (index.html:{ln}) has no rule in {first_css}",
                               f"add .{c} {{ ... }}", code="css-missing-class"))

    # JS
    for name, src in js_text.items():
        lines = src.split("\n")
        bad = js_syntax(ws / name)
        if bad:
            out.append(Finding(name, 1, f"JavaScript syntax error: {bad}", "fix the syntax", code="js-syntax"))
        for nm, ln in undefined_identifiers(src):
            out.append(Finding(name, ln, f"'{nm}' is used here but never declared in {name}",
                               "declare it, or delete the code that uses it: a ReferenceError here stops "
                               "the whole file, so nothing below this line runs", code="js-undef"))
        for ln, what in _repeated_blocks(src):
            out.append(Finding(name, ln, f"this {what} is a repeat of code earlier in the file",
                               "delete the duplicate: every listener it registers runs twice, so one click "
                               "counts twice", code="js-duplicate"))
        created = _created_classes(src)
        # ids the scripts create themselves (markup in a template / innerHTML, or el.id = '...'): they exist
        # once that code has run, so a lookup of them is not a missing element
        js_ids = set(re.findall(r"""\bid\s*=\s*\\?["']([\w-]+)""", js_all)) | \
            set(re.findall(r"""\.id\s*=\s*["'`]([\w-]+)""", js_all))
        guarded_vars = {}
        for i, line in enumerate(lines, 1):
            m = ASSIGN.search(line)
            if m:
                guarded_vars[i] = m.group(1)
        if h is not None:
            for i, line in enumerate(lines, 1):
                for m in SEL_CALL.finditer(line):
                    fn, sel = m.group("fn"), m.group("sel")
                    classes, ids = _selector_parts(sel)
                    missing = [f".{c}" for c in classes if c not in h.classes and c not in created] + \
                              [f"#{d}" for d in ids if d not in h.ids and d not in js_ids]
                    if not missing:
                        continue
                    chained = bool(re.search(r"\)\s*\.(addEventListener|classList|style|textContent|innerHTML|setAttribute|focus)", line[m.end():m.end() + 40]))
                    optional = "?." in line[m.end():m.end() + 6]
                    var = guarded_vars.get(i)
                    guarded = optional or (var and _is_guarded(src, var, i, lines))
                    if fn == "querySelectorAll" or guarded:
                        sev = "warn"
                    else:
                        sev = "error"
                    out.append(Finding(name, i, f"'{missing[0]}' not found in index.html"
                                       + ("" if sev == "error" else " (guarded, so it will not crash)"),
                                       "add the element to index.html or guard the null with `if (el)`", sev, "js-selector"))
                for m in ID_CALL.finditer(line):
                    if m.group(2) not in h.ids and m.group(2) not in js_ids:
                        var = guarded_vars.get(i)
                        guarded = "?." in line[m.end():m.end() + 6] or (var and _is_guarded(src, var, i, lines))
                        out.append(Finding(name, i, f"'#{m.group(2)}' not found in index.html"
                                           + (" (guarded)" if guarded else ""),
                                           "add the element to index.html or guard the null with `if (el)`",
                                           "warn" if guarded else "error", "js-selector"))
        if html_text:
            out += _nested_lookup_checks(name, src, html_text)
        if css_text:
            seen = set()
            for i, line in enumerate(lines, 1):
                for m in CLASSLIST.finditer(line):
                    for cls in re.findall(r"['\"`]([\w-]+)['\"`]", m.group(2)):
                        if cls in seen or re.search(rf"\.{re.escape(cls)}(?![\w-])", all_css):
                            continue
                        if THEME_CLASS.fullmatch(cls) and "data-theme" in all_css:
                            # engine-owned themes switch on <html data-theme>; a .dark rule would be junk
                            if cls not in seen:
                                seen.add(cls)
                                out.append(Finding(name, i, f"toggles class '{cls}' for the theme, but the theme is "
                                                   "switched by <html data-theme>", "remove the class toggle; set "
                                                   "document.documentElement.dataset.theme instead", "warn", "js-theme"))
                            continue
                        seen.add(cls)
                        nots = sorted(set(re.findall(r":not\(\.([\w-]+)\)", all_css)))
                        if nots:                     # the CSS already has a state convention: the JS is wrong
                            out.append(Finding(name, i, f"toggles class '{cls}' but no CSS rule uses .{cls}",
                                               f"CSS uses :not(.{nots[0]}) for this state: toggle '{nots[0]}' in JS",
                                               code="js-class-unused"))
                        else:                        # the fix is a missing CSS rule: route it to the stylesheet
                            css_name = sorted(css_text)[0]
                            out.append(Finding(css_name, css_text[css_name].count("\n") + 1,
                                               f"{name}:{i} toggles class '{cls}' but {css_name} has no .{cls} rule",
                                               f"append a rule that styles the open/active state, e.g. "
                                               f"`<the element>.{cls} {{ display: block }}`", code="js-class-unused"))

    out += _contract_checks(ws, html_text, h, css_text, js_text)

    # visual consistency from the CSS alone
    if css_text:
        out += _visual_checks(css_text, rules_by_file, var_defs, h)
    if only_files is not None:
        keep = set(only_files)
        out = [f for f in out if f.file in keep]
    out.sort(key=lambda f: (f.sev != "error", f.file, f.line))
    return out


def _visual_checks(css_text, rules_by_file, var_defs, h) -> List[Finding]:
    out: List[Finding] = []
    flat: List[Tuple[str, Rule]] = [(n, r) for n, rs in rules_by_file.items() for r in rs if not r.media]
    probes = ("body", "header", ".site-header", ".header", "nav", ".nav", ".navbar", ".hero", ".menu-card", ".card", "footer")

    def lookup(sel_names, props):
        for n, r in flat:
            parts = [p.strip() for p in r.selector.split(",")]
            if any(p in sel_names for p in parts):
                for prop, val, ln in r.decls:
                    if prop.lower() in props:
                        return n, ln, val
        return None

    body_color = lookup({"body", "html", ":root"}, {"color"})
    body_bg = lookup({"body", "html"}, {"background", "background-color"})
    for label, names in (("header", {"header", ".site-header", ".header", ".navbar", "nav", ".nav"}),
                         ("hero", {".hero"}), ("footer", {"footer", ".footer"}), ("body", {"body"})):
        own_bg = lookup(names, {"background", "background-color"})
        own_col = lookup(names, {"color"})
        if label != "body" and not (own_bg or own_col):
            continue                      # nothing of its own to check
        bg_src, col_src = own_bg or body_bg, own_col or body_color
        if not bg_src or not col_src:
            continue
        bg, col = _first_color(bg_src[2], var_defs), _first_color(col_src[2], var_defs)
        if bg and col and contrast(bg, col) < 4.5:
            n, ln, _ = own_bg or own_col or body_bg
            out.append(Finding(n, ln, f"{label} background {bg_src[2][:28]} vs text {col_src[2][:28]} has contrast "
                                      f"{contrast(bg, col):.1f}:1 (needs >= 4.5:1)",
                               "use a darker background or lighter text so they differ strongly", code="contrast"))
    # hamburger: must be hidden by default and shown only at small widths
    if h is not None and h.hamburger:
        top = [(n, r) for n, rs in rules_by_file.items() for r in rs if not r.media
               and re.search(r"hamburger|burger|menu-toggle|nav-toggle|menu-btn", r.selector, re.I)]
        shown = [(n, r, ln, v) for n, r in top for p, v, ln in r.decls
                 if p.lower() == "display" and v.strip().lower() not in ("none",)]
        hidden = any(p.lower() == "display" and v.strip().lower() == "none" for n, r in top for p, v, ln in r.decls)
        desk_hide = any(re.search(r"min-width", r.media or "") and any(
            p.lower() == "display" and v.strip().lower() == "none" for p, v, _ in r.decls)
            and re.search(r"hamburger|burger|menu-toggle|nav-toggle|menu-btn", r.selector, re.I)
            for rs in rules_by_file.values() for r in rs)
        if (shown or not hidden) and not desk_hide and top:
            n, r, ln, v = shown[0] if shown else (top[0][0], top[0][1], top[0][1].line, "")
            out.append(Finding(n, ln, "the hamburger button is displayed at desktop widths",
                               "set display:none by default and show it only inside @media (max-width: 768px)",
                               code="hamburger"))
    return out


def format_findings(findings: List[Finding], limit: int = 8) -> str:
    errs = [f for f in findings if f.sev == "error"]
    return "LINT FAILED - fix exactly these:\n" + "\n".join(f"- {f.text()}" for f in errs[:limit])


def explain_null_error(ws, file: str, line: int, message: str) -> str:
    """Turn 'Cannot read properties of null (reading ...)' + file:line into the lint diagnosis."""
    p = Path(ws) / file
    if not p.is_file() or line < 1:
        return message
    lines = p.read_text(encoding="utf-8", errors="replace").split("\n")
    row = lines[line - 1] if line <= len(lines) else ""
    m = re.search(r"(\w+)\s*\??\.\s*(\w+)", row)
    var = m.group(1) if m else ""
    for i in range(line - 1, -1, -1):
        am = re.search(rf"(?:const|let|var)\s+{re.escape(var)}\s*=\s*.*?(?:querySelector|getElementById)\(\s*['\"`]([^'\"`]+)", lines[i]) if var else None
        if am:
            return f"{file}:{line} '{am.group(1)}' (variable {var}, declared line {i + 1}) is null: no such element in index.html (hint: add it or guard with `if ({var})`)"
    return f"{file}:{line} {message} (a querySelector/getElementById on this line returned null)"
