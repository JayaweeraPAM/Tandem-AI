"""Wallpaper core: normalize/clamp, import (copy + downscale + cache-bust), presets, render without edge artefacts,
glass colours, missing-file fallback, export/import contains the path only. Run: python tests/test_wallpaper.py"""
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

import settings  # noqa: E402
import wallpaper as wp  # noqa: E402

# normalize clamps every slider and survives junk
n = wp.normalize({"blur": 99, "dim": 5, "panel_alpha": 0.01, "panel_blur": "x", "preset": "nope", "rev": "3"})
assert n["blur"] == 40 and n["dim"] == 0.9 and n["panel_alpha"] == 0.2 and n["panel_blur"] == 16 and n["preset"] == "Neural" \
    and n["rev"] == 3, n
assert wp.normalize(None) == wp.normalize({}) and wp.DEFAULTS["dim"] >= 0.55
# nothing chosen -> the bundled Neural wallpaper with its look; values the user set are kept
d = wp.normalize({})
assert d["preset"] == "Neural" and d["blur"] == 0 and wp.load_source(d).size == (1376, 768), d
assert wp.normalize({"blur": 25})["blur"] == 25

# presets generate without assets
assert len(wp.PRESETS) >= 4
for name in wp.PRESETS:
    im = wp.make_preset(name, (320, 180))
    assert im.size == (320, 180)

# import: copied into user data, downscaled to <= 1920 wide, old copy removed, file name cache-busted
src = Path(tmp) / "big.png"
Image.new("RGB", (4000, 2000), (200, 40, 40)).save(src)
p1 = wp.import_image(str(src), 1)
assert Path(p1).is_file() and str(wp.WALLPAPER_DIR) in p1 and Image.open(p1).width == 1920
src.unlink()                                                    # the original can move away
assert Path(p1).is_file()
p2 = wp.import_image(str(Path(tmp) / "x.png") if False else p1, 2)
assert p2 != p1 and not Path(p1).exists() and Path(p2).is_file(), "cache-busted name, previous copy removed"

# render: exact size, blur does not darken the edges (bleed), dim applies
base = Image.new("RGB", (800, 400), (240, 240, 240))
ImageDraw = __import__("PIL.ImageDraw", fromlist=["ImageDraw"])
ImageDraw.Draw(base).rectangle([300, 100, 500, 300], fill=(10, 10, 10))
out = wp.render(base, (320, 180), {"blur": 40, "dim": 0.0})
assert out.size == (320, 180)
edge = out.getpixel((0, 0))
assert min(edge) > 200, f"blurred edge must stay bright (no dark fringe): {edge}"
dimmed = wp.render(base, (320, 180), {"blur": 0, "dim": 0.5})
assert abs(dimmed.getpixel((0, 0))[0] - 120) <= 3, dimmed.getpixel((0, 0))

# glass colours: alpha 1 = solid theme colour; lower alpha moves toward the wallpaper
assert wp.glass("#0F1014", (200, 100, 50), 1.0) == "#0f1014"
assert wp.glass("#0F1014", (200, 100, 50), 0.5) == "#6c3a23"
assert wp.contrast_ok("#F5F5F7", wp.glass("#0F1014", (60, 40, 30), 0.62)), "light text stays readable on the default dim"

# missing / corrupt file -> no wallpaper, no exception
assert wp.load_source({"path": str(Path(tmp) / "gone.jpg")}) is None
bad = Path(tmp) / "bad.jpg"
bad.write_text("not an image")
assert wp.load_source({"path": str(bad)}) is None
assert wp.thumbnail({"preset": wp.NONE}) is None and wp.thumbnail({"preset": "Ember"}) is not None
assert wp.thumbnail({"path": ""}) is not None                    # nothing chosen = the Neural default

# settings: persisted, exported (path only), imported
S = settings.get()
S.set_wallpaper(path=p2, blur=22, dim=0.7, reduce_effects=True)
out_json = Path(tmp) / "export.json"
S.export_to(out_json)
data = json.loads(out_json.read_text(encoding="utf-8"))
w = data["design"]["wallpaper"]
assert w["path"] == p2 and w["blur"] == 22 and w["reduce_effects"] is True
assert "image" not in json.dumps(w).lower().replace("path", "") and len(json.dumps(w)) < 400, "no pixel data in the export"
S.set_wallpaper(path="", blur=5)
S.import_from(out_json)
assert S.wallpaper()["blur"] == 22 and S.wallpaper()["path"] == p2
print("wallpaper core tests passed")
