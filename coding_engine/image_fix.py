"""Real images for Claude Code builds.

Local models (and free Planner models) invent image URLs: a plausible Unsplash photo id that returns 404, a
placeholder service, or a path to a file that was never written. The page then shows grey boxes. Three steps
stop that:

  derive_needs     before the build: when the Planner gave no image needs, one need per content item (and a hero)
                   from the item's own title / location, so images.process fetches licensed photos for them
  attach           the content JSON sent to Claude Code carries the downloaded file for each item, never a URL the
                   content writer made up
  repair           after the build: every image reference in the HTML / CSS / JS is checked; missing local files,
                   placeholder services and remote URLs that do not load are replaced (exact string replace) by a
                   licensed photo searched from the image's alt text or the item title next to it. What cannot be
                   repaired is returned as a finding for the fix round.
"""
from __future__ import annotations

import concurrent.futures as cf
import re
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable, Dict, List, Optional

IMG_EXT = r"(?:jpe?g|png|webp|gif|avif|svg)"
IMAGE_HOSTS = ("images.unsplash.com", "plus.unsplash.com", "source.unsplash.com", "images.pexels.com",
               "cdn.pixabay.com", "pixabay.com/get", "upload.wikimedia.org", "staticflickr.com")
PLACEHOLDER_HOSTS = ("placehold.co", "placehold.it", "via.placeholder.com", "placeholder.com", "picsum.photos",
                     "dummyimage.com", "placekitten.com", "loremflickr.com", "fakeimg.pl", "placeimg.com",
                     "source.unsplash.com")
SCAN_EXT = (".html", ".htm", ".css", ".js", ".jsx", ".ts", ".tsx", ".json")
SKIP_DIRS = {"node_modules", ".git", ".tandem", "dist", "build", ".next", "images", "vendor"}
STOP = set("""a an the and or of for to in on with by at from into using use build create make called named
website site web page landing app application premium modern beautiful responsive simple clean html css js
javascript react vue frontend front end ui ux design style styled stylish elegant minimal full stack static
one single multi section sections that this which is are be it its our your my their new best""".split())
CONTEXT_KEYS = ("alt", "title", "name", "location", "city", "country", "caption", "label", "heading")


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(s).lower()).strip("-")[:40] or "img"


def _words(*parts: str) -> List[str]:
    out: List[str] = []
    for p in parts:
        for w in re.findall(r"[A-Za-z][A-Za-z'’-]+", str(p or "")):
            if w.lower() not in STOP and w.lower() not in (x.lower() for x in out):
                out.append(w)
    return out


def goal_topic(goal: str) -> str:
    """'Build a premium travel booking website called **Wanderly** using HTML' -> 'travel booking'."""
    g = re.split(r"\b(?:called|named)\b", re.sub(r"[*_`#]", "", goal or ""), maxsplit=1, flags=re.I)
    first = re.split(r"[.\n:;]", g[0])[0]
    return " ".join(_words(first)[:4])


def _item_text(it: dict, *keys: str) -> str:
    return " ".join(str(it.get(k) or "") for k in keys if isinstance(it.get(k), (str, int, float)))


def derive_needs(goal: str, content: Optional[dict], limit: int = 16) -> List[dict]:
    """Image needs when the Planner gave none: a hero from the goal's topic, one card per content item."""
    content = content if isinstance(content, dict) else {}
    topic = goal_topic(goal)
    items = [it for it in (content.get("items") or []) if isinstance(it, dict)] if isinstance(
        content.get("items"), list) else []
    needs: List[dict] = []
    first_place = _item_text(items[0], "location") if items else ""
    hero_q = " ".join(_words(topic, "scenic" if not first_place else first_place)[:5]) or topic or "landscape"
    needs.append({"id": "hero", "purpose": "hero", "query": hero_q, "alt_queries": [topic] if topic else [],
                  "orientation": "landscape", "min_width": 1600, "text_overlay": True,
                  "alt_hint": f"{topic or content.get('site_name') or 'Hero'} photograph".strip()})
    seen = {"hero"}
    for it in items:
        title = _item_text(it, "title", "name")
        place = _item_text(it, "location", "city", "country")
        kind = str(it.get("type") or it.get("category") or "")
        main = _words(title, place)
        if not main:
            continue
        nid = _slug(it.get("id") or title)
        if nid in seen:
            continue
        seen.add(nid)
        kind_w = [kind] if kind and kind.lower() not in (w.lower() for w in main) and kind.lower() not in (
            "destination", "item", "product") else []
        q = " ".join(main[:5] + kind_w)
        alts = [" ".join(_words(place)[:3] + kind_w), " ".join(_words(place)[:2]), " ".join(_words(title)[:3]),
                " ".join(kind_w + _words(topic)[:2])]
        needs.append({"id": nid, "purpose": "card", "query": q[:100],
                      "alt_queries": [a for a in alts if a.strip()], "orientation": "landscape",
                      "min_width": 960, "alt_hint": (title + (f", {place}" if place and place not in title else ""))[:140],
                      "item_id": it.get("id"), "item_title": title})
        if len(needs) >= limit:
            break
    return needs


