"""Engine-run browser verification (a gate, not a Coder task).

Serves the workspace on localhost, opens index.html at each configured viewport (width x height) in headless Chromium and
runs a fixed table of checks. VERIFIED means the WHOLE table passed. Every failure is mapped to the file
that must change, with a diagnosis (a null-selector exception is traced back to the lint finding)."""
from __future__ import annotations

import functools
import http.server
import re
import socket
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional

import lint

#  Width x height, because a desktop screenshot proves nothing about a phone: a short viewport changes
#  what is above the fold, what a sticky header covers and whether a 100vh hero fits. Overridable in
#  Settings (ui.viewports); ints are still accepted and get a 900px height.
VIEWPORTS = ((375, 812), (390, 844), (768, 1024), (1366, 768), (1920, 1080))
DEFAULT_HEIGHT = 900
MOBILE_MAX = 768          # at or below this width the mobile navigation must be the one on show
DESKTOP_MIN = 1024        # at or above this width the full navigation must be the one on show


def sizes(viewports) -> List[tuple]:
    """Accept (w, h) pairs or bare widths; always return pairs, smallest width first."""
    out = []
    for v in viewports or ():
        if isinstance(v, (tuple, list)) and len(v) >= 2:
            out.append((int(v[0]), int(v[1])))
        else:
            out.append((int(v), DEFAULT_HEIGHT))
    return sorted(set(out))


def configured_viewports() -> List[tuple]:
    """Settings > ui.viewports, as [[w, h], ...]. Falls back to VIEWPORTS."""
    try:
        import settings
        raw = (settings.get().data.get("ui") or {}).get("viewports")
        got = sizes(raw) if raw else []
        return got or sizes(VIEWPORTS)
    except Exception:
        return sizes(VIEWPORTS)



HAMBURGER_SEL = ("#hamburger, .hamburger, .burger, .menu-toggle, .nav-toggle, .menu-btn, button[aria-controls], "
                 "button[aria-label*='menu' i], button[aria-label*='navigation' i]")
MENU_SEL = ("#nav-menu, .nav-menu, .nav-links, .menu-list, .mobile-menu, [data-menu], nav ul, header nav ul, "
            "header ul, #menu-list, .menu")


@dataclass
class Row:
    viewport: int
    check: str
    ok: bool
    detail: str = ""
    file: str = ""                      # the file that most likely owns a failure
    line: int = 0
    advisory: bool = False              # reported (WARN) but does not block VERIFIED (design lint in Simple tier)


@dataclass
class Report:
    rows: List[Row] = field(default_factory=list)
    findings: List[lint.Finding] = field(default_factory=list)
    error: str = ""

    @property
    def passed(self) -> bool:
        return not self.error and bool(self.rows) and all(r.ok or r.advisory for r in self.rows)

    def table(self) -> str:
        if self.error:
            return "VERIFICATION COULD NOT RUN: " + self.error
        out = [f"{'':2}{'px':>5}  {'check':<44} detail"]
        for r in self.rows:
            out.append(f"{'PASS' if r.ok else ('WARN' if r.advisory else 'FAIL'):<4}{r.viewport:>5}  {r.check:<44} {r.detail[:110]}")
        bad = len(self.failures())
        warn = sum(1 for r in self.rows if not r.ok and r.advisory)
        out.append(f"\n{'VERIFIED: all %d blocking checks passed' % (len(self.rows) - warn) if self.passed else 'NOT VERIFIED: %d of %d checks failed' % (bad, len(self.rows))}"
                   + (f" ({warn} design warning(s))" if warn else ""))
        return "\n".join(out)

    def failures(self) -> List[Row]:
        return [r for r in self.rows if not r.ok and not r.advisory]

    def warnings(self) -> List[Row]:
        return [r for r in self.rows if not r.ok and r.advisory]


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class _Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


