"""Licensed stock photography for generated sites (an ENGINE step: no model ever touches an image URL).

Providers: Pexels, Pixabay, Unsplash. Each has a Policy written from its published API terms (read 2026-11-17):

  Pexels   - auth `Authorization: <key>`; 200 req/h, 20k/month; show a prominent link to Pexels and credit the
             photographer when possible ("Photo by X on Pexels", linking the photo page). The docs say nothing
             about hotlinking or caching, so we DOWNLOAD the sizes we need into images/ (allowed by the licence).
  Pixabay  - `key` query param; 100 req/60 s; search requests must be cached 24 h; PERMANENT HOTLINKING IS NOT
             ALLOWED (webformatURL expires after 24 h): images must be DOWNLOADED to your own server. Show where
             images come from when search results are displayed.
  Unsplash - auth `Authorization: Client-ID <key>`; 50 req/h demo, 1000 production; image URLs returned by the
             API MUST BE HOTLINKED (keep the ixid param), and every use must hit links.download_location once;
             attribute photographer + Unsplash. So Unsplash images are NOT stored: the page uses
             images.unsplash.com URLs with &w= for the srcset. (Pixels are fetched in memory only, to measure
             overlay contrast.)

Keys live in the Windows Credential Manager (secrets_store ids img_pexels / img_pixabay / img_unsplash), never in
settings.json or logs. Without a key, or when every fetch fails, palette-coloured SVG art is generated and the run
report says "no licensed images fetched"."""
from __future__ import annotations

import io
import json
import re
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional

import redact
import secrets_store

WIDTHS = (480, 960, 1600)
PURPOSES = ("hero", "card", "about", "gallery", "background")
UA = "TandemAI-site-builder/1.0"


@dataclass
class Policy:
    name: str
    hotlink: bool                  # True: must hotlink provider URLs (Unsplash). False: download into images/
    ping_download: bool            # must call a download-tracking endpoint on use
    cache_hours: int               # minimum cache time for identical search requests
    rate: str
    credit: str                    # attribution template
    site: str
    footer_credit_required: bool


POLICIES = {
    "pexels": Policy("Pexels", False, False, 0, "200/hour, 20,000/month",
                     'Photo by <a href="{author_url}">{author}</a> on <a href="{page}">Pexels</a>',
                     "https://www.pexels.com", True),
    "pixabay": Policy("Pixabay", False, False, 24, "100 per 60 s",
                      'Image by <a href="{author_url}">{author}</a> from <a href="{page}">Pixabay</a>',
                      "https://pixabay.com", True),
    "unsplash": Policy("Unsplash", True, True, 0, "50/hour demo, 1,000/hour production",
                       'Photo by <a href="{author_url}?utm_source=tandem_ai&utm_medium=referral">{author}</a> on '
                       '<a href="https://unsplash.com/?utm_source=tandem_ai&utm_medium=referral">Unsplash</a>',
                       "https://unsplash.com", True),
}


@dataclass
class Candidate:
    provider: str
    id: str
    width: int
    height: int
    preview: str                   # small URL for analysis
    full: str                      # largest URL we may use
    author: str = ""
    author_url: str = ""
    page: str = ""
    description: str = ""
    color: str = ""                # provider average colour, '#rrggbb'
    rank: int = 0
    extra: dict = field(default_factory=dict)


Fetch = Callable[[str, dict], bytes]


def http_get(url: str, headers: dict) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA, **headers})
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.read()


