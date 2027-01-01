"""Licensed stock photography for generated sites (an ENGINE step: no model ever touches an image URL).

Providers: Pexels, Pixabay, Unsplash, Flickr, Openverse, Wikimedia Commons. Each has a Policy written from its
published API terms (Pexels/Pixabay/Unsplash read 2026-11-17; the rest 2026-11-19):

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

  Flickr   - `api_key` query param; 3600 req/h. Search is restricted to the licence ids that allow commercial
             reuse (4, 5, 7, 9, 10); the CC ones REQUIRE naming the photographer and the licence, so the credit
             line carries both. Downloaded into images/.
  Openverse- NO KEY NEEDED (anonymous: 20 req/min, 200/day; a key only raises that). Aggregates CC and
             public-domain images; `license_type=commercial` keeps results reusable. CC attribution requires the
             title, author and licence name with a link, which license_info builds per result. Downloaded.
  Commons  - Wikimedia Commons through the MediaWiki API; NO KEY NEEDED. Author and licence come from each
             file's extmetadata (HTML, so it is stripped). Downloaded.

Keys live in the Windows Credential Manager (secrets_store ids img_<provider>), never in settings.json or logs.
Openverse and Commons work with no key at all, so a fresh install still gets real photographs; when every provider
fails, palette-coloured SVG art is generated and the run report says "no licensed images fetched"."""
from __future__ import annotations

import io
import json
import re
import threading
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
    needs_key: bool = True         # False: works with no API key (Openverse, Wikimedia Commons)
    key_url: str = ""              # where the user gets a key
    note: str = ""                 # one line shown in the settings tab


POLICIES = {
    "pexels": Policy("Pexels", False, False, 0, "200/hour, 20,000/month",
                     'Photo by <a href="{author_url}">{author}</a> on <a href="{page}">Pexels</a>',
                     "https://www.pexels.com", True, key_url="https://www.pexels.com/api/",
                     note="Free key, curated modern photography; the best default for landing pages."),
    "pixabay": Policy("Pixabay", False, False, 24, "100 per 60 s",
                      'Image by <a href="{author_url}">{author}</a> from <a href="{page}">Pixabay</a>',
                      "https://pixabay.com", True, key_url="https://pixabay.com/api/docs/",
                      note="Free key; search results are cached 24 h and files are stored locally, as its terms require."),
    "unsplash": Policy("Unsplash", True, True, 0, "50/hour demo, 1,000/hour production",
                       'Photo by <a href="{author_url}?utm_source=tandem_ai&utm_medium=referral">{author}</a> on '
                       '<a href="https://unsplash.com/?utm_source=tandem_ai&utm_medium=referral">Unsplash</a>',
                       "https://unsplash.com", True, key_url="https://unsplash.com/developers",
                       note="Free key; its terms require hotlinking, so these photos are not stored in the build."),
    "openverse": Policy("Openverse", False, False, 1, "20 per minute, 200 per day (anonymous)",
                        '"{title}" by <a href="{author_url}">{author}</a>, '
                        '<a href="{license_url}">{license}</a>, via <a href="{page}">Openverse</a>',
                        "https://openverse.org", True, needs_key=False,
                        note="No key needed. Creative-Commons and public-domain images from 90+ sources; "
                             "the licence name is put in the credit line, which CC requires."),
    "commons": Policy("Wikimedia Commons", False, False, 1, "no published limit; be polite",
                      '"{title}" by {author}, <a href="{license_url}">{license}</a>, '
                      'via <a href="{page}">Wikimedia Commons</a>',
                      "https://commons.wikimedia.org", True, needs_key=False,
                      note="No key needed. Public-domain and CC media; strong for places, food, objects and history, "
                           "weaker for polished commercial photography."),
    "flickr": Policy("Flickr", False, False, 1, "3,600 per hour",
                     '"{title}" by <a href="{author_url}">{author}</a>, '
                     '<a href="{license_url}">{license}</a>, via <a href="{page}">Flickr</a>',
                     "https://www.flickr.com", True, key_url="https://www.flickr.com/services/apps/create/apply/",
                     note="Free key. Only commercially reusable Creative-Commons and public-domain photos are "
                          "searched; attribution is mandatory."),
}

