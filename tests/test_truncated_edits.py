"""A fix reply cut off by the output limit must never be applied half-way.

Run: python tests/test_truncated_edits.py
"""
import os
import sys
import tempfile

os.environ["APPDATA"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import fixer  # noqa: E402
import write_guard  # noqa: E402

CSS = """:root {
  --bg: #1c1410;
  --accent: #d98c3f;
}

.site-header {
  position: sticky;
  top: 0;
}

.mobile-menu-btn {
  display: none;
}

.hero {
  padding: 64px 0;
}
"""

COMPLETE = """<<<EDIT style.css>>>
<<<SEARCH
.mobile-menu-btn {
  display: none;
}
=====
.mobile-menu-btn {
  display: none;
}

.nav-toggle {
  display: none;
}
>>>
"""

# the same reply, cut off by the output limit in the middle of the replacement
TRUNCATED = COMPLETE.rsplit(".nav-toggle {", 1)[0] + ".nav-toggle {\n  display: non"

TWO_BLOCKS_ONE_CUT = COMPLETE + """<<<SEARCH
.hero {
  padding: 64px 0;
}
=====
.hero {
  padding: 96px 0;
  text-al"""

# ── a complete reply still applies, as before ───────────────────────────────────────────
new, n, total = fixer.apply_edit_reply(CSS, COMPLETE, "style.css")
assert (n, total) == (1, 1) and ".nav-toggle" in new
assert write_guard.check_write("style.css", new, CSS, False) == ""

# ── the bug: the cut-off block used to be applied whole, breaking the file ──────────────
broken, n, _ = fixer.apply_edit_reply(CSS, TRUNCATED, "style.css")
assert n == 1, "precondition: the raw parser does read the partial block"
assert "unbalanced braces" in write_guard.truncation_problem("style.css", broken), \
    "precondition: applying it leaves the stylesheet broken"

# ── complete_blocks_only keeps only what the model actually finished ────────────────────
assert fixer.complete_blocks_only(TRUNCATED) == "", "no block was closed: nothing is safe to apply"
assert fixer.parse_edits(fixer.complete_blocks_only(TRUNCATED), "style.css") == []

kept = fixer.complete_blocks_only(TWO_BLOCKS_ONE_CUT)
assert kept and "text-al" not in kept and ".nav-toggle" in kept
new2, n2, total2 = fixer.apply_edit_reply(CSS, kept, "style.css")
assert (n2, total2) == (1, 1) and ".nav-toggle" in new2 and "96px" not in new2
assert write_guard.check_write("style.css", new2, CSS, False) == ""

# ── <<<END>>> closes a block too, and a complete reply is left untouched ────────────────
assert fixer.complete_blocks_only(COMPLETE).rstrip() == COMPLETE.rstrip()
ended = COMPLETE.rstrip()[: -len(">>>")] + "<<<END>>>\n"
assert fixer.parse_edits(fixer.complete_blocks_only(ended), "style.css")

# ── the fix round asks for enough room to finish a block ────────────────────────────────
assert fixer.EDIT_MAX_TOKENS >= 1200

print("OK test_truncated_edits")
