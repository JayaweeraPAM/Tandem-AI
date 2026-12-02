"""Screenshot change detection: an unchanged page is never sent to a vision model twice, screenshots are
compressed before they leave the machine, and only a real visual change counts as a regression.
Run: python tests/test_visual_cache.py"""
import io
import os
import sys
import tempfile
from pathlib import Path

tmp = tempfile.mkdtemp()
os.environ["APPDATA"] = tmp
os.environ["USERPROFILE"] = tmp
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PIL import Image  # noqa: E402

import visual_cache  # noqa: E402


def png(colour, size=(1440, 2000), box=None):
    im = Image.new("RGB", size, colour)
    if box:
        im.paste((255, 255, 255), box)
    b = io.BytesIO()
    im.save(b, "PNG")
    return b.getvalue()


#  `nudged` is a 120px patch on a 1440x2000 page: a shifted shadow or a re-rasterised glyph, not a change.
a, a2, nudged, different = png((20, 18, 24)), png((20, 18, 24)), \
    png((20, 18, 24), box=(0, 0, 120, 120)), png((240, 240, 240))

# -- hashing ------------------------------------------------------------------------------------
assert visual_cache.digest(a) == visual_cache.digest(a2), "same pixels must hash the same"
assert visual_cache.digest(a) != visual_cache.digest(different)

# -- compression: smaller, and tagged as JPEG --------------------------------------------------
payload, mime = visual_cache.shrink(a, max_width=1024, quality=70)
assert mime == "image/jpeg" and len(payload) < len(a), (len(payload), len(a))
assert Image.open(io.BytesIO(payload)).width == 1024

# a screenshot already narrower than the limit is not upscaled
small = png((30, 30, 30), size=(375, 600))
assert Image.open(io.BytesIO(visual_cache.shrink(small)[0])).width == 375

# -- difference and the noise floor -------------------------------------------------------------
assert visual_cache.difference(a, a2) == 0.0
tiny = visual_cache.difference(a, nudged)
big = visual_cache.difference(a, different)
assert 0 < tiny < visual_cache.NOISE < big, (tiny, big)
assert not visual_cache.is_regression(tiny), "a 120px patch on a full page is noise, not a regression"
assert visual_cache.is_regression(big)
assert visual_cache.difference(b"not an image", b"also not") is None       # unmeasurable, never guessed
assert not visual_cache.is_regression(None)

# -- the cache: second identical round makes no call --------------------------------------------
ws = Path(tempfile.mkdtemp())
c = visual_cache.VisualCache(ws)
st = c.prepare("375x812", a)
assert st["changed"] and st["payload"] and st["cached_result"] is None, "first round has nothing to reuse"
c.store("375x812", a, {"scores": {"hierarchy": 4}, "fixes": []})
c.save()

c2 = visual_cache.VisualCache(ws)                       # a fresh instance: state came off disk
st2 = c2.prepare("375x812", a2)
assert not st2["changed"], "identical screenshot must be recognised"
assert st2["cached_result"]["scores"]["hierarchy"] == 4, "the stored critique is reused"
assert st2["payload"] == b"", "nothing is prepared for sending when no call is needed"
assert c2.hits() == ["375x812"]

st3 = c2.prepare("375x812", different)
assert st3["changed"] and st3["payload"] and st3["cached_result"] is None
assert c2.compare("375x812", different, a)["regression"] is True

# the previous hash is kept when a round is stored
c2.store("375x812", different, {"fixes": []})
assert c2.data["375x812"]["prev_hash"] == visual_cache.digest(a)

# a workspace that cannot be written must not raise
broken = visual_cache.VisualCache(Path(tempfile.mkdtemp()) / "nope" / "\0bad")
broken.store("375x812", a, None)
broken.save()

print("visual_cache tests passed")