class ImageProvider:
    pid = ""

    def scrub(self, msg: str) -> str:
        """Remove this provider's key from any text before it is logged (the generic redactor cannot know
        every key format)."""
        msg = redact.redact(str(msg))
        return msg.replace(self.key, "***") if self.key else msg

    def __init__(self, key: str, fetch: Fetch = http_get):
        self.key, self.fetch = key, fetch

    @property
    def terms(self) -> Policy:
        return POLICIES[self.pid]

    def search(self, query: str, orientation: str = "landscape", count: int = 6) -> List[Candidate]:
        raise NotImplementedError

    def download(self, c: Candidate, width: int) -> bytes:
        return self.fetch(self.sized_url(c, width), {})

    def sized_url(self, c: Candidate, width: int) -> str:
        return c.full

    def license_info(self, c: Candidate) -> dict:
        p = self.terms
        return {"provider": p.name, "author": c.author, "author_url": c.author_url, "page": c.page,
                "license": f"{p.name} License", "credit_html": p.credit.format(author=c.author or p.name,
                                                                              author_url=c.author_url or p.site,
                                                                              page=c.page or p.site)}

    def on_use(self, c: Candidate) -> None:
        pass

    def _json(self, url: str, headers: dict) -> dict:
        return json.loads(self.fetch(url, headers).decode("utf-8"))


class Pexels(ImageProvider):
    pid = "pexels"

    def search(self, query, orientation="landscape", count=6):
        q = urllib.parse.urlencode({"query": query, "orientation": orientation, "per_page": count})
        d = self._json(f"https://api.pexels.com/v1/search?{q}", {"Authorization": self.key})
        return [Candidate("pexels", str(p["id"]), p["width"], p["height"], p["src"]["medium"], p["src"]["original"],
                          p.get("photographer", ""), p.get("photographer_url", ""), p.get("url", ""),
                          p.get("alt", ""), p.get("avg_color", ""), i) for i, p in enumerate(d.get("photos", []))]

    def sized_url(self, c, width):
        return f"{c.full}?auto=compress&cs=tinysrgb&w={width}"


class Pixabay(ImageProvider):
    pid = "pixabay"
    _cache: Dict[str, tuple] = {}

    def search(self, query, orientation="landscape", count=6):
        o = {"landscape": "horizontal", "portrait": "vertical"}.get(orientation, "all")
        q = urllib.parse.urlencode({"key": self.key, "q": query[:100], "orientation": o, "image_type": "photo",
                                    "per_page": max(3, count), "safesearch": "true"})
        hit = self._cache.get(q)
        if hit and time.time() - hit[0] < 24 * 3600:           # terms: cache requests for 24 h
            d = hit[1]
        else:
            d = self._json(f"https://pixabay.com/api/?{q}", {})
            self._cache[q] = (time.time(), d)
        return [Candidate("pixabay", str(h["id"]), h["imageWidth"], h["imageHeight"], h["webformatURL"],
                          h["largeImageURL"], h.get("user", ""), f"https://pixabay.com/users/{h.get('user', '')}-"
                          f"{h.get('user_id', '')}/", h.get("pageURL", ""), h.get("tags", ""), "", i)
                for i, h in enumerate(d.get("hits", [])[:count])]


class Unsplash(ImageProvider):
    pid = "unsplash"

    def search(self, query, orientation="landscape", count=6):
        o = {"square": "squarish"}.get(orientation, orientation)
        q = urllib.parse.urlencode({"query": query, "orientation": o, "per_page": min(count, 30)})
        d = self._json(f"https://api.unsplash.com/search/photos?{q}", {"Authorization": f"Client-ID {self.key}"})
        out = []
        for i, p in enumerate(d.get("results", [])):
            u = p.get("user") or {}
            out.append(Candidate("unsplash", p["id"], p["width"], p["height"], p["urls"]["small"], p["urls"]["raw"],
                                 u.get("name", ""), (u.get("links") or {}).get("html", ""),
                                 (p.get("links") or {}).get("html", ""), p.get("alt_description") or
                                 p.get("description") or "", p.get("color", ""), i,
                                 {"download_location": (p.get("links") or {}).get("download_location", "")}))
        return out

    def sized_url(self, c, width):
        sep = "&" if "?" in c.full else "?"
        return f"{c.full}{sep}w={width}&q=80&fm=jpg&fit=crop"            # keeps ixid from the raw URL

    def on_use(self, c):
        loc = c.extra.get("download_location")
        if loc:                                                         # terms: trigger a download event per use
            try:
                self.fetch(loc, {"Authorization": f"Client-ID {self.key}"})
            except Exception:
                pass


