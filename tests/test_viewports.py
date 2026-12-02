"""Viewports are width x height and configurable, and the checks that used to be pinned to 375 / 1024 / 1440
follow whatever set is configured. Run: python tests/test_viewports.py"""
import os
import sys
import tempfile

tmp = tempfile.mkdtemp()
os.environ["APPDATA"] = tmp
os.environ["USERPROFILE"] = tmp
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import settings  # noqa: E402
import verifier  # noqa: E402

# -- the brief's five sizes are the default, heights included ------------------------------------
assert verifier.sizes(verifier.VIEWPORTS) == [(375, 812), (390, 844), (768, 1024), (1366, 768), (1920, 1080)]
assert (1920, 1080) in verifier.VIEWPORTS and (768, 1024) in verifier.VIEWPORTS

# -- bare widths still work (old callers), with a default height ---------------------------------
assert verifier.sizes((375, 1440)) == [(375, verifier.DEFAULT_HEIGHT), (1440, verifier.DEFAULT_HEIGHT)]
assert verifier.sizes([[414, 896]]) == [(414, 896)]
assert verifier.sizes(()) == []
assert verifier.sizes(((1440, 900), (375, 812))) == [(375, 812), (1440, 900)], "smallest width first"
assert verifier.sizes(((375, 812), (375, 812))) == [(375, 812)], "a duplicate viewport is not run twice"
assert verifier.label_of(375, 812) == "375x812"

# -- Settings drives the set, and a broken setting falls back to the default ----------------------
S = settings.get()
S.data["ui"]["viewports"] = [[414, 896], [1280, 720]]
assert verifier.configured_viewports() == [(414, 896), (1280, 720)]
S.data["ui"]["viewports"] = []
assert verifier.configured_viewports() == verifier.sizes(verifier.VIEWPORTS), "empty: use the default"
del S.data["ui"]["viewports"]
assert verifier.configured_viewports() == verifier.sizes(verifier.VIEWPORTS), "absent: use the default"
S.data["ui"]["viewports"] = [[375, 812], [1366, 768]]

# -- the breakpoint roles the checks key off ------------------------------------------------------
# A set with no 1024 and no 1440 must still get a contrast pass at each end and one motion check.
src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "verifier.py"),
           encoding="utf-8").read()
assert "if w in contrast_at:" in src and "if w == motion_at:" in src, "checks must not be pinned to magic widths"
assert "if w == flow_at and vis:" in src
assert "w <= MOBILE_MAX" in src and "w >= DESKTOP_MIN" in src
assert "if w in (375, 1440):" not in src and "if w == 1024:" not in src
assert verifier.MOBILE_MAX == 768 and verifier.DESKTOP_MIN == 1024

widths = [w for w, _ in verifier.sizes(((390, 844), (1366, 768)))]
assert {widths[0], widths[-1]} == {390, 1366}, "contrast is checked at the narrowest and widest"
assert next((w for w in widths if w >= verifier.DESKTOP_MIN), widths[-1]) == 1366
mobile_only = [w for w, _ in verifier.sizes(((375, 812),))]
assert next((w for w in mobile_only if w >= verifier.DESKTOP_MIN), mobile_only[-1]) == 375, \
    "a mobile-only set still gets a reduced-motion check, at its widest viewport"

print("viewport tests passed")