def _serve(ws: Path):
    port = _free_port()
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), functools.partial(_Quiet, directory=str(ws)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, port


def dom_eval(ws, page_rel: str, js: str, width: int = 375):
    """Evaluate `js` in the real page (served like the verifier does). None when Playwright is unavailable or the
    page fails to load, so callers can fall back to a static check."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return None
    srv, port = _serve(Path(ws))
    try:
        with sync_playwright() as p:
            b = p.chromium.launch(headless=True)
            try:
                page = b.new_page(viewport={"width": width, "height": 800})
                page.goto(f"http://127.0.0.1:{port}/{page_rel}", wait_until="load", timeout=15000)
                return page.evaluate(js)
            finally:
                b.close()
    except Exception:
        return None
    finally:
        srv.shutdown()


def label_of(w: int, h: int) -> str:
    return f"{int(w)}x{int(h)}"


def capture(ws, viewports=((375, 812), (1366, 768)), max_height: int = 6000) -> List[tuple]:
    """Full-page PNG screenshots as [(label, png), ...], label being "<w>x<h>".

    [] when Playwright is missing or the page fails; never raises."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return []
    srv, port = _serve(Path(ws))
    out: List[tuple] = []
    try:
        with sync_playwright() as p:
            b = p.chromium.launch(headless=True)
            try:
                for w, vh in sizes(viewports):
                    page = b.new_page(viewport={"width": w, "height": vh})
                    page.goto(f"http://127.0.0.1:{port}/index.html", wait_until="load", timeout=20000)
                    try:                                   # lazy images and scroll-reveal content, as a visitor sees it
                        import verifier_extra
                        page.evaluate(verifier_extra.JS_LOAD_ALL)
                    except Exception:
                        pass
                    page.wait_for_timeout(700)
                    h = min(max_height, page.evaluate("document.documentElement.scrollHeight"))
                    out.append((label_of(w, vh),
                                page.screenshot(clip={"x": 0, "y": 0, "width": w, "height": h}, full_page=True)))
                    page.close()
            finally:
                b.close()
    except Exception:
        return []
    finally:
        srv.shutdown()
    return out


def screenshots(ws, widths=(375, 1440), max_height: int = 6000) -> List[bytes]:
    """Screenshot bytes only, smallest width first. Kept for callers that do not need the labels."""
    return [png for _, png in capture(ws, widths, max_height)]


JS_VISIBLE ="""(sel) => { const e = document.querySelector(sel); if (!e) return {found:false};
  const r = e.getBoundingClientRect(), cs = getComputedStyle(e);
  return {found:true, visible: r.width>0 && r.height>0 && cs.display!=='none' && cs.visibility!=='hidden' && cs.opacity!=='0',
          left:r.left, right:r.right, top:r.top, bottom:r.bottom, vw: innerWidth, vh: innerHeight}; }"""

JS_CONTRAST = """() => {
  const parse = c => { const m = c.match(/rgba?\\(([^)]+)\\)/); if(!m) return null; const p = m[1].split(',').map(x=>parseFloat(x));
    return {r:p[0],g:p[1],b:p[2],a:p.length>3?p[3]:1}; };
  const lum = c => { const f = v => { v/=255; return v<=0.03928? v/12.92 : Math.pow((v+0.055)/1.055,2.4); };
    return 0.2126*f(c.r)+0.7152*f(c.g)+0.0722*f(c.b); };
  const photoUnder = el => { const m = el.querySelector(':scope > img, :scope > picture, :scope > video');
    return !!m && ['absolute', 'fixed'].includes(getComputedStyle(m).position); };
  const bgOf = el => { while (el) { const cs = getComputedStyle(el); if (cs.backgroundImage !== 'none' || photoUnder(el)) return 'image';
      const c = parse(cs.backgroundColor); if (c && c.a > 0.5) return c; el = el.parentElement; } return {r:255,g:255,b:255,a:1}; };
  const bad = [];
  const els = [...document.querySelectorAll('h1,h2,h3,h4,p,a,button,li,span,address,small,label,figcaption')].slice(0,160);
  for (const el of els) {
    const own = [...el.childNodes].some(n => n.nodeType===3 && n.textContent.trim().length>1);
    const r = el.getBoundingClientRect(); const cs = getComputedStyle(el);
    if (!own || r.width===0 || r.height===0 || cs.visibility==='hidden' || cs.display==='none') continue;
    const bg = bgOf(el); if (bg === 'image') continue;
    const fg = parse(cs.color); if (!fg) continue;
    const a = lum(bg), b = lum(fg), ratio = (Math.max(a,b)+0.05)/(Math.min(a,b)+0.05);
    const size = parseFloat(cs.fontSize), bold = parseInt(cs.fontWeight) >= 700;
    const need = (size >= 24 || (size >= 18.66 && bold)) ? 3 : 4.5;
    if (ratio < need) bad.push((el.className? '.'+String(el.className).split(' ')[0] : el.tagName.toLowerCase()) + ' ' + ratio.toFixed(1) + ':1');
  }
  return bad.slice(0,5); }"""

JS_MOTION = """() => { const bad = [];
  for (const el of document.querySelectorAll('*')) { const cs = getComputedStyle(el);
    // 0.01ms is the standard "reduce" override (a 0s transition can skip transitionend handlers)
    const t = cs.transitionDuration.split(',').some(d => parseFloat(d) > 0.02);
    const a = cs.animationName !== 'none' && cs.animationDuration.split(',').some(d => parseFloat(d) > 0.02);
    if (t || a) bad.push((el.className ? '.'+String(el.className).split(' ')[0] : el.tagName.toLowerCase())); }
  return [...new Set(bad)].slice(0,5); }"""


def _parse_stack(stack: str, port: int):
    """'at fn (http://127.0.0.1:PORT/script.js:5:12)' -> (file, line, col)."""
    m = re.search(rf"127\.0\.0\.1:{port}/([\w./-]+):(\d+):(\d+)", stack or "")
    if m:
        return m.group(1), int(m.group(2)), int(m.group(3))
    return "", 0, 0


def verify(ws, goal: str = "", viewports=VIEWPORTS, log: Callable[[str], None] = lambda s: None,
           design: bool = False, image_needs=None, tier: str = "", extra: bool = False) -> Report:
    """design=True adds the design lint (design_lint.py) at every viewport; blocking unless tier == 'simple'."""
    ws = Path(ws)
    rep = Report()
    if not (ws / "index.html").is_file():
        rep.error = "index.html does not exist"
        return rep
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as e:
        rep.error = f"Playwright is not installed ({e}). Run: pip install playwright && playwright install chromium"
        return rep
    html_info = lint.parse_html((ws / "index.html").read_text(encoding="utf-8", errors="replace"))
    wants_menu = html_info.hamburger or bool(re.search(r"hamburger|mobile menu|nav toggle", goal or "", re.I))
    srv, port = _serve(ws)
    findings: List[lint.Finding] = []
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                shape = sizes(viewports)
                widths = [w for w, _ in shape]
                #  Checks that only make sense once per run are keyed to a role, not to a magic width, so
                #  they still run whatever viewport set is configured.
                contrast_at = {widths[0], widths[-1]}
                motion_at = next((w for w in widths if w >= DESKTOP_MIN), widths[-1])
                flow_at = widths[0]
                for w, h in shape:
                    page = browser.new_page(viewport={"width": w, "height": h})
                    errors: List[str] = []
                    stacks: List[tuple] = []
                    page.on("console", lambda m, errs=errors: errs.append(m.text) if m.type == "error" else None)
                    page.on("pageerror", lambda e, errs=errors, st=stacks: (errs.append(str(getattr(e, "message", e))),
                                                                          st.append((str(getattr(e, "message", e)),
                                                                                     getattr(e, "stack", "") or ""))))
                    page.on("requestfailed", lambda r, errs=errors: errs.append(f"failed request {r.url}"))
                    page.on("response", lambda r, errs=errors: errs.append(f"HTTP {r.status} {r.url}") if r.status >= 400 else None)
                    page.goto(f"http://127.0.0.1:{port}/index.html", wait_until="load", timeout=20000)
                    page.wait_for_timeout(350)

                    sw = page.evaluate("[document.documentElement.scrollWidth, innerWidth]")
                    rep.rows.append(Row(w, "no horizontal scroll", sw[0] <= sw[1] + 1,
                                        f"page is {sw[0]}px wide in a {sw[1]}px viewport" if sw[0] > sw[1] + 1 else "",
                                        file="style.css"))
                    missing = []
                    for sel in ("header", "main", "footer", "h1"):
                        if html_info.tags.get(sel):
                            v = page.evaluate(JS_VISIBLE, sel)
                            if not v.get("visible"):
                                missing.append(sel)
                    rep.rows.append(Row(w, "expected sections visible", not missing,
                                        "not visible: " + ", ".join(missing) if missing else "", file="style.css"))
                    if wants_menu:
                        hb = page.query_selector(HAMBURGER_SEL)
                        if hb is None:
                            rep.rows.append(Row(w, "hamburger button exists", False, "no menu/hamburger button found", "index.html"))
                        else:
                            vis = hb.is_visible()
                            if w <= MOBILE_MAX:
                                rep.rows.append(Row(w, "hamburger visible on mobile", vis,
                                                    "" if vis else "the hamburger is hidden at this width", "style.css"))
                            if w >= DESKTOP_MIN:
                                rep.rows.append(Row(w, "hamburger hidden on desktop", not vis,
                                                    "" if not vis else "the hamburger is visible at this width: hide it by default, show it only in a max-width media query",
                                                    "style.css"))
                            if w == flow_at and vis:
                                self_rows = _menu_flow(page, hb, w)
                                rep.rows += self_rows
                    ok_err = not errors
                    detail = ""
                    if errors:
                        detail = errors[0][:120]
                        for msg, stack in stacks[:1]:
                            f, ln, col = _parse_stack(stack, port)
                            if f:
                                diag = lint.explain_null_error(ws, f, ln, msg) if "null" in msg else f"{f}:{ln}:{col} {msg}"
                                body = diag[len(f"{f}:{ln} "):] if diag.startswith(f"{f}:{ln} ") else diag
                                findings.append(lint.Finding(f, ln, body, "", code="runtime"))
                                detail = diag[:160]
                    rep.rows.append(Row(w, "no console errors / failed requests", ok_err, detail,
                                        file=(findings[-1].file if findings else "script.js")))
                    if design:
                        try:
                            import design_lint
                            rep.rows += design_lint.check(page, w, image_needs, tier or "normal")
                        except Exception as e:          # a lint bug must never hide the functional results
                            rep.rows.append(Row(w, "design lint ran", False, f"{type(e).__name__}: {str(e)[:120]}",
                                                "style.css", advisory=True))
                    if w in contrast_at:
                        bad = page.evaluate(JS_CONTRAST)
                        rep.rows.append(Row(w, "text contrast >= 4.5:1 (computed)", not bad, ", ".join(bad), "style.css"))
                    if w == motion_at:
                        page.emulate_media(reduced_motion="reduce")
                        moving = page.evaluate(JS_MOTION)
                        rep.rows.append(Row(w, "prefers-reduced-motion honoured", not moving,
                                            "still animating: " + ", ".join(moving) if moving else "", "style.css"))
                    if extra:
                        try:
                            import verifier_extra
                            rep.rows += verifier_extra.check(page, w)
                        except Exception as e:
                            rep.rows.append(Row(w, "rendered checks ran", False, f"{type(e).__name__}: {str(e)[:120]}",
                                                "styles.css", advisory=True))
                    page.close()
            finally:
                browser.close()
    except Exception as e:
        rep.error = f"{type(e).__name__}: {str(e)[:200]}"
    finally:
        srv.shutdown()
    rep.findings = findings
    return rep


CLICK_TIMEOUT_MS = 3000
JS_COVER = """el => { const r = el.getBoundingClientRect(); const x = r.left + r.width / 2, y = r.top + r.height / 2;
  const top = document.elementFromPoint(x, y);
  if (!top || top === el || el.contains(top)) return '';
  const id = top.id ? '#' + top.id : ''; const cls = top.className && typeof top.className === 'string'
    ? '.' + top.className.trim().split(/\\s+/).join('.') : '';
  return top.tagName.toLowerCase() + id + cls; }"""


def _click(page, el, what: str, w: int, rows: List[Row]) -> bool:
    """Click with a short timeout. A blocked click becomes a FAILED row naming what covers the element; it never
    raises (a 30 s Playwright timeout used to crash the whole verify step and send the Planner round in circles)."""
    try:
        el.click(timeout=CLICK_TIMEOUT_MS)
        return True
    except Exception as e:                                    # TimeoutError, detached element, ...
        cover = ""
        try:
            cover = page.evaluate(JS_COVER, el)
        except Exception:
            pass
        detail = (f"{what} cannot be clicked: it is covered by <{cover}> (give the menu/overlay pointer-events:none "
                  f"while closed, or a lower z-index than the header)" if cover else
                  f"{what} cannot be clicked within {CLICK_TIMEOUT_MS // 1000}s: {str(e).splitlines()[0][:120]}")
        rows.append(Row(w, f"{what} is clickable", False, detail, "style.css"))
        return False


def _spec(sel: str) -> tuple:
    s = re.sub(r":not\(([^)]*)\)", r" \1", sel)
    a = len(re.findall(r"#[\w-]+", s))
    b = len(re.findall(r"\.[\w-]+|\[[^\]]*\]|:(?!:)[\w-]+", s))
    c = len(re.findall(r"(?:^|[\s>+~])[a-zA-Z][\w-]*|::[\w-]+", s))
    return (a, b, c)


def explain_hidden(page, sel: str, state_classes) -> str:
    """Why is `sel` still hidden although JS added a state class? Ask Chrome (CDP) which rules set display /
    visibility on it, and name the winning rule and its specificity versus the state-class rule."""
    try:
        cdp = page.context.new_cdp_session(page)
        cdp.send("DOM.enable")
        cdp.send("CSS.enable")
        root = cdp.send("DOM.getDocument", {"depth": 0})["root"]["nodeId"]
        nid = cdp.send("DOM.querySelector", {"nodeId": root, "selector": sel})["nodeId"]
        matched = cdp.send("CSS.getMatchedStylesForNode", {"nodeId": nid}).get("matchedCSSRules") or []
    except Exception as e:
        return f"(could not inspect styles: {type(e).__name__})"
    decl = []                                                # (order, selector, prop, value, specificity, important)
    for order, r in enumerate(matched):
        rule = r.get("rule") or {}
        if rule.get("origin") != "regular":
            continue
        sels = (rule.get("selectorList") or {}).get("selectors") or []
        idx = r.get("matchingSelectors") or [0]
        best = max((sels[i] for i in idx if i < len(sels)), key=lambda s: _spec(s.get("text", "")), default={"text": "?"})
        text = best.get("text", "?")
        sp = best.get("specificity")
        spec = (sp.get("a", 0), sp.get("b", 0), sp.get("c", 0)) if isinstance(sp, dict) else _spec(text)
        for p in (rule.get("style") or {}).get("cssProperties") or []:
            if p.get("name") in ("display", "visibility") and p.get("value") and not p.get("disabled"):
                decl.append((order, text, p["name"], p["value"], spec, bool(p.get("important"))))
    for prop in ("display", "visibility"):
        ds = [d for d in decl if d[2] == prop]
        if not ds:
            continue
        win = max(ds, key=lambda d: (d[5], d[4], d[0]))
        hidden_val = (prop == "display" and win[3].startswith("none")) or (prop == "visibility" and win[3] == "hidden")
        if not hidden_val:
            continue
        state = [d for d in ds if any(f".{c}" in d[1] for c in state_classes)]
        fmt = lambda s: ",".join(map(str, s))  # noqa: E731
        if state:
            st = state[-1]
            return (f"`{win[1]}` ({fmt(win[4])}) sets {prop}: {win[3]} and beats `{st[1]}` ({fmt(st[4])}), so the "
                    f"state class never shows the menu -> make the open rule at least as specific, e.g. "
                    f"`{win[1]}.{sorted(state_classes)[0]} {{ {prop}: {st[3]} }}`")
        return (f"`{win[1]}` ({fmt(win[4])}) sets {prop}: {win[3]} and NO rule uses the state class "
                f"'{', '.join(sorted(state_classes))}' -> add `{win[1]}.{sorted(state_classes)[0]} {{ {prop}: "
                f"{'flex' if prop == 'display' else 'visible'} }}`")
    return ""


def _menu_flow(page, hb, w: int) -> List[Row]:
    rows: List[Row] = []
    exp_before = hb.get_attribute("aria-expanded")
    target = hb.get_attribute("aria-controls")
    sel = f"#{target}" if target else MENU_SEL
    cls_js = "s => { const e = document.querySelector(s); return e ? [...e.classList] : null; }"
    before = set(page.evaluate(cls_js, sel) or [])
    if not _click(page, hb, "the hamburger button", w, rows):
        return rows
    page.wait_for_timeout(350)
    v = page.evaluate(JS_VISIBLE, sel)
    inside = bool(v.get("found")) and v.get("left", -1) >= -1 and v.get("right", 9e9) <= v.get("vw", 0) + 1 \
        and v.get("bottom", 0) > 0
    opened = bool(v.get("visible")) and inside
    detail, owner = "", "script.js"
    if not opened:
        added = set(page.evaluate(cls_js, sel) or []) - before
        if not v.get("found"):
            detail = "menu element not found"
        elif added:                       # JS did its job (state class added): the CSS does not show the menu
            why = explain_hidden(page, sel, added) if not v.get("visible") else ""
            owner = "style.css"
            detail = (f"script.js added class '{', '.join(sorted(added))}' to {sel} but it is "
                      + ("still hidden: " + why if why else
                         ("still hidden" if not v.get("visible") else "outside the viewport"))
                      + "")
        else:
            detail = f"clicking the hamburger did not change {sel} (no state class added): wire the click handler to it"
    rows.append(Row(w, "menu visible inside the viewport after click", opened, detail, owner))
    exp = hb.get_attribute("aria-expanded")
    rows.append(Row(w, "aria-expanded flips to true", exp == "true",
                    "" if exp == "true" else f"aria-expanded is {exp!r} after the click (was {exp_before!r}): set it in the click handler",
                    "script.js"))
    page.keyboard.press("Escape")
    page.wait_for_timeout(300)
    v2 = page.evaluate(JS_VISIBLE, sel)
    exp2 = hb.get_attribute("aria-expanded")
    rows.append(Row(w, "Escape closes the menu", not v2.get("visible") and exp2 != "true",
                    "" if (not v2.get("visible") and exp2 != "true") else "Escape did not close the menu / reset aria-expanded",
                    "script.js"))
    if not _click(page, hb, "the hamburger button (second open)", w, rows):
        return rows
    page.wait_for_timeout(300)
    link = page.query_selector(f"{sel} a[href^='#'], {sel} a")
    closed = False
    if link is not None and link.is_visible():
        if not _click(page, link, "a link inside the open menu", w, rows):
            return rows
        page.wait_for_timeout(450)
        v3 = page.evaluate(JS_VISIBLE, sel)
        closed = not v3.get("visible")
    if not opened:                          # cannot test closing a menu that never opened: same root cause as above
        rows.append(Row(w, "clicking a menu link closes it", False,
                        "not testable: the menu never opened (fix the row above first)", owner, advisory=True))
        return rows
    rows.append(Row(w, "clicking a menu link closes it", closed,
                    "" if closed else "the menu stays open after a link click", "script.js"))
    return rows