PROVIDERS = {"pexels": Pexels, "pixabay": Pixabay, "unsplash": Unsplash}


def key_id(pid: str) -> str:
    return f"img_{pid}"


def enabled_providers(cfg: Optional[dict] = None, fetch: Fetch = http_get) -> List[ImageProvider]:
    cfg = cfg if cfg is not None else _settings_images()
    out = []
    for pid in ("pexels", "unsplash", "pixabay"):
        if not (cfg.get(pid) or {}).get("enabled", True):
            continue
        k = secrets_store.get_key(key_id(pid))
        if k:
            out.append(PROVIDERS[pid](k, fetch))
    return out


def _settings_images() -> dict:
    try:
        import settings
        return settings.get().data.get("images") or {}
    except Exception:
        return {}


def test_provider(pid: str, fetch: Fetch = http_get) -> str:
    k = secrets_store.get_key(key_id(pid))
    if not k:
        return "no key saved"
    try:
        n = len(PROVIDERS[pid](k, fetch).search("coffee cup", "landscape", 3))
        return f"OK: {n} results"
    except Exception as e:
        return "failed: " + (redact.redact(str(e)).replace(k, "***"))[:160]


# ── colour maths ──────────────────────────────────────────────────────────────────────────────
def hex_rgb(h: str):
    h = (h or "").lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    try:
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        return None


def luminance(rgb) -> float:
    def ch(v):
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = rgb
    return 0.2126 * ch(r) + 0.7152 * ch(g) + 0.0722 * ch(b)


def contrast(a, b) -> float:
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def overlay_alpha(region_rgb, text_rgb, overlay_rgb, target: float = 4.5) -> float:
    """Smallest overlay opacity (0..0.95, step 0.05) so text over (image blended with overlay) reaches target.
    Uses the LIGHTEST/DARKEST pixel average the caller passes as the worst case."""
    a = 0.0
    while a <= 0.95:
        mixed = tuple(round(o * a + r * (1 - a)) for r, o in zip(region_rgb, overlay_rgb))
        if contrast(mixed, text_rgb) >= target:
            return round(a, 2)
        a += 0.05
    return 0.95


