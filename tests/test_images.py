"""Image pipeline with mock providers: selection, resize, srcset, attribution, overlay contrast, Unsplash hotlink +
download ping, fallback on failure, and keys never in settings.json or logs. Run: python tests/test_images.py"""
import io
import json
import os
import sys
import tempfile
from pathlib import Path

tmp = tempfile.mkdtemp()
os.environ["APPDATA"] = tmp
os.environ["USERPROFILE"] = tmp
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PIL import Image  # noqa: E402

import images  # noqa: E402
import secrets_store  # noqa: E402
import settings  # noqa: E402

PAL = {"bg": "#1a1210", "surface": "#2a1d15", "text": "#f3e6d8", "accent": "#d98c3f"}
KEY = "pexels-SECRET-123456"


def jpeg(w, h, color):
    b = io.BytesIO()
    Image.new("RGB", (w, h), color).save(b, "JPEG")
    return b.getvalue()


calls = []


def fetch(url, headers):
    calls.append((url, headers))
    if "api.pexels.com" in url:
        return json.dumps({"photos": [
            {"id": 1, "width": 800, "height": 1200, "src": {"medium": "m1", "original": "https://x/p1.jpg"},
             "photographer": "Ana", "photographer_url": "https://pexels.com/@ana", "url": "https://pexels.com/p/1",
             "alt": "portrait cup", "avg_color": "#ffffff"},
            {"id": 2, "width": 4000, "height": 2600, "src": {"medium": "m2", "original": "https://x/p2.jpg"},
             "photographer": "Ben", "photographer_url": "https://pexels.com/@ben", "url": "https://pexels.com/p/2",
             "alt": "espresso pour close-up", "avg_color": "#2a1a12"}]}).encode()
    if "p2.jpg" in url:
        return jpeg(2000, 1300, (235, 225, 210))                    # a BRIGHT photo: needs a strong overlay
    if "api.unsplash.com" in url:
        return json.dumps({"results": [{"id": "u1", "width": 3000, "height": 2000, "color": "#20160f",
                                        "urls": {"small": "s", "raw": "https://images.unsplash.com/u1?ixid=abc"},
                                        "alt_description": "beans", "user": {"name": "Cy", "links": {"html": "https://unsplash.com/@cy"}},
                                        "links": {"html": "https://unsplash.com/photos/u1",
                                                  "download_location": "https://api.unsplash.com/photos/u1/download"}}]}).encode()
    if "images.unsplash.com" in url:
        return jpeg(960, 640, (40, 30, 20))
    if "/download" in url:
        return b"{}"
    raise OSError("network down " + KEY)                             # errors may contain a key: must be redacted


ws = Path(tempfile.mkdtemp())
logs = []
pex = images.Pexels(KEY, fetch)
needs = [{"id": "hero", "purpose": "hero", "query": "espresso pour close-up dark moody", "orientation": "landscape",
          "min_width": 1600, "text_overlay": True, "alt_hint": "Espresso pouring into a cup"}]
r = images.process(ws, needs, PAL, [pex], log=logs.append)
h = r["images"]["hero"]
assert not h.fallback and h.provider == "pexels" and "p2" not in h.src and h.src == "images/hero-1600.jpg", h
assert [p.name for p in sorted((ws / "images").glob("hero-*.jpg"))] == ["hero-1600.jpg", "hero-480.jpg", "hero-960.jpg"]
assert h.srcset.count("w,") == 2 and "480w" in h.srcset and h.width == 1600 and h.height == 1040
assert any(q[0].startswith("https://x/p2.jpg") for q in calls), "the landscape, large, dark-average candidate won"
alpha = float(h.overlay.rsplit(",", 1)[1].rstrip(")"))
mixed = tuple(round(o * alpha + c * (1 - alpha)) for c, o in zip((235, 225, 210), (26, 18, 16)))
assert images.contrast(mixed, images.hex_rgb(PAL["text"])) >= 4.5 and alpha >= 0.5, (alpha, h.overlay)
att = (ws / "ATTRIBUTION.md").read_text(encoding="utf-8")
assert "Ben" in att and "Pexels" in att and "https://pexels.com/p/2" in att
assert "Pexels" in r["credits"][0] and r["report"].startswith("images: 1 licensed")
block = images.markup_block(r)
assert 'src="images/hero-1600.jpg"' in block and "loading=\"lazy\"" not in block and 'decoding="async"' in block
assert "--overlay-hero" in block and "FOOTER CREDIT" in block

# Unsplash: hotlinked (nothing stored), ixid kept, download tracked
ws2 = Path(tempfile.mkdtemp())
calls.clear()
r2 = images.process(ws2, [{"id": "card-1", "purpose": "card", "query": "roasted beans", "orientation": "landscape"}],
                    PAL, [images.Unsplash("UNS-KEY-999", fetch)])
c = r2["images"]["card-1"]
assert c.src.startswith("https://images.unsplash.com/u1?ixid=abc&w=") and not (ws2 / "images").exists()
assert any("/photos/u1/download" in u for u, _ in calls), "the Unsplash download event is triggered"
assert "loading=\"lazy\"" in images.markup_block(r2) and "utm_source" in r2["credits"][0]

# every provider fails -> palette SVG fallback, flagged, no broken <img>; the key never reaches the log
ws3 = Path(tempfile.mkdtemp())
logs.clear()
r3 = images.process(ws3, [{"id": "about", "purpose": "about", "query": "barista", "orientation": "portrait"}], PAL,
                    [images.Pexels(KEY, lambda u, hd: (_ for _ in ()).throw(OSError("boom " + KEY)))], log=logs.append)
a = r3["images"]["about"]
assert a.fallback and (ws3 / "images" / "about.svg").is_file() and "no licensed images fetched" in r3["report"]
assert logs and all(KEY not in m for m in logs), logs
assert not (ws3 / "ATTRIBUTION.md").exists()

# no key: no provider is used; keys live in the credential store only
assert images.enabled_providers({}) == [] or all(secrets_store.get_key(images.key_id(p.pid)) for p in images.enabled_providers({}))
st = settings.get()
st.data.setdefault("images", {})["pexels"] = {"enabled": True}
st.save()
assert KEY not in Path(settings.SETTINGS_FILE).read_text(encoding="utf-8")
assert images.POLICIES["pixabay"].hotlink is False and images.POLICIES["unsplash"].hotlink is True
print("image pipeline tests passed")
