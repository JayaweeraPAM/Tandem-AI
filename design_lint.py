"""Design lint: measured in the real browser (computed styles, DOM boxes, screenshot pixels) at every viewport.

Ten checks, each a pass/fail Row with the measured value and a fix hint. In Normal/Premium tiers they block
VERIFIED; in Simple they are reported as advisory. Text contrast is measured against the pixels actually behind
the text (text made transparent, screenshot, sample), so text over photos and gradients is judged correctly."""
from __future__ import annotations

import io
from typing import List, Optional

GENERIC_FONTS = {"serif", "sans-serif", "monospace", "cursive", "fantasy", "system-ui", "ui-sans-serif", "ui-serif",
                 "-apple-system", "blinkmacsystemfont", "segoe ui", "arial", "helvetica", "helvetica neue", "georgia",
                 "times new roman", "times", "verdana", "tahoma", "roboto", "courier new", "inherit", "initial"}

JS_MEASURE = r"""async () => {
  const out = {}; const vis = e => { const r = e.getBoundingClientRect(); const s = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none' && +s.opacity > 0.05; };
  const desc = e => e.tagName.toLowerCase() + (e.id ? '#' + e.id : '') +
    (typeof e.className === 'string' && e.className.trim() ? '.' + e.className.trim().split(/\s+/).slice(0, 2).join('.') : '');
  const header = document.querySelector('header'); const main = document.querySelector('main') || document.body;
  // 1. default UA link colours / underlined nav + brand links
  out.uaLinks = []; out.underlined = [];
  for (const a of document.querySelectorAll('a')) { if (!vis(a)) continue; const s = getComputedStyle(a);
    if (s.color === 'rgb(0, 0, 238)' || s.color === 'rgb(85, 26, 139)') out.uaLinks.push(desc(a) + ' color ' + s.color);
    if (a.closest('header, nav, footer nav') && s.textDecorationLine.includes('underline')) out.underlined.push(desc(a)); }
  // 2. logo
  const logo = document.querySelector('.logo, .brand, header a[href="#"], header a[href="#top"], header a') ;
  if (logo && vis(logo)) { const s = getComputedStyle(logo); const lh = parseFloat(s.lineHeight) || parseFloat(s.fontSize) * 1.2;
    out.logo = {sel: desc(logo), h: Math.round(logo.getBoundingClientRect().height), lh: Math.round(lh),
                underline: s.textDecorationLine.includes('underline')}; }
  // 9. hero
  const hero = document.querySelector('.hero, #hero, main > section:first-of-type, main > :first-child');
  if (hero) { const s = getComputedStyle(hero); const media = hero.querySelector('img, picture, video, svg image');
    const bg = s.backgroundImage; const h1 = hero.querySelector('h1');
    out.hero = {sel: desc(hero), media: !!media || /url\(/.test(bg), gradientOnly: /gradient/.test(bg) && !/url\(/.test(bg),
                center: h1 ? getComputedStyle(h1).textAlign === 'center' : s.textAlign === 'center'};
    // 3. primary CTA
    const cta = hero.querySelector('.btn-primary, .cta, .btn, a.button, button, a[href^="#"]');
    if (cta && vis(cta)) { const c = getComputedStyle(cta); const r = cta.getBoundingClientRect();
      out.cta = {sel: desc(cta), bg: c.backgroundColor, padX: parseFloat(c.paddingLeft) + parseFloat(c.paddingRight),
                 h: Math.round(r.height), underline: c.textDecorationLine.includes('underline'),
                 centerOff: Math.round(Math.abs((r.left + r.right) / 2 - (hero.getBoundingClientRect().left + hero.getBoundingClientRect().right) / 2)),
                 align: getComputedStyle(cta.parentElement).textAlign}; } }
  // 5. fonts
  try { await Promise.race([document.fonts.ready, new Promise(r => setTimeout(r, 4000))]); } catch (e) {}
  const fam = e => e ? getComputedStyle(e).fontFamily.split(',')[0].trim().replace(/^["']|["']$/g, '') : '';
  out.fonts = {heading: fam(document.querySelector('h1') || document.querySelector('h2')), body: fam(document.body),
               loaded: [...document.fonts].filter(f => f.status === 'loaded').map(f => f.family.replace(/^["']|["']$/g, ''))};
  // 6. paragraph measure (characters per line)
  out.measure = [];
  for (const p of main.querySelectorAll('p')) { if (!vis(p) || p.textContent.trim().length < 90) continue;
    const s = getComputedStyle(p); const c = document.createElement('canvas').getContext('2d');
    c.font = s.fontWeight + ' ' + s.fontSize + ' ' + s.fontFamily; const ch = c.measureText('0').width || 8;
    out.measure.push({sel: desc(p), ch: Math.round(p.getBoundingClientRect().width / ch)}); }
  // 7. spacing
  const first = main.querySelector('section, .hero') || main.firstElementChild;
  if (header && first) { const hb = header.getBoundingClientRect().bottom + scrollY, ft = first.getBoundingClientRect().top + scrollY;
    out.headerGap = Math.round(ft - hb); out.headerFixed = ['fixed'].includes(getComputedStyle(header).position);
    const h1 = document.querySelector('h1'); if (h1 && out.headerFixed) out.headerOverlap = Math.round(header.getBoundingClientRect().bottom - h1.getBoundingClientRect().top); }
  out.headGaps = [];
  for (const h of main.querySelectorAll('h2, h3')) { const n = h.nextElementSibling; if (!n || !vis(h) || !vis(n)) continue;
    out.headGaps.push({sel: desc(h), gap: Math.round(n.getBoundingClientRect().top - h.getBoundingClientRect().bottom)}); }
  out.sectionPads = [...main.querySelectorAll(':scope > section')].filter(vis).slice(1)
     .map(s => Math.round(parseFloat(getComputedStyle(s).paddingTop)));
  // 8. images
  out.imgs = []; out.gradientBoxes = 0;
  for (const im of document.querySelectorAll('img')) { const r = im.getBoundingClientRect();
    out.imgs.push({sel: desc(im), alt: im.hasAttribute('alt'), w: im.hasAttribute('width'), h: im.hasAttribute('height'),
                   broken: im.complete && im.naturalWidth === 0, rw: r.width, rh: r.height, nw: im.naturalWidth, nh: im.naturalHeight,
                   group: desc(im.closest('ul, ol, .grid, .cards, [class*=grid], [class*=cards], section') || document.body),
                   ratio: r.height ? +(r.width / r.height).toFixed(3) : 0}); }
  for (const e of main.querySelectorAll('div, figure, span')) { const s = getComputedStyle(e); const r = e.getBoundingClientRect();
    if (/gradient/.test(s.backgroundImage) && !e.textContent.trim() && r.width > 120 && r.height > 80) out.gradientBoxes++; }
  // 10. tap targets
  out.small = [];
  for (const e of document.querySelectorAll('a, button, [role=button], input, select')) { if (!vis(e) || e.closest('p, li p')) continue;
    const r = e.getBoundingClientRect();
    const chain = []; for (let p = e.parentElement; p && p !== document.body && chain.length < 3; p = p.parentElement) chain.push(desc(p));
    const ev = () => '<' + desc(e) + '> "' + e.textContent.trim().slice(0, 24) + '" ' + Math.round(r.width) + 'x' +
      Math.round(r.height) + ' at (' + Math.round(r.left) + ',' + Math.round(r.top) + ') in ' + chain.join(' < ');
    const navish = !!e.closest('header, nav, footer, ul, ol') || e.matches('button, .btn, .btn-primary, .cta, .menu-toggle, #hamburger, .hamburger');
    if (navish && (r.height < 44 || r.width < 44)) out.small.push(ev()); }
  // text blocks for the pixel contrast pass
  out.texts = [];
  for (const e of document.querySelectorAll('h1, h2, h3, p, a, button, li, span, small')) {
    if (!vis(e) || !e.textContent.trim()) continue; if ([...e.children].some(c => c.textContent.trim() && /^(P|H\d|LI|DIV)$/.test(c.tagName))) continue;
    const r = e.getBoundingClientRect(); if (r.bottom < 0 || r.top > innerHeight) continue;
    const s = getComputedStyle(e); const fs = parseFloat(s.fontSize);
    out.texts.push({sel: desc(e), x: r.left, y: r.top, w: r.width, h: r.height, color: s.color,
                    large: fs >= 24 || (fs >= 18.66 && +s.fontWeight >= 700)}); if (out.texts.length > 60) break; }
  return out; }"""