def fill_item_needs(goal: str, content: Optional[dict], needs: Optional[List[dict]], limit: int = 16) -> List[dict]:
    """The Planner's needs, plus one derived need for every content item (and a hero) the Planner gave no photo
    for, so every card gets a photo of ITS OWN subject. The Planner's needs always come first and win."""
    out = [dict(n) for n in (needs or []) if isinstance(n, dict)]
    covered = {str(n.get("item_id")) for n in out if n.get("item_id") is not None}
    covered |= {str(n.get("for")) for n in out if n.get("for")}
    ids = {str(n.get("id")) for n in out}
    has_hero = any(n.get("purpose") == "hero" for n in out)
    for d in derive_needs(goal, content, limit=limit):
        if len(out) >= limit:
            break
        if d["purpose"] == "hero":
            if not has_hero and "hero" not in ids:
                out.insert(0, d)
            continue
        if str(d.get("item_id")) in covered or d["id"] in ids:
            continue
        out.append(d)
        ids.add(d["id"])
    return out[:limit]


def _is_remote_image(v: str) -> bool:
    v = v.strip().lower()
    return v.startswith(("http://", "https://", "//")) and (
        any(h in v for h in IMAGE_HOSTS + PLACEHOLDER_HOSTS) or bool(re.search(r"\." + IMG_EXT + r"(?:[?#]|$)", v)))


def attach(content: Optional[dict], needs: List[dict], result: Optional[dict]) -> Optional[dict]:
    """Copy of content with each item's image set to its downloaded file, and every invented image URL removed."""
    if not isinstance(content, dict):
        return content
    imgs = (result or {}).get("images") or {}
    by_item = {}
    for n in needs or []:
        r = imgs.get(n.get("id"))
        if r is not None and n.get("item_id") is not None:
            by_item[str(n["item_id"])] = r

    def clean(o, item_key=None):
        if isinstance(o, dict):
            r = by_item.get(str(o.get("id"))) if "id" in o else None
            d = {}
            for k, v in o.items():
                if isinstance(v, str) and _is_remote_image(v) and v not in {x.src for x in imgs.values()}:
                    continue                                 # an invented URL: drop it
                d[k] = clean(v)
            if r is not None:
                d["image"] = r.src
                d["image_alt"] = r.alt
            return d
        if isinstance(o, list):
            return [clean(x) for x in o]
        return o
    return clean(content)


# ── after the build ───────────────────────────────────────────────────────────────────────────────
_REF_PATTERNS = [
    re.compile(r"""<(?:img|source)\b[^>]*?\b(?:src|data-src)\s*=\s*["']([^"'>]+)["']""", re.I),
    re.compile(r"""url\(\s*["']?([^"')]+?)["']?\s*\)""", re.I),
    re.compile(r"""["'`]((?:https?:)?//[^"'`\s]+|[\w./-]+\.""" + IMG_EXT + r""")["'`]""", re.I),
]


def _files(ws: Path, max_files: int = 200) -> List[Path]:
    out = []
    for p in ws.rglob("*"):
        if len(out) >= max_files:
            break
        if p.is_file() and p.suffix.lower() in SCAN_EXT and not (set(p.relative_to(ws).parts[:-1]) & SKIP_DIRS):
            out.append(p)
    return out


