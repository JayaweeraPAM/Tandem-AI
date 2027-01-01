"""Rendered-page checks the static lint cannot see, run on a live Playwright page.

  * broken images     - an <img> that loaded nothing (missing file, bad path, dead URL)
  * text over images  - the real contrast of text against the PHOTO behind it, sampled from a screenshot with the
                        text hidden (a cream wash under dark text on a dark photo passed every CSS check)
  * sideways clipping - a horizontal scroller whose first item starts off-screen, or a box that scrolls sideways
                        although it was never meant to
  * empty gaps        - a band of nothing inside a section (a figure taller than its text column, a stray min-height)

Each failure is a verifier.Row naming the element, the measured value and the expected one, so a fix round can
act on it without guessing.
"""
from __future__ import annotations

import io
from typing import List

JS_LOAD_ALL = """async () => {
  const imgs = Array.from(document.images);
  imgs.forEach(i => { i.loading = 'eager'; });
  await Promise.all(imgs.map(i => i.complete ? null : new Promise(r => {
    i.addEventListener('load', r, {once: true}); i.addEventListener('error', r, {once: true}); setTimeout(r, 4000); })));
  document.querySelectorAll('.reveal').forEach(e => e.classList.add('is-visible'));
}"""

JS_DESC = """el => { const id = el.id ? '#' + el.id : '';
  const c = (typeof el.className === 'string' && el.className.trim()) ? '.' + el.className.trim().split(/\\s+/).slice(0, 2).join('.') : '';
  return el.tagName.toLowerCase() + id + c; }"""

JS_BROKEN = """() => Array.from(document.images)
  .filter(i => i.complete && i.naturalWidth === 0 && (i.currentSrc || i.getAttribute('src')))
  .map(i => (i.getAttribute('src') || i.currentSrc).slice(0, 120))"""

# text elements drawn on top of an <img> or a background image: their box, colour and size
JS_OVER_IMAGE = """() => {
  const desc = """ + JS_DESC + """;
  const out = [];
  const cand = document.querySelectorAll('h1, h2, h3, p, .btn, a.btn-primary, .hero-lead, .eyebrow');
  for (const el of cand) {
    const r = el.getBoundingClientRect();
    if (r.width < 8 || r.height < 8 || !el.textContent.trim()) continue;
    const cs = getComputedStyle(el);
    if (cs.visibility === 'hidden' || parseFloat(cs.opacity) < 0.2) continue;
    const x = r.left + Math.min(r.width / 2, 40), y = r.top + r.height / 2;
    if (y < 0 || y > innerHeight || x < 0 || x > innerWidth) continue;
    const stack = document.elementsFromPoint(x, y);
    let overImg = false;
    for (const s of stack) {
      if (s === el || el.contains(s)) continue;
      if (s.tagName === 'IMG' || s.tagName === 'VIDEO' || s.tagName === 'PICTURE') { overImg = true; break; }
      const bg = getComputedStyle(s);
      if (bg.backgroundImage && bg.backgroundImage.includes('url(')) { overImg = true; break; }
      if (s.tagName === 'BODY' || s.tagName === 'HTML') continue;   // its colour is the canvas, under z-index:-1 photos
      const c = bg.backgroundColor.match(/rgba?\\(([^)]+)\\)/);
      if (c) { const a = c[1].split(',').map(parseFloat); if ((a.length < 4 || a[3] >= 0.95)) break; }
    }
    if (!overImg) continue;
    // the button's own fill is its background, not the photo
    const own = cs.backgroundColor.match(/rgba?\\(([^)]+)\\)/);
    if (own) { const a = own[1].split(',').map(parseFloat); if (a.length < 4 || a[3] >= 0.6) continue; }
    out.push({sel: desc(el), color: cs.color, size: parseFloat(cs.fontSize), weight: parseInt(cs.fontWeight) || 400,
              box: [Math.max(0, r.left), Math.max(0, r.top), Math.min(r.width, innerWidth - Math.max(0, r.left)),
                    Math.min(r.height, innerHeight - Math.max(0, r.top))]});
  }
  return out.slice(0, 12);
}"""