# Order the engine tries providers in: keyed, curated sources first, open archives as the fallback.
ORDER = ("pexels", "unsplash", "pixabay", "flickr", "openverse", "commons")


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

    def headers(self) -> dict:
        """Extra headers for this provider's file downloads (Wikimedia asks for a descriptive User-Agent)."""
        return {}

    def download(self, c: Candidate, width: int) -> bytes:
        return self.fetch(self.sized_url(c, width), self.headers())

    def sized_url(self, c: Candidate, width: int) -> str:
        return c.full

    def license_info(self, c: Candidate) -> dict:
        p = self.terms
        name = c.extra.get("license") or f"{p.name} License"
        return {"provider": p.name, "author": c.author, "author_url": c.author_url, "page": c.page,
                "license": name,
                "credit_html": p.credit.format(author=c.author or "Unknown author",
                                               author_url=c.author_url or p.site,
                                               page=c.page or p.site,
                                               title=c.extra.get("title") or c.description[:60] or "Untitled",
                                               license=name,
                                               license_url=c.extra.get("license_url") or p.site)}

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


_CC_URL = {
    "cc0": "https://creativecommons.org/publicdomain/zero/1.0/",
    "pdm": "https://creativecommons.org/publicdomain/mark/1.0/",
}


def _cc_url(code: str, version: str = "") -> str:
    code = (code or "").lower()
    if code in _CC_URL:
        return _CC_URL[code]
    if code.startswith("by"):
        return f"https://creativecommons.org/licenses/{code}/{version or '4.0'}/"
    return "https://creativecommons.org/"


# Wikimedia's User-Agent policy asks every client to identify itself; a bare token draws tighter anon limits.
WM_UA = f"{UA} (Wikimedia Commons content for a locally generated site; occasional single-file fetches)"

# Wikimedia only renders thumbnails at these widths (HTTP 400 "Use thumbnail sizes listed on w.wiki/GHai").
WM_WIDTHS = (320, 400, 640, 800, 1024, 1280, 1920, 2560)


def wm_width(width: int) -> int:
    return next((w for w in WM_WIDTHS if w >= width), WM_WIDTHS[-1])


def _wikimedia_thumb(url: str, width: int) -> str:
    """Wikimedia rate-limits anonymous downloads of original files (HTTP 429) but serves thumbnails freely, so
    rewrite an upload.wikimedia.org file URL to its thumbnailed form. Any other URL is returned unchanged."""
    m = re.match(r"https://upload\.wikimedia\.org/(wikipedia/[^/]+)/(\w/\w\w/(.+\.(?:jpg|jpeg|png)))$", url, re.I)
    if not m:
        return url
    # thumb.wikimedia.org is the thumbnailer host the MediaWiki API itself hands out; the original file on
    # upload.wikimedia.org is rate-limited for anonymous clients.
    return (f"https://thumb.wikimedia.org/{m.group(1)}/thumb/{m.group(2)}"
            f"/{wm_width(width)}px-{m.group(3).rsplit('/', 1)[-1]}")