def _own_object(text: str, pos: int, reach: int = 6000) -> str:
    """The fields of the data object the reference at pos belongs to ({title: 'Dune', ..., poster: '<here>'}),
    nested objects and lists blanked; '' when the reference is not an object's value."""
    if not re.search(r"""[\w"']\s*:\s*["'`]$""", text[max(0, pos - 40):pos]):
        return ""
    depth, start = 0, -1
    for i in range(pos - 1, max(-1, pos - reach), -1):
        if text[i] in "}]":
            depth += 1
        elif text[i] in "{[":
            if depth == 0:
                start = i + 1 if text[i] == "{" else -1
                break
            depth -= 1
    if start < 0:
        return ""
    out, depth = [], 0
    for ch in text[start:pos + reach]:
        if ch in "{[":
            depth += 1
        elif ch in "}]":
            depth -= 1
            if depth < 0:
                return "".join(out)
        elif depth == 0:
            out.append(ch)
    return ""


_POSTER_KEY = re.compile(r"""\b(?:poster|backdrop)\w*["']?\s*:\s*["'`]$""", re.I)
_FILM_KEY = re.compile(r"""\b(?:director|runtime|release_?date|tmdb_?id|imdb_?id)["']?\s*:""", re.I)


def _is_film_poster(text: str, pos: int) -> bool:
    return bool(_POSTER_KEY.search(text[max(0, pos - 40):pos]) and _FILM_KEY.search(_own_object(text, pos)))


def _context_query(text: str, pos: int) -> str:
    """What the image shows, from the markup / data right before (or around) the reference."""
    own = _own_object(text, pos)                     # an item's own title, never the next item's
    for k in CONTEXT_KEYS:
        m = re.search(r"""\b%s["']?\s*:\s*(["'`])((?:(?!\1)[^<>\n]){2,120})\1""" % k, own, re.I)
        if m and not _is_remote_image(m.group(2)) and "${" not in m.group(2):
            return m.group(2)
    window = text[max(0, pos - 600):pos + 300]
    rel = min(600, pos)
    best, best_d = "", 10 ** 9
    for k in CONTEXT_KEYS:
        for m in re.finditer(r"""\b%s\s*[:=]\s*(["'`])((?:(?!\1)[^<>\n]){2,120})\1""" % k, window, re.I):
            v = m.group(2)
            d = abs(m.start() - rel)
            if d < best_d and not _is_remote_image(v) and not v.startswith(("data:", "images/")) and "${" not in v:
                best, best_d = v, d
    return best


def find_refs(ws) -> List[dict]:
    """Every image reference: {file, url, query} (data: URIs and template expressions are skipped)."""
    ws = Path(ws)
    refs, seen = [], set()
    for f in _files(ws):
        try:
            text = f.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for pat in _REF_PATTERNS:
            for m in pat.finditer(text):
                url = m.group(1).strip()
                if (not url or url.startswith(("data:", "#", "mailto:")) or "${" in url or "{{" in url
                        or url.endswith((".css", ".js", ".html"))):
                    continue
                remote = url.startswith(("http://", "https://", "//"))
                if remote and not _is_remote_image(url):
                    continue                                 # fonts, CDNs, links: not images
                if not remote and not re.search(r"\." + IMG_EXT + r"(?:[?#].*)?$", url, re.I):
                    continue
                key = (str(f), url)
                if key in seen:
                    continue
                seen.add(key)
                refs.append({"file": f, "url": url, "remote": remote, "query": _context_query(text, m.start(1)),
                             "film": _is_film_poster(text, m.start(1))})
    return refs


def _http_status(url: str, timeout: float = 8.0) -> Optional[int]:
    """HTTP status of an image URL; None when the network itself failed (offline: not the page's fault)."""
    u = "https:" + url if url.startswith("//") else url
    req = urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0 TandemAI-image-check", "Range": "bytes=0-0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
    except Exception:
        return None


#: a poster_path / backdrop_path of The Movie Database, e.g. /9gk7adHYeDvHkCSEqAvQNLV5Uge.jpg
_TMDB_PATH = re.compile(r"^/[A-Za-z0-9]{20,32}\.(?:jpg|png|svg)$")


