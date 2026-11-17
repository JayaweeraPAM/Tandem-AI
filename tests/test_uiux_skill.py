"""UI/UX Pro Max ships with the app, is on by default, and the Settings switch turns it off for the engine.
Run: python tests/test_uiux_skill.py"""
import os
import sys
import tempfile

tmp = tempfile.mkdtemp()
os.environ["APPDATA"] = tmp
os.environ["USERPROFILE"] = tmp          # no ~/.claude copy: must work from the bundled one
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from pathlib import Path  # noqa: E402

import config  # noqa: E402
import design_intel  # noqa: E402
import settings  # noqa: E402
import webbridge  # noqa: E402

root = Path(__file__).resolve().parent.parent / "skills" / "ui-ux-pro-max"
assert Path(config.UIUX_SKILL_DIR) == root, config.UIUX_SKILL_DIR       # the bundled copy, not ~/.claude
for f in ("LICENSE", "BUNDLED.txt", "SKILL.md", "scripts/search.py", "data/colors.csv"):
    assert (root / f).is_file(), f
assert "MIT" in (root / "LICENSE").read_text(encoding="utf-8")

assert settings.get().design.get("use_skill") is True                    # on by default
assert design_intel.is_available()
ds = design_intel.design_system("A one-page site for a coffee roastery with a menu and opening hours")
assert ds and "#" in ds, ds[:200]                                       # a real palette came back

api = webbridge.Api(workspace=tmp)
info = api.settings_get()["design"]
assert info["uiux_on"] and info["uiux_installed"] and "2." in info["uiux_version"]
assert api.set_design("uiux", False)["design"]["uiux_on"] is False
assert not design_intel.is_available()                                 # switched off: the engine skips it
assert api.set_design("uiux", True)["design"]["uiux_on"] and design_intel.is_available()
assert api.set_design("nonsense", True)["ok"] is False
print("ui/ux pro max tests passed")