def _strip_html(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", s or "")).strip()


class Openverse(ImageProvider):
    """Openverse (openverse.org) aggregates Creative-Commons and public-domain images from 90+ sources.
    Anonymous use needs no key (20 req/min, 200/day). The licence name and URL MUST appear in the credit
    line, so license_info takes them from each result and the footer line carries them."""
    pid = "openverse"
    _cache: Dict[str, tuple] = {}

    def search(self, query, orientation="landscape", count=6):
        ar = {"landscape": "wide", "portrait": "tall", "square": "square"}.get(orientation, "wide")
        q = urllib.parse.urlencode({"q": query[:200], "page_size": max(3, min(count, 20)), "mature": "false",
                                    "license_type": "commercial", "aspect_ratio": ar})
        hit = self._cache.get(q)
        if hit and time.time() - hit[0] < 3600:
            d = hit[1]
        else:
            d = self._json(f"https://api.openverse.org/v1/images/?{q}", {})
            self._cache[q] = (time.time(), d)
        out = []
        for i, r in enumerate(d.get("results", [])[:count]):
            lic = (r.get("license") or "").lower()
            out.append(Candidate("openverse", str(r.get("id", "")), int(r.get("width") or 0),
                                 int(r.get("height") or 0), r.get("thumbnail") or r.get("url", ""),
                                 r.get("url", ""), r.get("creator", ""), r.get("creator_url", ""),
                                 r.get("foreign_landing_url", ""), _strip_html(r.get("title", "")), "", i,
                                 {"title": _strip_html(r.get("title", "")),
                                  "tags": [str(t.get("name", "")) for t in (r.get("tags") or [])
                                           if isinstance(t, dict)][:30],
                                  "license": f"CC {lic.upper()} {r.get('license_version', '')}".strip()
                                  if lic.startswith("by") else (lic.upper() or "CC"),
                                  "license_url": r.get("license_url") or _cc_url(lic, r.get("license_version", ""))}))
        return [c for c in out if c.full]

    def sized_url(self, c, width):
        return _wikimedia_thumb(c.full, width)

    def download(self, c, width):
        url = self.sized_url(c, width)
        return self.fetch(url, {"User-Agent": WM_UA} if "wikimedia.org" in url else {})


class WikimediaCommons(ImageProvider):
    """Wikimedia Commons via the MediaWiki API: no key, public-domain and CC media. Files are downloaded and
    resized locally; credit (author + licence) comes from each file's extmetadata, which is HTML, so it is
    stripped before it reaches the page."""
    pid = "commons"
    _cache: Dict[str, tuple] = {}

    def search(self, query, orientation="landscape", count=6):
        q = urllib.parse.urlencode({"action": "query", "format": "json", "formatversion": "2",
                                    "generator": "search", "gsrsearch": f"filetype:bitmap {query}"[:300],
                                    "gsrnamespace": "6", "gsrlimit": max(3, min(count * 2, 20)),
                                    "prop": "imageinfo", "iiprop": "url|size|mime|extmetadata",
                                    "iiurlwidth": str(wm_width(max(WIDTHS)))})
        hit = self._cache.get(q)
        if hit and time.time() - hit[0] < 3600:
            d = hit[1]
        else:
            d = self._json(f"https://commons.wikimedia.org/w/api.php?{q}", self.headers())
            self._cache[q] = (time.time(), d)
        out = []
        for i, p in enumerate((d.get("query") or {}).get("pages") or []):
            info = (p.get("imageinfo") or [{}])[0]
            if not info.get("url") or info.get("mime") not in ("image/jpeg", "image/png", "image/webp"):
                continue
            meta = info.get("extmetadata") or {}

            def m(k):
                return _strip_html((meta.get(k) or {}).get("value", ""))
            title = re.sub(r"^File:|\.\w+$", "", p.get("title", "")).strip()
            # Use the thumbnailer, never the original file: anonymous downloads of originals are rate-limited (429)
            # and a 1600 px JPEG is all the page needs.
            full = info.get("thumburl") or info["url"]
            w = int(info.get("thumbwidth") or info.get("width") or 0)
            h = int(info.get("thumbheight") or info.get("height") or 0)
            if info.get("thumbwidth") and int(info["thumbwidth"]) > int(info.get("width") or 0):
                full, w, h = info["url"], int(info["width"]), int(info.get("height") or 0)  # never upscale
            preview = re.sub(r"/\d+px-", "/640px-", full) if "thumb" in full else full
            out.append(Candidate("commons", str(p.get("pageid", "")), w, h, preview, full,
                                 m("Artist") or "Wikimedia Commons", info.get("descriptionurl", ""),
                                 info.get("descriptionurl", ""), m("ImageDescription")[:200] or title, "", i,
                                 {"title": title, "license": m("LicenseShortName") or m("UsageTerms") or "see file page",
                                  "license_url": (meta.get("LicenseUrl") or {}).get("value", "")
                                  or info.get("descriptionurl", "")}))
            if len(out) >= count:
                break
        return out

    def headers(self):
        return {"User-Agent": WM_UA}

    def sized_url(self, c, width):
        return c.full if "/thumb/" in c.full else _wikimedia_thumb(c.full, width)


class Flickr(ImageProvider):
    """Flickr photo search restricted to the licence ids that allow commercial reuse: 4 (CC BY), 5 (CC BY-SA),
    7 (no known copyright restrictions), 9 (CC0) and 10 (Public Domain Mark). Attribution is mandatory for the
    CC ones, so the credit line names the photographer and the licence."""
    pid = "flickr"
    LICENSES = {"4": ("CC BY 2.0", "https://creativecommons.org/licenses/by/2.0/"),
                "5": ("CC BY-SA 2.0", "https://creativecommons.org/licenses/by-sa/2.0/"),
                "7": ("No known copyright restrictions", "https://www.flickr.com/commons/usage/"),
                "9": ("CC0 1.0", _CC_URL["cc0"]),
                "10": ("Public Domain Mark 1.0", _CC_URL["pdm"])}

    def search(self, query, orientation="landscape", count=6):
        q = urllib.parse.urlencode({"method": "flickr.photos.search", "api_key": self.key, "text": query[:200],
                                    "license": "4,5,7,9,10", "sort": "relevance", "safe_search": "1",
                                    "media": "photos", "content_types": "0",
                                    "extras": "url_l,url_c,url_m,owner_name,license,description,o_dims",
                                    "per_page": max(3, min(count * 2, 30)), "format": "json",
                                    "nojsoncallback": "1"})
        d = self._json(f"https://api.flickr.com/services/rest/?{q}", {})
        if d.get("stat") != "ok":
            raise RuntimeError(f"flickr: {d.get('message') or d.get('stat')}")
        out = []
        for i, p in enumerate(((d.get("photos") or {}).get("photo") or [])):
            for sz in ("l", "c", "m"):
                if p.get(f"url_{sz}"):
                    url, w, h = p[f"url_{sz}"], int(p.get(f"width_{sz}") or 0), int(p.get(f"height_{sz}") or 0)
                    break
            else:
                continue
            name, lic_url = self.LICENSES.get(str(p.get("license")), ("Flickr licence", self.terms.site))
            owner = p.get("owner", "")
            out.append(Candidate("flickr", str(p.get("id", "")), w, h, p.get("url_m") or url, url,
                                 p.get("ownername") or owner, f"https://www.flickr.com/people/{owner}/",
                                 f"https://www.flickr.com/photos/{owner}/{p.get('id', '')}/",
                                 _strip_html((p.get("description") or {}).get("_content", ""))[:200]
                                 or _strip_html(p.get("title", "")), "", i,
                                 {"title": _strip_html(p.get("title", "")) or "Untitled", "license": name,
                                  "license_url": lic_url}))
            if len(out) >= count:
                break
        return out


PROVIDERS = {"pexels": Pexels, "pixabay": Pixabay, "unsplash": Unsplash, "flickr": Flickr,
             "openverse": Openverse, "commons": WikimediaCommons}


def key_id(pid: str) -> str:
    return f"img_{pid}"


def enabled_providers(cfg: Optional[dict] = None, fetch: Fetch = http_get) -> List[ImageProvider]:
    """Providers the engine may use, best first. A provider whose terms need no key (Openverse, Wikimedia
    Commons) is used as soon as it is enabled; a keyed one only once its key is in the Credential Manager."""
    cfg = cfg if cfg is not None else _settings_images()
    out = []
    for pid in ORDER:
        if not (cfg.get(pid) or {}).get("enabled", True):
            continue
        if not POLICIES[pid].needs_key:
            out.append(PROVIDERS[pid]("", fetch))
            continue
        k = secrets_store.get_key(key_id(pid))
        if k:
            out.append(PROVIDERS[pid](k, fetch))
    first = cfg.get("source") or ""                  # the source picked in the left panel; the others stay as backup
    return sorted(out, key=lambda p: p.pid != first)


def _settings_images() -> dict:
    try:
        import settings
        return settings.get().data.get("images") or {}
    except Exception:
        return {}


def test_provider(pid: str, fetch: Fetch = http_get) -> str:
    k = secrets_store.get_key(key_id(pid)) if POLICIES[pid].needs_key else ""
    if POLICIES[pid].needs_key and not k:
        return "no key saved"
    try:
        prov = PROVIDERS[pid](k, fetch)
        n = len(prov.search("coffee cup", "landscape", 3))
        return f"OK: {n} results"
    except Exception as e:
        return "failed: " + PROVIDERS[pid](k, fetch).scrub(e)[:160]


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
    s += 6 * relevance(c, need.get("query", ""))[0]                   # its title or tags name what was searched for
    s += 5 * title_relevance(c, need.get("query", ""))                # ...in its own title, not just a tag list
    if promotional(c):
        s -= 6                                                        # promo posts: watermarks, branded props
    s += min(4, 2 * scenic(c))                                        # tagged as a photo of a place / thing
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


# Open archives (Openverse, Commons) return flags, logos, maps and posters for place names; none of them is the
# photo a page needs unless the search itself asked for one.
OFF_TOPIC = ("flag", "flags", "logo", "map", "maps", "coat of arms", "emblem", "mascot", "mascots", "poster",
             "diagram", "chart", "stamp", "seal", "screenshot", "document", "signage", "banner", "graffiti",
             "mural", "drawing", "illustration", "painting", "icon", "cartoon", "costume", "cosplay", "protest",
             "election", "parade", "meeting", "conference", "portrait of", "statue", "plaque", "postcard", "patent", "dpla", "president",
             "white house", "advertisement", "google chrome", "ubuntu", "windows xp", "scan", "engraving", "lithograph")
# a year before 1990 in the title: an archive scan, not a photo for a new site
_ARCHIVE_RX = re.compile(r"\b(?:1[0-8]\d\d|19[0-8]\d)s?\b")


def _terms(s: str) -> set:
    return {w for w in re.findall(r"[a-z]{3,}", (s or "").lower()) if w not in ("the", "and", "with", "for")}


SCENIC = ("landscape", "mountain", "mountains", "lake", "beach", "coast", "sea", "ocean", "skyline", "nature",
          "sunset", "sunrise", "view", "panorama", "travel", "harbour", "harbor", "bay", "island", "village",
          "old town", "temple", "street", "architecture", "hotel", "resort", "pool", "interior", "restaurant",
          "food", "cafe", "coffee", "product", "studio")


def _cand_text(c: Candidate) -> str:
    ex = c.extra or {}
    return f"{c.description} {ex.get('title', '')} {' '.join(ex.get('tags') or [])}".lower()


def scenic(c: Candidate) -> int:
    """How many tags/words say this is a photo of a place or thing a page would show."""
    text = _cand_text(c)
    return sum(1 for w in SCENIC if re.search(r"\b" + re.escape(w) + r"\b", text))


def title_relevance(c: Candidate, query: str) -> float:
    """Share of the query's words in the candidate's own title/description (tags left out: open archives tag
    cross-posted photos with whatever the account sells, so a beer flight can be tagged 'cold brew coffee')."""
    q = _terms(query)
    if not q:
        return 0.0
    return len(q & _terms(f"{c.description} {(c.extra or {}).get('title', '')}")) / len(q)


def relevance(c: Candidate, query: str) -> tuple:
    """(share of the query's words in the candidate's title/description/tags, has an off-topic word)."""
    text = _cand_text(c)
    q = _terms(query)
    hit = len(q & _terms(text)) / len(q) if q else 0.0
    title = f"{c.description} {(c.extra or {}).get('title', '')}"
    if _ARCHIVE_RX.search(title) and not _ARCHIVE_RX.search(query):
        return hit, True
    off = any(re.search(r"\b" + re.escape(w) + r"\b", text) and w not in query.lower() for w in OFF_TOPIC)
    return hit, off


def suitable(cands: List[Candidate], query: str) -> List[Candidate]:
    """Drop non-photos and, when a candidate has a title at all, candidates that share no word with the search."""
    out = []
    for c in cands:
        hit, off = relevance(c, query)
        has_text = bool((c.description or (c.extra or {}).get("title") or "").strip())
        if off or (has_text and hit == 0):
            continue
        out.append(c)
    return out


def pick(cands: List[Candidate], need: dict, palette: dict, vision: Optional[Callable] = None) -> Optional[Candidate]:
    q = need.get("query", "")
    cands = suitable(cands, q)
    # a partial match ("The Elm Hill area of Norwich" for "coffee shop interior exposed") is worse than the next,
    # broader query: a candidate that has text must name at least half of the search (60% for 3+ words)
    need_share = 0.6 if len(_terms(q)) >= 3 else 0.5
    cands = [c for c in cands if not (c.description or (c.extra or {}).get("title") or "").strip()
             or relevance(c, q)[0] >= need_share]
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
    # a neutral black overlay turns pale art grey: tint with the palette's darkest colour instead
    dark = min((hex_rgb(palette.get(k, "")) for k in ("text", "bg", "surface") if hex_rgb(palette.get(k, ""))),
               key=luminance, default=(0, 0, 0))
    return ImageResult(nid, need.get("purpose", ""), f"images/{nid}.svg", "", w, h, need.get("alt_hint") or "",
                       fallback=True, overlay=f"rgba({dark[0]},{dark[1]},{dark[2]},0.62)")


#: Words that describe how a photo is shot, not what it shows. Free libraries (Openverse, Commons) match every word
#: of a query, so these make a precise query find nothing.
_FILLER = {"top", "side", "view", "close", "closeup", "close-up", "shot", "overhead", "flat-lay", "flatlay", "angle",
           "macro", "photo", "photograph", "image", "picture", "warm", "cool", "soft", "bright", "dark", "moody",
           "light", "lighting", "morning", "evening", "sunlight", "natural", "cozy", "cosy", "creamy", "beautiful",
           "aesthetic", "minimal", "minimalist", "high", "quality", "background", "detail", "detailed", "the", "a",
           "an", "with", "and", "of", "in", "on", "for", "at"}


def broaden(query: str) -> List[str]:
    """Shorter versions of a search, most specific first: the query, then its first 4, 3 and 2 meaningful words.
    'flat white latte art ceramic cup top view creamy microfoam' -> [..., 'flat white latte art', 'flat white latte',
    'flat white']."""
    query = re.sub(r"\s+", " ", str(query or "")).strip()
    if not query:
        return []
    words = [w for w in re.split(r"[\s,;/]+", query) if w and w.lower() not in _FILLER]
    out = [query]
    for n in (4, 3, 2):
        if len(words) > n:
            out.append(" ".join(words[:n]))
    if len(words) <= 2 and words:
        out.append(" ".join(words))
    return list(dict.fromkeys(q for q in out if q))


def search_queries(need: dict) -> List[str]:
    """Every query tried for one need, in order: the Planner's, its alt_queries, shorter forms of both, then the
    content item's title. Duplicates dropped."""
    main = str(need.get("query") or "").strip()
    alts = [q.strip() for q in (need.get("alt_queries") or []) if isinstance(q, str) and q.strip()]
    qs = [main] + alts + broaden(main) + [b for a in alts for b in broaden(a)]
    title = str(need.get("item_title") or "").strip()
    if title:
        qs.append(title)
    return list(dict.fromkeys(q for q in qs if q)) or [""]


def is_fallback_art(path) -> bool:
    """True for the palette art _fallback_svg writes when no photo was found (so it can be retried later)."""
    try:
        p = Path(path)
        if p.suffix.lower() != ".svg" or p.stat().st_size > 2000:
            return False
        t = p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return (t.startswith('<svg xmlns="http://www.w3.org/2000/svg"') and '<linearGradient id="g"' in t
            and t.count("<circle") == 2 and "<text" not in t and "<path" not in t)


_PROMO_TAGS = {"instagramapp", "iphoneography", "hipstamatic", "instagram", "vsco", "vscocam", "squareformat"}
_PROMO_RX = re.compile(r"https?://|www\.|@\w|\b[a-z0-9-]+\.(?:com|me|net|co|io|shop)\b|"
                       r"[\U0001F300-\U0001FAFF\u2600-\u27BF]", re.I)


def promotional(c: Candidate) -> bool:
    """A social-media or blog promo post (links, @handles, emoji, Instagram tags): often watermarked or staged
    with branded packaging. Used only when nothing else matches."""
    if _PROMO_RX.search(f"{c.description} {(c.extra or {}).get('title', '')}"):
        return True
    return bool({str(t).lower() for t in (c.extra or {}).get("tags") or []} & _PROMO_TAGS)


def ahash(img) -> int:
    """8x8 average hash: near-identical photos (the same bouquet shot twice, a crop of the same picture) differ in
    only a few bits."""
    g = img.convert("L").resize((8, 8))
    px = list(g.getdata())
    avg = sum(px) / len(px)
    return sum(1 << i for i, v in enumerate(px) if v > avg)


def near_duplicate(h: int, seen, max_bits: int = 6) -> bool:
    """A flat image (one colour, almost no detail) has an almost empty hash and says nothing about duplicates."""
    if not 4 <= bin(h).count("1") <= 60:
        return False
    return any(bin(h ^ o).count("1") <= max_bits for o in seen)


def is_collage(img) -> bool:
    """A grid of several photos (straight seams running the full width or height, away from the edges). Shown as
    one item's photo it reads as broken."""
    g = img.convert("L")
    g.thumbnail((160, 160))
    w, h = g.size
    if w < 40 or h < 40:
        return False
    px = g.load()

    def seams(n_lines, n_along, at):
        diffs = []
        for i in range(n_lines - 1):
            strong = sum(1 for j in range(n_along) if abs(at(i, j) - at(i + 1, j)) > 28)
            diffs.append(strong / n_along)
        lo, hi = int(n_lines * 0.15), int(n_lines * 0.85)
        return [i for i in range(lo, min(hi, len(diffs))) if diffs[i] > 0.7]

    cols = seams(w, h, lambda x, y: px[x, y])
    rows = seams(h, w, lambda y, x: px[x, y])
    # one straight edge (a horizon, a table top, a shelf) is normal in a photo. A collage has a seam in both
    # directions, or a gutter: two parallel seams a few pixels apart (the white line between two pictures).
    def gutter(ix):
        return any(0 < b - a <= 6 for a, b in zip(ix, ix[1:]))
    return bool((cols and rows) or gutter(cols) or gutter(rows))


_NOLOCK = threading.Lock()


def _attempts(need, queries, providers, palette, vision, used, log, lock=None):
    """(query, provider, candidate) to try in order: each query everywhere, most specific first. A promotional
    pick waits until every query had its chance (the first one is kept as a last resort); photos already used are
    skipped."""
    backup = []
    for query in queries:
        for prov in providers:
            try:
                cands = prov.search(query, need.get("orientation", "landscape"), 10)
            except Exception as e:
                log(f"images: {prov.terms.name} search failed for {need['id']}: {prov.scrub(e)[:120]}")
                continue
            # up to 3 picks from one search: another photo need (running at the same time) may take the first
            # pick while it downloads, or it may be a duplicate / collage, and the next best is usually fine
            tries = 0
            while tries < 3:
                cands = [c for c in cands if (prov.pid, c.id) not in used]
                c = pick(cands, {**need, "query": query}, palette, vision)
                if not c:
                    break
                if promotional(c):
                    backup.append((query, prov, c))
                    break
                with (lock or _NOLOCK):           # reserve it now, so a parallel need never downloads it too
                    if (prov.pid, c.id) in used:
                        continue                  # taken while we were choosing: choose again (not a try)
                    used.add((prov.pid, c.id))
                tries += 1
                yield query, prov, c
    yield from backup[:1]


PARALLEL = 4                                # photos fetched at the same time (free vision APIs allow ~20/min)


def process(ws, needs: List[dict], palette: dict, providers: Optional[List[ImageProvider]] = None,
            vision: Optional[Callable] = None, log: Callable[[str], None] = lambda s: None,
            limit: int = 8, progress: Optional[Callable[[int, int, dict], None]] = None) -> dict:
    """Fetch, choose, size and record every image need. Returns {"images": {id: ImageResult}, "report": str,
    "fallbacks": [ids]}. Writes images/, ATTRIBUTION.md. Never raises for a provider failure.
    A need may carry "alt_queries": broader searches tried, in order, when the main query finds nothing."""
    from PIL import Image
    ws = Path(ws)
    providers = enabled_providers() if providers is None else providers
    text_rgb = hex_rgb(palette.get("text", "#f3e6d8")) or (243, 230, 216)
    over_rgb = hex_rgb(palette.get("bg", "#1a1210")) or (26, 18, 16)
    out: Dict[str, ImageResult] = {}
    credits = []
    used: set = set()                       # (provider, id): one photo is never shown for two different needs
    hashes: list = []                       # and never the same picture under two ids (near-duplicate pixels)
    todo = needs[:limit]
    lock = threading.Lock()                 # guards used / hashes / credits / the progress count
    started = [0]

    def one(need):
        with lock:
            started[0] += 1
            i = started[0]
        if progress:
            try:
                progress(i, len(todo), need)
            except Exception:
                pass
        nid = re.sub(r"[^a-z0-9-]+", "-", str(need.get("id", "img")).lower()).strip("-") or "img"
        need = {**need, "id": nid}
        res = None
        queries = search_queries(need)
        for query, prov, c in _attempts(need, queries, providers, palette, vision, used, log, lock):
            try:
                raw = prov.download(c, 960) if prov.terms.hotlink else prov.download(c, 1600)
                img = Image.open(io.BytesIO(raw)).convert("RGB")
            except Exception as e:
                log(f"images: download failed for {nid} ({prov.terms.name}): {prov.scrub(e)[:120]}")
                continue
            h = ahash(img)
            collage = need.get("purpose") != "hero" and is_collage(img)
            with lock:                      # (_attempts reserved the photo in `used` when it was chosen)
                dup = not collage and near_duplicate(h, hashes)
                if not (dup or collage):
                    hashes.append(h)
            if dup:
                log(f"images: {nid}: skipped a near-duplicate of a photo already on the page")
                continue
            if collage:
                log(f"images: {nid}: skipped a collage (several photos in one)")
                continue
            ratio = img.height / max(1, img.width)
            lic = prov.license_info(c)
            st = getattr(vision, "state", None) if vision else None         # Vision model alt text when it chose
            vis_alt = (getattr(st, "alt", "") if st is not None else getattr(vision, "last_alt", "")) if vision else ""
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
            with lock:
                credits.append((nid, lic))
            break
        if res is None:
            res = _fallback_svg(ws, need, palette)
        return nid, res

    # several photos at once: each one is mostly waiting on a search, a download or the vision model
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=max(1, min(PARALLEL, len(todo)))) as pool:
        for nid, res in pool.map(one, todo):          # map keeps the needs' order in the result
            out[nid] = res
    order = {k: i for i, k in enumerate(out)}
    credits.sort(key=lambda x: order.get(x[0], 0))     # threads finish in any order: keep the page order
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