JS_HIDE_TEXT = """hide => { let st = document.getElementById('__tandem_hide');
  if (hide) { if (!st) { st = document.createElement('style'); st.id = '__tandem_hide';
    st.textContent = '*{color:transparent!important;text-shadow:none!important;-webkit-text-stroke:0!important;caret-color:transparent!important}';
    document.head.appendChild(st); } }
  else if (st) st.remove(); }"""

JS_SCROLLERS = """() => {
  const desc = """ + JS_DESC + """;
  const out = [];
  for (const el of document.querySelectorAll('body *')) {
    const cs = getComputedStyle(el);
    if (!['auto', 'scroll'].includes(cs.overflowX)) continue;
    if (el.scrollWidth <= el.clientWidth + 2) continue;
    const r = el.getBoundingClientRect();
    if (r.width < 40 || r.height < 40) continue;
    const first = el.firstElementChild;
    const fr = first ? first.getBoundingClientRect() : null;
    const meant = /strip|scroll|carousel|slider|track|rail|chips|tabs/i.test(el.className)
      || !!el.querySelector(':scope > table');              // a wide data table scrolls in its own box on a phone
    out.push({sel: desc(el), meant: meant, clipped: !!fr && (fr.left < Math.max(0, r.left) - 2 || fr.left < -2),
              first_left: fr ? Math.round(fr.left) : 0, left: Math.round(r.left),
              extra: el.scrollWidth - el.clientWidth});
  }
  return out.slice(0, 8);
}"""

JS_GAPS = """() => {
  const desc = """ + JS_DESC + """;
  const out = [];
  const leafSel = 'img, svg, video, picture, input, textarea, select, button, table, iframe, canvas';
  for (const sec of document.querySelectorAll('main > section, main section, body > section')) {
    const sr = sec.getBoundingClientRect();
    if (sr.height < 300) continue;
    const spans = [];
    for (const el of sec.querySelectorAll('*')) {
      const isLeaf = el.matches(leafSel) || (el.children.length === 0 && el.textContent.trim());
      if (!isLeaf) continue;
      const r = el.getBoundingClientRect();
      const cs = getComputedStyle(el);
      if (r.height < 2 || r.width < 2 || cs.visibility === 'hidden' || cs.display === 'none') continue;
      spans.push([r.top, r.bottom]);
    }
    if (spans.length < 2) continue;
    spans.sort((a, b) => a[0] - b[0]);
    let end = spans[0][1], worst = 0, at = 0;
    for (const [t, b] of spans.slice(1)) {
      if (t - end > worst) { worst = t - end; at = end; }
      end = Math.max(end, b);
    }
    if (worst > 220 && worst > sr.height * 0.35)
      out.push({sel: desc(sec), gap: Math.round(worst), height: Math.round(sr.height), at: Math.round(at - sr.top)});
  }
  // two columns side by side whose content heights differ a lot leave a hole under the shorter one
  const contentH = el => { let t = Infinity, b = -Infinity;
    for (const x of el.querySelectorAll('*')) {
      if (!(x.matches(leafSel) || (x.children.length === 0 && x.textContent.trim()))) continue;
      const r = x.getBoundingClientRect(); if (r.height < 2 || r.width < 2) continue;
      t = Math.min(t, r.top); b = Math.max(b, r.bottom); }
    if (el.matches(leafSel)) { const r = el.getBoundingClientRect(); t = Math.min(t, r.top); b = Math.max(b, r.bottom); }
    return b > t ? [t, b] : null; };
  for (const row of document.querySelectorAll('main *')) {
    const kids = Array.from(row.children).filter(k => k.getBoundingClientRect().height > 2);
    if (kids.length !== 2) continue;
    const [a, b] = kids.map(k => k.getBoundingClientRect());
    const overlap = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
    if (overlap < 40 || a.right > b.left + 2 || a.width < 200 || b.width < 200) continue;
    const ca = contentH(kids[0]), cb = contentH(kids[1]);
    if (!ca || !cb) continue;
    const ha = ca[1] - ca[0], hb = cb[1] - cb[0];
    const lo = Math.min(ha, hb), hi = Math.max(ha, hb);
    const hole = hi - lo;                               // blank height next to the shorter column
    const holeTop = (ha < hb ? ca : cb);
    if (hole > 260 && lo / hi < 0.6)
      out.push({sel: desc(row), gap: Math.round(hole), height: Math.round(hi), at: Math.round(holeTop[1] - row.getBoundingClientRect().top),
                cols: true});
  }
  return out.slice(0, 4);
}"""