def _worst_region(img, text_rgb, box=(0.0, 0.25, 0.6, 0.85)):
    """Average colour of the brightest-vs-text quarter of the text area (left-aligned hero copy)."""
    from PIL import Image
    w, h = img.size
    reg = img.crop((int(box[0] * w), int(box[1] * h), int(box[2] * w), int(box[3] * h))).convert("RGB")
    reg = reg.resize((24, 16), Image.BILINEAR)
    px = list(reg.getdata())
    light_text = luminance(text_rgb) > 0.4
    px.sort(key=luminance, reverse=light_text)            # worst pixels for this text colour first
    worst = px[: max(1, len(px) // 4)]
    return tuple(round(sum(c[i] for c in worst) / len(worst)) for i in range(3))


# ── selection ─────────────────────────────────────────────────────────────────────────────────
def score(c: Candidate, need: dict, palette: dict) -> float:
    s = 10.0 - c.rank                                                 # provider relevance
    ar = c.width / max(1, c.height)
    want = need.get("orientation", "landscape")
    s += 3 if (want == "landscape" and ar > 1.2) or (want == "portrait" and ar < 0.85) or \
        (want == "square" and 0.85 <= ar <= 1.2) else -3
    s += 2 if c.width >= int(need.get("min_width") or 1200) else -4
    bg, cc = hex_rgb(palette.get("bg", "")), hex_rgb(c.color)
    if bg and cc:
        s -= sum((a - b) ** 2 for a, b in zip(bg, cc)) ** 0.5 / 80      # closer to the palette is better
        if need.get("text_overlay"):
            s -= luminance(cc) * 4                                    # darker images take light text better
    return s


def pick(cands: List[Candidate], need: dict, palette: dict, vision: Optional[Callable] = None) -> Optional[Candidate]:
    if not cands:
        return None
    if vision:
        try:
            i = vision(cands, need, palette)
            if isinstance(i, int) and 0 <= i < len(cands):
                return cands[i]
        except Exception:
            pass
    return max(cands, key=lambda c: score(c, need, palette))


# ── pipeline ──────────────────────────────────────────────────────────────────────────────────
@dataclass
class ImageResult:
    id: str
    purpose: str
    src: str
    srcset: str
    width: int
    height: int
    alt: str
    provider: str = ""
    credit_html: str = ""
    overlay: str = ""              # css colour for the text overlay token, e.g. rgba(26,18,16,0.55)
    fallback: bool = False


def _fallback_svg(ws: Path, need: dict, palette: dict) -> ImageResult:
    nid = need["id"]
    w, h = (1600, 900) if need.get("orientation", "landscape") == "landscape" else \
        ((1200, 1200) if need.get("orientation") == "square" else (900, 1200))
    bg, sf, ac = palette.get("bg", "#1a1210"), palette.get("surface", "#2a1d15"), palette.get("accent", "#d98c3f")
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}">'
           f'<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="{sf}"/>'
           f'<stop offset="1" stop-color="{bg}"/></linearGradient></defs><rect width="{w}" height="{h}" fill="url(#g)"/>'
           f'<circle cx="{w * .72:.0f}" cy="{h * .42:.0f}" r="{min(w, h) * .26:.0f}" fill="{ac}" opacity=".18"/>'
           f'<circle cx="{w * .8:.0f}" cy="{h * .6:.0f}" r="{min(w, h) * .14:.0f}" fill="{ac}" opacity=".28"/></svg>')
    (ws / "images").mkdir(exist_ok=True)
    (ws / "images" / f"{nid}.svg").write_text(svg, encoding="utf-8")
    return ImageResult(nid, need.get("purpose", ""), f"images/{nid}.svg", "", w, h, need.get("alt_hint") or "",
                       fallback=True, overlay="rgba(0,0,0,0.45)")


