"""Design skill loader + Reload button. Run: python tests/test_design_skill.py"""
import os
import sys
import tempfile
from pathlib import Path

tmp = tempfile.mkdtemp()
os.environ["APPDATA"] = tmp
os.environ["USERPROFILE"] = tmp
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import design_skill  # noqa: E402
import settings  # noqa: E402

S = settings.get()
design_skill.CLAUDE_SKILL_DIR = Path(tmp) / "home" / ".claude" / "skills" / "ui-ux-pro-max"   # absent

# bundled: under 1500 words, covers every required topic
bundled = design_skill.BUNDLED.read_text(encoding="utf-8")
assert len(bundled.split()) < 1500, len(bundled.split())
low = bundled.lower()
for topic in ("spacing", "typography", "dark", "light", "contrast", "hero", "features", "pricing",
              "testimonials", "faq", "footer", "cta", "responsive", "motion", "anti-patterns",
              "prefers-reduced-motion", "gradient"):
    assert topic in low, topic
i = design_skill.reload()
assert i["source"] == "bundled" and i["words"] == len(bundled.split()) and not i["note"]
assert design_skill.skill_text().startswith("# UI/UX design playbook")

# off switch removes it completely
S.set_design(use_skill=False)
assert design_skill.skill_text() == ""
S.set_design(use_skill=True)

# missing sources are silent: nonexistent override falls back (note only, no exception)
S.set_design(skill_path=str(Path(tmp) / "nope.md"))
i = design_skill.reload()
assert i["source"] == "bundled" and "not readable" in i["note"]

# user override wins, and Reload picks up edits without a restart
ov = Path(tmp) / "mine.md"
ov.write_text("# Mine\nuse teal only", encoding="utf-8")
S.set_design(skill_path=str(ov))
assert design_skill.reload()["source"] == "override" and "teal" in design_skill.skill_text()
ov.write_text("# Mine\nuse coral only", encoding="utf-8")
assert "teal" in design_skill.skill_text()                      # cached until Reload
design_skill.reload()
assert "coral" in design_skill.skill_text()

# a skill FOLDER works too (SKILL.md inside)
folder = Path(tmp) / "folder-skill"
folder.mkdir()
(folder / "SKILL.md").write_text("---\nname: x\n---\n# From folder\nhello", encoding="utf-8")
S.set_design(skill_path=str(folder))
assert design_skill.reload()["source"] == "override" and "From folder" in design_skill.skill_text()

# ~/.claude skill: used when present and small, ignored when huge; override still wins
S.set_design(skill_path="")
design_skill.CLAUDE_SKILL_DIR.mkdir(parents=True)
(design_skill.CLAUDE_SKILL_DIR / "SKILL.md").write_text("---\nname: u\n---\n# Claude skill\nambient", encoding="utf-8")
i = design_skill.reload()
assert i["source"] == "claude skill" and "ambient" in design_skill.skill_text() \
    and "name: u" not in design_skill.skill_text()
S.set_design(skill_path=str(ov))
assert design_skill.reload()["source"] == "override"
S.set_design(skill_path="")
(design_skill.CLAUDE_SKILL_DIR / "SKILL.md").write_text("word " * 3000, encoding="utf-8")
assert design_skill.reload()["source"] == "bundled"            # too big: ignored silently
print("design skill loader tests passed")

# ── the Reload button in Settings > Design ─────────────────────────────────────
import agent  # noqa: E402

(design_skill.CLAUDE_SKILL_DIR / "SKILL.md").unlink()
a = agent.AgentGUI()
res = {}


def go():
    a.open_settings()
    w = a._settings_win
    res["status0"] = w.skill_status.cget("text")
    ov.write_text("# Edited\n" + "word " * 50, encoding="utf-8")
    w.skill_path.insert(0, str(ov))
    w._save_skill_path()                                       # same code path as Browse/Return
    res["status1"] = w.skill_status.cget("text")
    ov.write_text("# Edited again\n" + "word " * 70, encoding="utf-8")
    w.reload_skill()                                           # what the Reload button calls
    res["status2"] = w.skill_status.cget("text")
    res["switch"] = w.use_skill_var.get()
    a.destroy()


a.after(800, go)
a.update()
a.mainloop()
print(res)
assert "bundled" in res["status0"] and "904 words" in res["status0"]
assert "override" in res["status1"] and "52 words" in res["status1"]
assert "73 words" in res["status2"] and res["switch"] is True
print("design skill Reload UI test passed")