def _lum(rgb) -> float:
    def ch(v):
        v /= 255.0
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = rgb[:3]
    return 0.2126 * ch(r) + 0.7152 * ch(g) + 0.0722 * ch(b)


def contrast(a, b) -> float:
    la, lb = _lum(a), _lum(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def _parse_rgb(css: str):
    import re
    m = re.search(r"rgba?\(([^)]+)\)", css or "")
    if not m:
        return None
    p = [float(x) for x in m.group(1).split(",")[:3]]
    return tuple(int(round(v)) for v in p)


def background_contrast(png: bytes, text_rgb) -> float:
    """The contrast of the text colour against the background in the screenshot, taken at the 80th percentile
    of how close the pixels come to the text colour (busy photos: most of the area must be readable, not just the
    average)."""
    from PIL import Image
    im = Image.open(io.BytesIO(png)).convert("RGB")
    im.thumbnail((160, 160))
    ratios = sorted(contrast(px, text_rgb) for px in im.getdata())
    if not ratios:
        return 21.0
    return ratios[int(len(ratios) * 0.2)]              # 80% of the pixels are at least this far from the text


def check(page, w: int) -> List:
    """The four rendered checks at one viewport. Returns verifier.Row objects."""
    from verifier import Row
    rows = []
    try:
        page.evaluate(JS_LOAD_ALL)
    except Exception:
        pass
    broken = page.evaluate(JS_BROKEN)
    rows.append(Row(w, "every image loads", not broken,
                    ("broken: " + ", ".join(broken[:5]) + " -> point src at a file that exists in images/") if broken
                    else "", "index.html"))

    page.evaluate("() => window.scrollTo(0, 0)")
    page.wait_for_timeout(150)
    bad = []
    for t in page.evaluate(JS_OVER_IMAGE):
        rgb = _parse_rgb(t["color"])
        x, y, bw, bh = t["box"]
        if not rgb or bw < 4 or bh < 4:
            continue
        page.evaluate(JS_HIDE_TEXT, True)
        try:
            png = page.screenshot(clip={"x": x, "y": y, "width": bw, "height": bh})
        finally:
            page.evaluate(JS_HIDE_TEXT, False)
        ratio = background_contrast(png, rgb)
        large = t["size"] >= 24 or (t["size"] >= 18.6 and t["weight"] >= 700)
        need = 3.0 if large else 4.5
        if ratio < need:
            bad.append(f"{t['sel']} ({t['color']}, {t['size']:.0f}px) is {ratio:.1f}:1 against the photo behind it, "
                       f"needs {need:.1f}:1")
    rows.append(Row(w, "text over images is readable", not bad,
                    ("; ".join(bad[:4]) + " -> put a dark scrim over the photo and use light text (or a light scrim "
                     "and dark text), e.g. the kit's .hero") if bad else "", "styles.css"))

    issues = []
    for s in page.evaluate(JS_SCROLLERS):
        if s["clipped"]:
            issues.append(f"{s['sel']} cuts off its first item (starts at x={s['first_left']}px): give the scroller "
                          "padding-inline and scroll-padding-inline equal to the page gutter")
        elif not s["meant"]:
            issues.append(f"{s['sel']} scrolls sideways by {s['extra']}px: something inside is wider than the box")
    rows.append(Row(w, "no clipped or accidental sideways scrolling", not issues, "; ".join(issues[:3]), "styles.css"))

    if w >= 1024:
        gaps = page.evaluate(JS_GAPS)
        rows.append(Row(w, "no large empty gaps inside sections", not gaps,
                        "; ".join((f"{g['sel']}: one column is {g['gap']}px shorter than the other ({g['height']}px), leaving blank space - "
                                   "shorten the tall media (aspect-ratio 4/3 or 1/1, or max-height) or add content to the short "
                                   "column" if g.get("cols") else
                                   f"{g['sel']} has {g['gap']}px of nothing ({g['gap'] * 100 // max(1, g['height'])}% "
                                   f"of its height, from {g['at']}px down): drop the fixed height or fill the space")
                                  for g in gaps[:3]), "styles.css"))
    return rows