def process(ws, needs: List[dict], palette: dict, providers: Optional[List[ImageProvider]] = None,
            vision: Optional[Callable] = None, log: Callable[[str], None] = lambda s: None) -> dict:
    """Fetch, choose, size and record every image need. Returns {"images": {id: ImageResult}, "report": str,
    "fallbacks": [ids]}. Writes images/, ATTRIBUTION.md. Never raises for a provider failure."""
    from PIL import Image
    ws = Path(ws)
    providers = enabled_providers() if providers is None else providers
    text_rgb = hex_rgb(palette.get("text", "#f3e6d8")) or (243, 230, 216)
    over_rgb = hex_rgb(palette.get("bg", "#1a1210")) or (26, 18, 16)
    out: Dict[str, ImageResult] = {}
    credits = []
    for need in needs[:8]:
        nid = re.sub(r"[^a-z0-9-]+", "-", str(need.get("id", "img")).lower()).strip("-") or "img"
        need = {**need, "id": nid}
        res = None
        for prov in providers:
            try:
                cands = prov.search(need.get("query", ""), need.get("orientation", "landscape"), 6)
            except Exception as e:
                log(f"images: {prov.terms.name} search failed for {nid}: {prov.scrub(e)[:120]}")
                continue
            c = pick(cands, need, palette, vision)
            if not c:
                continue
            try:
                raw = prov.download(c, 960) if prov.terms.hotlink else prov.download(c, 1600)
                img = Image.open(io.BytesIO(raw)).convert("RGB")
            except Exception as e:
                log(f"images: download failed for {nid} ({prov.terms.name}): {prov.scrub(e)[:120]}")
                continue
            ratio = img.height / max(1, img.width)
            lic = prov.license_info(c)
            vis_alt = getattr(vision, "last_alt", "") if vision else ""      # Vision model alt text when it chose
            alt = (vis_alt or need.get("alt_hint") or c.description or need.get("query", "")).strip()[:140]
            overlay = ""
            if need.get("text_overlay") or need.get("purpose") == "hero":
                a = overlay_alpha(_worst_region(img, text_rgb), text_rgb, over_rgb)
                overlay = f"rgba({over_rgb[0]},{over_rgb[1]},{over_rgb[2]},{a})"
            if prov.terms.hotlink:                                    # Unsplash: hotlink, never store
                widths = [w for w in WIDTHS if w <= c.width] or [min(WIDTHS)]
                srcset = ", ".join(f"{prov.sized_url(c, w)} {w}w" for w in widths)
                src, w0 = prov.sized_url(c, widths[-1]), widths[-1]
            else:                                                     # Pexels / Pixabay: store locally
                (ws / "images").mkdir(exist_ok=True)
                widths = [w for w in WIDTHS if w <= img.width] or [img.width]
                parts = []
                for w in widths:
                    im = img if w == img.width else img.resize((w, round(w * ratio)), Image.LANCZOS)
                    im.save(ws / "images" / f"{nid}-{w}.jpg", "JPEG", quality=80, optimize=True, progressive=True)
                    try:
                        im.save(ws / "images" / f"{nid}-{w}.webp", "WEBP", quality=78)
                    except Exception:
                        pass
                    parts.append(f"images/{nid}-{w}.jpg {w}w")
                srcset, src, w0 = ", ".join(parts), f"images/{nid}-{widths[-1]}.jpg", widths[-1]
            prov.on_use(c)
            res = ImageResult(nid, need.get("purpose", ""), src, srcset, w0, round(w0 * ratio), alt, prov.pid,
                              lic["credit_html"], overlay)
            credits.append((nid, lic))
            break
        if res is None:
            res = _fallback_svg(ws, need, palette)
        out[nid] = res
    if credits:
        lines = ["# Image credits", "", "| image | source | author | license | link |", "|---|---|---|---|---|"]
        for nid, lic in credits:
            lines.append(f"| {nid} | {lic['provider']} | {lic['author']} | {lic['license']} | {lic['page']} |")
        (ws / "ATTRIBUTION.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    fallbacks = [k for k, v in out.items() if v.fallback]
    report = (f"images: {len(out) - len(fallbacks)} licensed, {len(fallbacks)} generated"
              + ("" if len(fallbacks) < len(out) else " - no licensed images fetched"))
    return {"images": out, "report": report, "fallbacks": fallbacks,
            "credits": sorted({lic["credit_html"] for _, lic in credits}),
            "providers_used": sorted({lic["provider"] for _, lic in credits})}


def markup_block(result: dict) -> str:
    """The exact instruction the Coder gets for images: local paths and attributes, nothing to invent."""
    imgs = result.get("images") or {}
    if not imgs:
        return ""
    lines = ["IMAGES (use exactly these; never invent other image paths or URLs):"]
    for r in imgs.values():
        lazy = "" if r.purpose == "hero" else ' loading="lazy"'
        ss = f' srcset="{r.srcset}" sizes="(min-width: 1024px) 50vw, 100vw"' if r.srcset else ""
        lines.append(f'- {r.id} ({r.purpose}): <img src="{r.src}"{ss} width="{r.width}" height="{r.height}" '
                     f'alt="{r.alt}"{lazy} decoding="async">'
                     + (f"  text overlay token: --overlay-{r.id}: {r.overlay}" if r.overlay else ""))
    lines.append("Images use object-fit: cover inside a fixed aspect-ratio box; cards share one aspect ratio.")
    if result.get("credits"):
        lines.append("FOOTER CREDIT LINE (required by the image licence): " + " · ".join(result["credits"]))
    return "\n".join(lines)