def markup_block(result: dict, needs: Optional[List[dict]] = None) -> str:
    """The exact instruction the Coder gets for images: local paths and attributes, nothing to invent. With the
    image needs, each line also says which content item or section the photo belongs to."""
    imgs = (result or {}).get("images") or {}
    if not imgs:
        return ""
    owner = {}
    for n in needs or []:
        what = n.get("item_title") or n.get("for") or ""
        if n.get("id") and what:
            owner[n["id"]] = (f'item "{what}"' if n.get("item_id") is not None or n.get("item_title")
                              else f"#{what}")
    lines = ["IMAGES (use exactly these; never invent other image paths or URLs; each photo goes ONLY where it "
             "says - an item's photo shows that item):"]
    for r in imgs.values():
        lazy = "" if r.purpose == "hero" else ' loading="lazy"'
        ss = f' srcset="{r.srcset}" sizes="(min-width: 1024px) 50vw, 100vw"' if r.srcset else ""
        where = f" for {owner[r.id]}" if r.id in owner else ""
        if r.fallback:                     # palette art: a dark overlay on it only turns it grey
            lines.append(f'- {r.id}{where} ({r.purpose}): <img src="{r.src}" width="{r.width}" height="{r.height}" '
                         f'alt="{r.alt}"{lazy} decoding="async">  (generated art - no photo found yet; Tandem retries '
                         f'after the build)' + (f"  text overlay token: --overlay-{r.id}: {r.overlay}" if r.overlay
                                                 else ""))
            continue
        lines.append(f'- {r.id}{where} ({r.purpose}): <img src="{r.src}"{ss} width="{r.width}" height="{r.height}" '
                     f'alt="{r.alt}"{lazy} decoding="async">'
                     + (f"  text overlay token: --overlay-{r.id}: {r.overlay}" if r.overlay else ""))
    lines.append("Images use object-fit: cover inside a fixed aspect-ratio box; cards share one aspect ratio.")
    if result.get("credits"):
        lines.append("FOOTER CREDIT LINE (required by the image licence): " + " · ".join(result["credits"]))
    return "\n".join(lines)