def _uses_tmdb(ws: Path) -> bool:
    from .completeness import _read, _source_files
    return any("image.tmdb.org" in _read(f) for f in _source_files(ws))


def broken_refs(ws, refs: Optional[List[dict]] = None, allowed: tuple = (),
                status: Optional[Callable[[str], Optional[int]]] = None,
                fallback_art: bool = False) -> List[dict]:
    """The references that will not show a picture, each with a 'why'. fallback_art: also list references to
    Tandem's own palette art (images/<id>.svg written when no photo was found), marked 'fallback': True."""
    import images
    status = status or _http_status
    ws = Path(ws)
    refs = find_refs(ws) if refs is None else refs
    out, remote = [], {}
    from .app_check import image_prefix
    from .completeness import front_root, project_root
    root, front = project_root(ws), front_root(ws)
    at_root = image_prefix(ws) == "/"
    tmdb = any(_TMDB_PATH.match(r["url"]) for r in refs) and _uses_tmdb(ws)
    for r in refs:
        u = r["url"]
        if tmdb and _TMDB_PATH.match(u):                     # poster_path: the code puts TMDB's address in front
            remote.setdefault("https://image.tmdb.org/t/p/w92" + u, []).append(dict(r, cdn=True))
            continue
        if not r["remote"]:
            clean = u.split("?")[0].split("#")[0]
            p = (r["file"].parent / clean.lstrip("/"))
            if not p.is_file():
                p = ws / clean.lstrip("./").lstrip("/")
            if not p.is_file():                              # Vite serves public/images/x.jpg as /images/x.jpg
                p = ws / "public" / clean.lstrip("./").lstrip("/")
            if not p.is_file() and root != ws:               # the app is in a subfolder of the workspace
                p = root / "public" / clean.lstrip("./").lstrip("/")
            if not p.is_file() and front != root:
                p = front / "public" / clean.lstrip("./").lstrip("/")
            if not p.is_file() and at_root and clean.startswith("/"):       # publicDir is the images folder itself
                p = root / "images" / clean.lstrip("/")
            if fallback_art and p.is_file() and images.is_fallback_art(p):
                out.append(dict(r, why="generated stand-in art, not a photo", fallback=True))
                continue
        if u in allowed:
            continue
        if not r["remote"]:
            if not p.is_file():
                out.append(dict(r, why="the file does not exist"))
        elif any(h in u.lower() for h in PLACEHOLDER_HOSTS):
            out.append(dict(r, why="a placeholder service, not a real photo"))
        else:
            remote.setdefault(u, []).append(r)
    if remote:
        with cf.ThreadPoolExecutor(8) as ex:
            codes = dict(zip(remote, ex.map(status, list(remote)[:40])))
        for u, rs in remote.items():
            code = codes.get(u)
            if code is not None and code >= 400:
                out += [dict(r, why=f"the URL returns HTTP {code}") for r in rs]
    return out


