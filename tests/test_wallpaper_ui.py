"""Settings > Design > Wallpaper drives the live backdrop. Run: python tests/test_wallpaper_ui.py"""
import os
import sys
import tempfile
from pathlib import Path

tmp = tempfile.mkdtemp()
os.environ["APPDATA"] = tmp
os.environ["USERPROFILE"] = tmp
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PIL import Image  # noqa: E402

import agent  # noqa: E402
import settings  # noqa: E402
import wallpaper  # noqa: E402

S = settings.get()
a = agent.AgentGUI()
a.geometry("1300x820+30+30")
for _ in range(40):
    a.update()
assert hasattr(a, "backdrop") and a.backdrop.active, "the bundled Neural wallpaper is the default"
import settings_ui  # noqa: E402

win = settings_ui.SettingsWindow(a)
for _ in range(20):
    win.update()
assert win.wp_preview.cget("text") != "No wallpaper"          # the Neural default is shown

# preset: persists, backdrop turns on, panels are tinted away from the solid theme colour
win._wp_preset("Aurora")
for _ in range(30):
    a.update()
cfg = S.wallpaper()
assert cfg["preset"] == "Aurora" and cfg["rev"] == 1 and a.backdrop.active
import theme as T  # noqa: E402
assert a.sb_outer.cget("fg_color") != T.BG_SIDE, "the panel is tinted from the wallpaper"

# sliders: live + persisted + clamped
win._wp_slide("blur", 33)
win._wp_slide("dim", 0.8)
win._wp_slide("panel_alpha", 0.3)
for _ in range(30):
    a.update()
cfg = S.wallpaper()
assert cfg["blur"] == 33 and abs(cfg["dim"] - 0.8) < 1e-6 and abs(cfg["panel_alpha"] - 0.3) < 1e-6
import glass  # noqa: E402
assert glass.BLUR == 16 or glass.BLUR == cfg["panel_blur"]

# choose image (the dialog is replaced by a known file): copied to user data, downscaled, cache-busted
big = Path(tmp) / "pic.png"
Image.new("RGB", (3000, 1500), (120, 60, 200)).save(big)
settings_ui.filedialog.askopenfilename = lambda **k: str(big)
win._wp_choose()
for _ in range(30):
    a.update()
cfg = S.wallpaper()
assert cfg["path"].startswith(str(wallpaper.WALLPAPER_DIR)) and cfg["preset"] == "" and cfg["rev"] == 2
assert Image.open(cfg["path"]).width == 1920
big.unlink()
assert a.backdrop.active

# reduce effects: solid theme colours, wallpaper hidden
win.wp_reduce_var.set(True)
win._wp_set(reduce_effects=True)
for _ in range(30):
    a.update()
assert not a.backdrop.active and a.sb_outer.cget("fg_color") == T.BG_SIDE
win._wp_set(reduce_effects=False)
for _ in range(30):
    a.update()
assert a.backdrop.active

# a stored file that went missing: no wallpaper, no error
os.remove(cfg["path"])
a.apply_wallpaper()
for _ in range(20):
    a.update()
assert not a.backdrop.active
win._wp_refresh()
assert "missing" in win.wp_preview.cget("text").lower()

# remove
win._wp_remove()
for _ in range(20):
    a.update()
assert S.wallpaper()["path"] == "" and S.wallpaper()["preset"] == "none" and not a.backdrop.active
win.destroy()
a.destroy()
print("wallpaper UI tests passed")