def _rgb(css: str):
    import re
    m = re.findall(r"[\d.]+", css or "")
    return tuple(int(float(v)) for v in m[:3]) if len(m) >= 3 else None


def _alpha(css: str) -> float:
    import re
    m = re.findall(r"[\d.]+", css or "")
    return float(m[3]) if len(m) >= 4 else 1.0


def _pixel_contrast(page, texts) -> List[str]:
    """Hide all text, screenshot, and compare each text colour with the WORST pixels behind its box."""
    from PIL import Image
    import images
    if not texts:
        return []
    page.add_style_tag(content="*{color:transparent!important;text-shadow:none!important;caret-color:transparent!important}"
                               " ::placeholder{color:transparent!important}")
    page.wait_for_timeout(60)
    png = page.screenshot()
    page.evaluate("document.querySelectorAll('style').forEach(s => { if (s.textContent.includes('color:transparent!important')) s.remove(); })")
    img = Image.open(io.BytesIO(png)).convert("RGB")
    bad = []
    for t in texts:
        fg = _rgb(t["color"])
        if not fg or _alpha(t["color"]) < 0.5:
            continue
        ix, iy = min(t["w"] * 0.25, t["h"] / 2), t["h"] * 0.2         # inside the box: skip rounded corners/borders
        box = (max(0, int(t["x"] + ix)), max(0, int(t["y"] + iy)),
               min(img.width, int(t["x"] + t["w"] - ix)), min(img.height, int(t["y"] + t["h"] - iy)))
        if box[2] - box[0] < 2 or box[3] - box[1] < 2:
            continue
        px = list(img.crop(box).resize((16, 8)).getdata())
        light = images.luminance(fg) > 0.4
        px.sort(key=images.luminance, reverse=light)            # worst background pixels for this text colour
        worst = px[: max(1, len(px) // 5)]
        bg = tuple(round(sum(c[i] for c in worst) / len(worst)) for i in range(3))
        ratio = images.contrast(fg, bg)
        need = 3.0 if t["large"] else 4.5
        if ratio < need:
            # the token follows the MEASURED background: dark background -> light text token; light -> dark token.
            # (on-accent is only for text on accent-filled surfaces, never for text over a dark photo overlay)
            token = "var(--text)" if images.luminance(bg) < 0.4 else "var(--bg)"
            bad.append(f"{t['sel']} {ratio:.1f}:1 (needs {need}:1; text rgb{fg} on rgb{bg}) -> "
                       f"{t['sel'].split('.', 1)[-1] and '.' + t['sel'].split('.', 1)[-1] if '.' in t['sel'] else t['sel']}"
                       f" {{ color: {token} }}")
    return bad


def check(page, w: int, image_needs: Optional[list] = None, tier: str = "normal") -> list:
    """Returns verifier Rows for one viewport."""
    from verifier import Row
    advisory = tier == "simple"
    m = page.evaluate(JS_MEASURE)
    rows = []

    def add(name, ok, detail, file="style.css"):
        rows.append(Row(w, "design: " + name, ok, "" if ok else detail, file, advisory=advisory))

    links = m.get("uaLinks") or []
    und = m.get("underlined") or []
    add("no default link colours or underlined nav links", not links and not und,
        "; ".join((links + [u + " underlined" for u in und])[:4]) + " -> set a { color: inherit; text-decoration: none }")
    lg = m.get("logo")
    if lg:
        add("logo on one line", lg["h"] <= lg["lh"] * 1.6 and not lg["underline"],
            f"{lg['sel']} height {lg['h']}px vs line-height {lg['lh']}px" + (", underlined" if lg["underline"] else "")
            + " -> white-space: nowrap; text-decoration: none")
    c = m.get("cta")
    if c:
        styled = _alpha(c["bg"]) > 0.1 and c["bg"] not in ("rgba(0, 0, 0, 0)", "transparent") and c["padX"] >= 24
        add("primary CTA is a styled button", styled and c["h"] >= 44 and not c["underline"],
            f"{c['sel']}: background {c['bg']}, horizontal padding {c['padX']:.0f}px, height {c['h']}px"
            + (", text-decoration underline" if c["underline"] else "")
            + " -> .btn-primary { display:inline-flex; min-height:44px; padding:14px 28px; background:var(--accent); "
              "color:var(--on-accent); text-decoration:none }")
    bad = _pixel_contrast(page, m.get("texts") or [])
    add("text contrast vs actual pixels (incl. over images)", not bad,
        "; ".join(bad[:4]))
    f = m.get("fonts") or {}
    loaded = {x.lower() for x in f.get("loaded") or []}
    unloaded = list(dict.fromkeys(x for x in (f.get("heading"), f.get("body")) if x and x.lower() not in GENERIC_FONTS
                                  and x.lower() not in loaded))
    add("declared fonts actually loaded", not unloaded,
        f"{', '.join(unloaded)} not loaded (fallback rendering) -> add the Google Fonts <link> in <head>", "index.html")
    meas = [x for x in m.get("measure") or [] if x["ch"] > 80 or x["ch"] < 30]
    add("paragraph measure 30-80ch", not meas,
        "; ".join(f"{x['sel']} ~{x['ch']}ch" for x in meas[:3]) + " -> p { max-width: 68ch }")
    gaps = []
    if (m.get("headerGap") or 0) > 8:
        gaps.append(f"{m['headerGap']}px band between header and first section")
    hg = [g["gap"] for g in m.get("headGaps") or []]
    if len(hg) >= 2:
        for i, g in enumerate(m["headGaps"]):
            others = sorted(hg[:i] + hg[i + 1:])
            med = others[len(others) // 2]                     # compare each gap with its NEIGHBOURS, not itself
            if g["gap"] > max(48, 2 * med):
                gaps.append(f"{g['sel']} heading-to-content gap {g['gap']}px (others ~{med}px)")
    elif hg and hg[0] > 64:
        gaps.append(f"{m['headGaps'][0]['sel']} heading-to-content gap {hg[0]}px")
    pads = m.get("sectionPads") or []
    if len(pads) >= 2 and min(pads) > 0 and max(pads) / min(pads) > 1.5:
        gaps.append(f"section paddings vary {min(pads)}-{max(pads)}px")
    add("spacing on the scale (no bands, no outsized gaps)", not gaps, "; ".join(gaps[:3]) + " -> use the spacing tokens")
    problems = []
    for im in m.get("imgs") or []:
        if im["broken"]:
            problems.append(f"{im['sel']} is broken")
        elif not (im["alt"] and im["w"] and im["h"]):
            problems.append(f"{im['sel']} missing " + "/".join(k for k in ("alt", "width", "height")
                                                              if not im[{'alt': 'alt', 'width': 'w', 'height': 'h'}[k]]))
        elif im["nw"] and im["rw"] > im["nw"] * 1.15:
            problems.append(f"{im['sel']} upscaled {im['nw']}px -> {im['rw']:.0f}px")
    groups = {}
    for im in m.get("imgs") or []:
        if im["ratio"]:
            groups.setdefault(im["group"], []).append(im["ratio"])
    for g, rs in groups.items():
        if len(rs) >= 2 and max(rs) / min(rs) > 1.06:
            problems.append(f"aspect ratios differ in {g}: {min(rs)}-{max(rs)}")
    if image_needs and len(m.get("imgs") or []) < len(image_needs):
        problems.append(f"{len(image_needs)} image needs but only {len(m.get('imgs') or [])} <img>"
                        + (f" and {m['gradientBoxes']} gradient placeholder box(es)" if m.get("gradientBoxes") else ""))
    add("images real, sized, consistent", not problems, "; ".join(problems[:4]), "index.html")
    h = m.get("hero")
    if h and tier != "simple":
        flat = not h["media"] and h["center"]
        add("hero is not a flat colour block", not flat,
            f"{h['sel']} has no image" + (" (gradient only)" if h["gradientOnly"] else "") + " and centred text -> "
            "full-bleed photo with overlay or a split layout", "index.html")
    small = m.get("small") or []
    over = (m.get("headerOverlap") or 0) > 0
    add("tap targets >= 44px, header not over content", not small and not over,
        "; ".join(small[:4]) + (f"; fixed header covers the h1 by {m['headerOverlap']}px" if over else ""))
    return rows