def repair(ws, goal: str, palette: dict, providers=None, log: Callable[[str], None] = lambda s: None,
           allowed: tuple = (), status: Optional[Callable[[str], Optional[int]]] = None,
           limit: int = 16, vision: Optional[Callable] = None) -> dict:
    """Replace every broken image reference by a licensed photo. {'replaced': [...], 'findings': [...],
    'changed': [paths]}. Never raises."""
    import images
    ws = Path(ws)
    try:
        bad = broken_refs(ws, allowed=allowed, status=status, fallback_art=True)
    except Exception as e:
        return {"replaced": [], "findings": [], "changed": [], "error": f"{type(e).__name__}: {e}"}
    # a stock photo is no film poster: a wrong TMDB path is reported, never replaced
    cdn = [f"{r['file'].relative_to(ws).as_posix()}: TMDB has no image {r['url']}; use the film's real path, or null "
           "so the page shows its own fallback" for r in bad if r.get("cdn")]
    cdn += [f"{r['file'].relative_to(ws).as_posix()}: {r['url']} is no poster of {r['query'] or 'this film'} ({r['why']}); "
            "use the film's real TMDB poster path, or null so the page shows its own fallback"
            for r in bad if r.get("film") and not r.get("cdn")]
    bad = [r for r in bad if not r.get("cdn") and not r.get("film")]
    if not bad:
        return {"replaced": [], "findings": cdn, "changed": []}
    topic = goal_topic(goal)
    needs, by_url = [], {}
    for r in bad:
        if r["url"] in by_url:
            continue
        what = r["query"] or ""
        base = nid = "fix-" + _slug(what or Path(r["url"].split("?")[0]).stem or "img")
        n = 2
        while nid in {x["id"] for x in needs}:
            nid, n = f"{base}-{n}", n + 1
        words = _words(what)
        needs.append({"id": nid, "purpose": "card", "query": " ".join(words[:5]) or topic or "photo",
                      "alt_queries": [" ".join(words[:2]), " ".join(words[-2:]), topic],
                      "orientation": "landscape", "min_width": 960, "alt_hint": what[:140]})
        by_url[r["url"]] = nid
    if len(needs) > limit:
        log(f"images: {len(needs)} broken image links; repairing the first {limit}")
        needs = needs[:limit]
    attribution = ws / "ATTRIBUTION.md"
    prior = attribution.read_text(encoding="utf-8") if attribution.is_file() else ""
    try:
        provs = images.enabled_providers() if providers is None else providers
        res = images.process(ws, needs, palette or {}, provs, vision=vision, log=log, limit=limit)
        if prior and res.get("credits"):            # process() rewrote the file: keep the earlier credits too
            rows = [ln for ln in attribution.read_text(encoding="utf-8").splitlines() if ln.startswith("| fix-")]
            nl = chr(10)
            attribution.write_text(prior.rstrip(nl) + nl + nl.join(rows) + nl, encoding="utf-8")
        elif prior and not res.get("credits"):
            attribution.write_text(prior, encoding="utf-8")
    except Exception as e:
        return {"replaced": [], "changed": [], "findings": [f"{r['file'].name}: image {r['url'][:100]} - {r['why']}"
                                                          for r in bad], "error": f"{type(e).__name__}: {e}"}
    got = res.get("images") or {}
    replaced, findings, changed = [], list(cdn), set()
    from .app_check import image_prefix
    from .completeness import front_root, is_next, project_root
    top = project_root(ws)
    # Next.js, and every app with a server or its own frontend/ folder: pictures are addresses, not relative paths
    # ("../../images/x.jpg" in a component or in the database showed nothing on a page like /products/new)
    served = is_next(top) or front_root(ws) != top or any((top / d).is_dir() for d in ("server", "backend"))
    prefix = image_prefix(ws)
    edits: Dict[Path, List[tuple]] = {}
    for r in bad:
        img = got.get(by_url.get(r["url"], ""))
        if img is None or img.fallback:
            if r.get("fallback"):                     # still no photo: the stand-in art stays; not the coder's fault
                log(f"images: still no photo for {r['url']} ({r['query'][:60] or 'no description'})")
                continue
            findings.append(f"{r['file'].relative_to(ws).as_posix()}: image {r['url'][:100]} - {r['why']}; "
                            "no licensed photo was found to replace it")
            continue
        src = img.src
        if served and not img.src.startswith(("http", "//")):
            src = prefix + img.src.split("images/", 1)[-1]
        elif not img.src.startswith(("http", "//")) and r["file"].parent != ws:     # relative to the referencing file
            src = Path(*([".."] * len(r["file"].parent.relative_to(ws).parts)), img.src).as_posix()
        edits.setdefault(r["file"], []).append((r["url"], src))
        replaced.append({"file": r["file"].relative_to(ws).as_posix(), "old": r["url"], "new": src,
                         "why": r["why"], "query": r["query"]})
    for f, pairs in edits.items():
        try:
            text = f.read_text(encoding="utf-8")
            new = text
            for old, src in pairs:
                new = new.replace(old, src)
            if new != text:
                f.write_text(new, encoding="utf-8")
                changed.add(str(f))
        except OSError as e:
            findings.append(f"{f.name}: could not replace broken images ({e})")
    return {"replaced": replaced, "findings": findings, "changed": sorted(changed),
            "credits": res.get("credits") or [], "report": res.get("report", "")}
