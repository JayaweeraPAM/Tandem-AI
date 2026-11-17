"""Interaction probe: USE the built page in real Chromium, the way a visitor would, and report measured facts.

Layout checks (verifier.py) cannot see that a modal covers the page on load, that filter tabs were never
rendered, that clicking a card opens the wrong item, or that a theme toggle changes nothing. This module finds
the page's controls generically (no build-specific selectors), operates them, and returns one Result per check
with the evidence (selectors, counts, computed styles). The Reviewer turns failures into exact fixes.

Checks run only when the goal or the page asks for the feature (search box, tabs, cards that open, a theme
toggle), so a plain landing page is never failed for lacking a modal."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

WIDTH, HEIGHT = 1280, 860

# --- page-side helpers (one script, injected once per page load) ----------------------------------------------
HELPERS = r"""
(() => {
  const vis = (el) => {
    if (!el || !el.isConnected) return false;
    const r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) return false;
    let o = 1;
    for (let e = el; e && e.nodeType === 1; e = e.parentElement) {
      const s = getComputedStyle(e);
      if (s.display === 'none' || s.visibility === 'hidden') return false;
      o *= parseFloat(s.opacity || '1');
    }
    return o > 0.15;
  };
  const desc = (el) => {
    if (!el || el.nodeType !== 1) return '';
    let d = el.tagName.toLowerCase();
    if (el.id) d += '#' + el.id;
    const cls = [...el.classList].slice(0, 3);
    if (cls.length) d += '.' + cls.join('.');
    return d;
  };
  const textOf = (el) => (el.innerText || '').replace(/\s+/g, ' ').trim();
  // the repeated item cards: the class with the most visible, text-bearing elements (>= 3)
  const cards = () => {
    const groups = {};
    document.querySelectorAll('body *').forEach((el) => {
      if (!el.classList.length || !vis(el)) return;
      const t = textOf(el);
      if (t.length < 12) return;
      const r = el.getBoundingClientRect();
      if (r.width > innerWidth * 0.95 || r.height < 60) return;
      for (const c of el.classList) (groups[c] = groups[c] || []).push(el);
    });
    let best = null;
    for (const [c, els] of Object.entries(groups)) {
      const uniq = els.filter((e) => !els.some((o) => o !== e && o.contains(e)));
      if (uniq.length >= 3 && (!best || uniq.length > best.els.length)) best = { cls: c, els: uniq };
    }
    return best;
  };
  const titleOf = (el) => {
    const h = el.querySelector('h1,h2,h3,h4,[class*=title]');
    return textOf(h || el).slice(0, 80);
  };
  // something covering most of the viewport that is not the page itself or the header
  const blocker = () => {
    const pts = [[0.5, 0.5], [0.3, 0.6], [0.7, 0.6], [0.5, 0.8]];
    for (const [fx, fy] of pts) {
      let el = document.elementFromPoint(innerWidth * fx, innerHeight * fy);
      for (; el && el !== document.body && el !== document.documentElement; el = el.parentElement) {
        const s = getComputedStyle(el);
        if (s.position !== 'fixed' && s.position !== 'absolute') continue;
        const r = el.getBoundingClientRect();
        if (r.width >= innerWidth * 0.8 && r.height >= innerHeight * 0.7 && el.tagName !== 'HEADER') {
          return { sel: desc(el), bg: s.backgroundColor, opacity: s.opacity, display: s.display, z: s.zIndex,
                   classes: [...el.classList] };
        }
      }
    }
    return null;
  };
  // an open dialog: role=dialog / <dialog open> / modal-ish class, visible, holding real text
  const dialog = () => {
    const cands = [...document.querySelectorAll('[role=dialog],dialog,[class*=modal],[id*=modal],[class*=dialog],' +
                                                '[class*=lightbox],[class*=overlay],[id*=overlay]')];
    let best = null;
    for (const el of cands) {
      if (!vis(el)) continue;
      const t = textOf(el);
      if (t.length < 40) continue;
      if (!best || t.length > best.text.length) best = { sel: desc(el), text: t.slice(0, 600), len: t.length };
    }
    return best;
  };
  const dialogHidden = () => {
    const cands = [...document.querySelectorAll('[role=dialog],dialog,[class*=modal],[id*=modal],[class*=dialog]')];
    return cands.filter(vis).map(desc);
  };
  const bg = () => getComputedStyle(document.body).backgroundColor;
  const count = (cls) => [...document.getElementsByClassName(cls)].filter(vis).length;   // the SAME item class
  const first = (cls) => [...document.getElementsByClassName(cls)].find(vis) || null;
  window.__probe = { vis, desc, textOf, cards, titleOf, blocker, dialog, dialogHidden, bg, count, first };
})();
"""


@dataclass
class Result:
    check: str
    ok: bool
    detail: str
    facts: Dict = field(default_factory=dict)

    def line(self) -> str:
        return f"{'PASS' if self.ok else 'FAIL'}  {self.check}: {self.detail}"


@dataclass
class Probe:
    results: List[Result] = field(default_factory=list)
    console: List[str] = field(default_factory=list)
    error: str = ""

    @property
    def failures(self) -> List[Result]:
        return [r for r in self.results if not r.ok]

    @property
    def passed(self) -> bool:
        return not self.error and not self.failures

    def table(self) -> str:
        return "INTERACTION CHECKS (real browser, 1280px):\n" + "\n".join("  " + r.line() for r in self.results) + \
            (f"\n  console errors: {'; '.join(self.console[:3])}" if self.console else "")


def wants(goal: str) -> Dict[str, bool]:
    g = (goal or "").lower()
    return {"search": bool(re.search(r"\bsearch", g)),
            "tabs": bool(re.search(r"\b(filter|tabs?|categor)", g)),
            "modal": bool(re.search(r"\b(modal|overlay|lightbox|dialog|opens? (a|an|the) )", g)),
            "theme": bool(re.search(r"\b(dark|light)[ /-]*(mode|theme)|theme toggle|dark/light", g))}


def _ev(page, expr: str):
    return page.evaluate(f"(() => {{ const P = window.__probe; return ({expr}); }})()")


def run(ws, goal: str = "", page_rel: str = "index.html", log=lambda s: None) -> Probe:
    """Operate the page. Never raises: a probe that cannot run returns .error."""
    pr = Probe()
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        pr.error = "Playwright is not installed"
        return pr
    import verifier
    want = wants(goal)
    srv, port = verifier._serve(Path(ws))
    url = f"http://127.0.0.1:{port}/{page_rel}"
    try:
        with sync_playwright() as p:
            b = p.chromium.launch(headless=True)
            try:
                ctx = b.new_context(viewport={"width": WIDTH, "height": HEIGHT})
                page = ctx.new_page()
                missing = []
                page.on("response", lambda r: missing.append(r.url.split(f":{port}/", 1)[-1])
                        if r.status >= 400 and f"127.0.0.1:{port}" in r.url else None)
                page.on("console", lambda m: pr.console.append(m.text[:200])
                        if m.type == "error" and "Failed to load resource" not in m.text else None)
                page.on("pageerror", lambda e: pr.console.append(str(e)[:200]))
                page.add_init_script(HELPERS)
                page.goto(url, wait_until="load", timeout=20000)
                page.wait_for_timeout(500)
                _checks(page, want, pr, url, log)
                if missing:
                    files = sorted(set(missing))
                    pr.results.insert(0, Result("every referenced file exists", False,
                                                f"the page requests {', '.join(files[:4])} which does not exist (404)",
                                                {"missing": files}))
            finally:
                b.close()
    except Exception as e:                                   # the probe is evidence, never a crash
        pr.error = f"{type(e).__name__}: {e}"[:300]
    finally:
        srv.shutdown()
    if pr.console:
        pr.results.insert(0, Result("no script errors", False, "; ".join(pr.console[:3]), {"errors": pr.console[:5]}))
    return pr


def _checks(page, want, pr: Probe, url: str, log) -> None:
    add = pr.results.append
    # 1. nothing covers the page on load
    blk = _ev(page, "P.blocker()")
    add(Result("page is not covered on load", blk is None,
               "nothing covers the page" if blk is None else
               f"{blk['sel']} is a fixed full-screen layer (display {blk['display']}, opacity {blk['opacity']}, "
               f"background {blk['bg']}) covering the page before anything was clicked - it must be hidden "
               "until opened", {"blocker": blk}))
    if blk:                                       # the rest would click the overlay, not the page
        page.evaluate("(s) => { const el = document.querySelector(s); if (el) el.style.pointerEvents = 'none'; }",
                      _css_of(blk["sel"]))
    cards = _ev(page, "(() => { const c = P.cards(); return c ? { cls: c.cls, n: c.els.length, "
                      "titles: c.els.slice(0, 12).map(P.titleOf), xs: c.els.map(e => Math.round(e.getBoundingClientRect().x)) } : null })()")
    if cards:
        cols = len(set(cards["xs"]))
        add(Result("item grid has columns", cols > 1 or cards["n"] < 3,
                   f"{cards['n']} .{cards['cls']} items in {cols} column(s) at {WIDTH}px"
                   + ("" if cols > 1 else " - the grid container has no grid-template-columns (check that the CSS "
                                          "selector matches the container's class/id)"), cards))
    elif want["tabs"] or want["search"] or want["modal"]:
        add(Result("items are rendered", False, "no repeated item cards are visible on the page (the list is empty "
                   "or never rendered)", {}))
        return
    # 2. search narrows the list
    if cards and want["search"]:
        inp = page.query_selector("input[type=search], input[placeholder*='earch' i], input[id*=search i], "
                                  "input[class*=search i]")
        if not inp:
            add(Result("search box", False, "no search input found on the page", {}))
        else:
            word = _distinct_word(cards["titles"])
            inp.fill(word)
            page.wait_for_timeout(450)
            n = _count(page, cards)
            matches = max(1, sum(1 for t in cards["titles"] if word.lower() in t.lower()))
            ok = 0 < n <= matches + 1 and (n < cards["n"] or matches >= cards["n"])
            add(Result("search filters as you type", ok, f"typing '{word}' shows {n} of {cards['n']} items "
                       f"(expected about {matches})", {"query": word, "visible": n}))
            inp.fill("")
            page.wait_for_timeout(300)
    # 3. filter tabs exist and each shows items
    if cards and want["tabs"]:
        tabs = page.evaluate("""() => {
          const P = window.__probe;
          const sel = '[data-filter],[data-category],[data-cat],[role=tab],.filter-tabs button,.filter-tabs a,' +
                      '[class*=filter] button,[class*=filter] a,[class*=tab] button,[class*=tabs] a';
          return [...document.querySelectorAll(sel)].filter(P.vis).map(e => P.textOf(e)).filter(Boolean).slice(0, 10);
        }""")
        if not tabs:
            empty = page.evaluate("() => [...document.querySelectorAll('[class*=filter],[class*=tab],[id*=filter]')]"
                                  ".filter(e => !e.children.length || !e.innerText.trim()).map(window.__probe.desc)")
            add(Result("filter tabs are rendered", False, "no filter tabs are visible" + (
                f"; {', '.join(empty[:2])} is empty (the script never creates the tab buttons)" if empty else ""),
                {"empty_containers": empty[:3]}))
        else:
            bad = []
            for t in tabs:
                page.get_by_text(t, exact=True).first.click(timeout=3000)
                page.wait_for_timeout(350)
                n = _count(page, cards)
                if n == 0 and not re.fullmatch(r"(?i)all", t):
                    bad.append(t)
            add(Result("every filter tab shows items", not bad,
                       f"tabs {tabs}" + (f"; these show nothing: {bad}" if bad else ""), {"tabs": tabs, "empty": bad}))
            page.get_by_text(tabs[0], exact=True).first.click(timeout=3000)
            page.wait_for_timeout(300)
    # 4. a card opens the right item in a readable dialog, and it closes
    if cards and want["modal"]:
        _modal_checks(page, pr, cards)
    # 5. theme toggle changes the page and persists
    if want["theme"]:
        btn = page.query_selector("#theme-toggle, [id*=theme i], button[class*=theme i], button[aria-label*=theme i], "
                                  "button[aria-label*=dark i], button[aria-label*=mode i]")
        if not btn:
            add(Result("theme toggle", False, "no theme toggle button found", {}))
        else:
            if _ev(page, "P.dialog()"):                         # a dialog left open would sit over the button
                page.keyboard.press("Escape")
                page.wait_for_timeout(300)
            before = _ev(page, "[P.bg(), document.documentElement.dataset.theme || '']")
            try:
                btn.click(timeout=4000)
            except Exception:
                btn.evaluate("b => b.click()")                 # covered by something: click it the way a script would
            page.wait_for_timeout(400)
            after = _ev(page, "[P.bg(), document.documentElement.dataset.theme || '']")
            changed = before[0] != after[0]
            add(Result("theme toggle changes the colours", changed,
                       f"page background {before[0]} -> {after[0]}; html data-theme '{before[1]}' -> '{after[1]}'",
                       {"before": before, "after": after}))
            if changed:
                page.reload(wait_until="load")
                page.wait_for_timeout(400)
                kept = _ev(page, "P.bg()")
                add(Result("theme choice is remembered", kept == after[0],
                           f"after reload the background is {kept} (chosen: {after[0]})", {"after_reload": kept}))
            btn = page.query_selector("#theme-toggle, [id*=theme i], button[class*=theme i], "
                                      "button[aria-label*=theme i], button[aria-label*=dark i], button[aria-label*=mode i]")
            label = (btn.inner_text() or "").strip() if btn else ""
            if btn and not label and not btn.query_selector("svg,img"):
                add(Result("theme toggle is labelled", False, "the toggle button is empty (no icon or text), so "
                           "visitors cannot see it", {}))


def _modal_checks(page, pr: Probe, cards: dict) -> None:
    add = pr.results.append
    first = _first_card(page, cards)
    if not first:
        return
    page.mouse.click(first["x"], first["y"])
    page.wait_for_timeout(600)
    dlg = _ev(page, "P.dialog()")
    title_ok = bool(dlg) and _norm(first["title"])[:24] in _norm(dlg["text"])
    add(Result("clicking an item opens it", bool(dlg) and dlg["len"] > 120,
               (f"{dlg['sel']} opened with {dlg['len']} characters of text" if dlg else
                "clicking the first item shows no visible dialog with text (it may open with opacity 0 or "
                "display none because the open-state class the CSS expects is never added)"),
               {"dialog": dlg, "clicked": first["title"]}))
    if dlg:
        add(Result("the opened item is the one clicked", title_ok,
                   f"clicked '{first['title']}', the dialog shows: {dlg['text'][:90]}", {}))
        page.keyboard.press("Escape")
        page.wait_for_timeout(500)
        still = _ev(page, "P.dialog()")
        add(Result("Escape closes it", still is None, "closed" if still is None else f"{still['sel']} is still open", {}))
    # after filtering, does the clicked card still open ITSELF (index-into-filtered-list bug)?
    tab = page.evaluate("""() => { const P = window.__probe;
        const t = [...document.querySelectorAll('[data-filter],[data-category],[role=tab],.filter-tabs button,'
                  + '[class*=filter] button')].filter(P.vis).map(e => P.textOf(e)).filter(x => x && !/^all$/i.test(x));
        return t[t.length - 1] || null }""")
    if tab and dlg:
        if _ev(page, "P.dialog()"):
            page.keyboard.press("Escape")
        page.get_by_text(tab, exact=True).first.click(timeout=3000)
        page.wait_for_timeout(400)
        c = _first_card(page, cards)
        if c:
            page.mouse.click(c["x"], c["y"])
            page.wait_for_timeout(600)
            d2 = _ev(page, "P.dialog()")
            ok = bool(d2) and _norm(c["title"])[:24] in _norm(d2["text"])
            if d2:
                page.keyboard.press("Escape")
                page.wait_for_timeout(300)
            add(Result("after filtering, an item still opens itself", ok,
                       f"in tab '{tab}' clicked '{c['title']}', the dialog shows: "
                       f"{(d2 or {}).get('text', 'nothing')[:90]}"
                       + ("" if ok else " - the click handler looks the item up by its position in the FILTERED "
                                        "list but indexes the full data array (use an id/title key)"), {}))


def _count(page, cards: dict) -> int:
    return page.evaluate("(c) => window.__probe.count(c)", cards["cls"])


def _first_card(page, cards: dict):
    return page.evaluate("""(c) => { const P = window.__probe; const el = P.first(c); if (!el) return null;
        el.scrollIntoView({block: 'center'}); const r = el.getBoundingClientRect();
        return { x: r.x + r.width / 2, y: r.y + Math.min(r.height / 2, 60), title: P.titleOf(el) } }""", cards["cls"])


def _distinct_word(titles: List[str]) -> str:
    words = [w for t in titles for w in re.findall(r"[A-Za-zÀ-ÿ]{5,}", t)]
    for w in words:
        if sum(1 for t in titles if w.lower() in t.lower()) == 1:
            return w
    return words[0] if words else "zzzz"


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def _css_of(desc: str) -> str:
    """'div#modal-overlay.modal' -> a selector for that element."""
    m = re.match(r"([a-z0-9]+)(#[\w-]+)?((?:\.[\w-]+)*)", desc)
    return (m.group(2) or (m.group(1) + (m.group(3) or ""))) if m else desc
