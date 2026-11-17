"""New layout: starter cards, composer chips + expandable Context, compact agent rows with a warning badge
(popover + Use recommended), Run/Stop in one place, no Run-configuration card. Run: python tests/test_glass_layout_ui.py"""
import os
import sys
import tempfile

tmp = tempfile.mkdtemp()
os.environ["APPDATA"] = tmp
os.environ["USERPROFILE"] = tmp
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import customtkinter as ctk  # noqa: E402

import agent  # noqa: E402
import settings  # noqa: E402
import theme as T  # noqa: E402

S = settings.get()
S.set_role("coder", provider="ollama", model="gpt-oss:20b")           # a reasoning model: should show the badge
a = agent.AgentGUI()
a.geometry("1300x820+30+30")
for _ in range(40):
    a.update()
a._check_vram()


def walk(w):
    yield w
    for c in w.winfo_children():
        yield from walk(c)


# no Run-configuration card, no sidebar Stop button, no orange warning text block
texts = [w.cget("text") for w in walk(a.sidebar) if isinstance(w, ctk.CTkLabel)]
assert not any("RUN CONFIGURATION" in str(t).upper() for t in texts), "the duplicated Run configuration is gone"
assert not any("Stop agent" in str(w.cget("text")) for w in walk(a.sidebar) if isinstance(w, (ctk.CTkLabel, ctk.CTkButton))),     "no sidebar Stop"
assert not hasattr(a, "vram_warn_lbl")

# compact agent rows: one line (role + provider . model), dropdowns collapsed until clicked
rows = a.role_panel.rows
assert all(not r.config.winfo_ismapped() for r in rows.values())
assert "\n" not in rows["coder"].summary.cget("text") and rows["planner"].summary.cget("text")
assert rows["coder"].warn.winfo_ismapped(), "the Coder row carries a warning badge for gpt-oss"
assert not rows["planner"].warn.winfo_ismapped()

# warning popover + Use recommended
rows["coder"]._show_warning()
for _ in range(10):
    a.update()
assert rows["coder"]._pop is not None
btns = [w.cget("text") for w in walk(rows["coder"]._pop) if isinstance(w, ctk.CTkButton)]
assert "Use recommended" in btns and "Dismiss" in btns, btns
rows["coder"]._warn_fix()
for _ in range(10):
    a.update()
assert S.role("coder")["model"] == agent.AgentGUI.RECOMMENDED_CODER
assert not rows["coder"].warn.winfo_ismapped(), "the badge clears once the recommended model is selected"
rows["coder"]._close_warning()

# chips live in the composer; Context is collapsed by default and expands
bar = a.composer.chip_bar
assert len(a._run_setting_menus) == 4 and all(str(m.master) == str(bar) for m in a._run_setting_menus)
assert not a.composer.ctx_open and not a.composer.ctx_host.winfo_ismapped()
h0 = a.composer.band_height()
a._toggle_context()
for _ in range(10):
    a.update()
assert a.composer.ctx_open and a.composer.ctx_host.winfo_ismapped() and a.composer.band_height() > h0
assert a.ctx_btn.cget("text").startswith("−")
a.agent_hint_entry.insert(0, "warm amber")
a._toggle_context()
assert a.ctx_btn.cget("text") == "Context ●", a.ctx_btn.cget("text")

# starter cards: 4 clickable cards fill the composer (and the Mode chip); the flow hint is shown
feed = a.ai_feed
assert feed._empty is not None
cards = [w for w in walk(feed._empty) if isinstance(w, ctk.CTkLabel) and w.cget("text") in
         ("Premium landing page", "Portfolio site", "Dashboard UI", "Fix bugs in this folder")]
assert len(cards) == 4
flow = " ".join(str(w.cget("text")) for w in walk(feed._empty) if isinstance(w, ctk.CTkLabel))
assert "Planner" in flow and "Coder" in flow and "Reviewer" in flow
fix = next(c for c in cards if c.cget("text") == "Fix bugs in this folder")
fix._label.event_generate("<Button-1>")
for _ in range(10):
    a.update()
assert "Find and fix the bugs" in a.agent_goal_box.get("1.0", "end") and a.goal_type_var.get() == "Fix bug"
land = next(c for c in cards if c.cget("text") == "Premium landing page")
land._label.event_generate("<Button-1>")
for _ in range(10):
    a.update()
assert a.goal_type_var.get() == "Web Design" and "coffee" in a.agent_goal_box.get("1.0", "end")

# Run and Stop are ONE button in ONE place: Run when idle, Stop while a run is active
assert a.agent_send_btn.cget("text").startswith("Run")

# contrast of the small labels on the panel colour (>= 4.5:1) and nothing smaller than 11px in the sidebar chrome
import wallpaper  # noqa: E402
assert wallpaper.contrast_ok(T.TEXT_TERT, T.BG_ELEV) and wallpaper.contrast_ok(T.TEXT_SEC, T.BG_ELEV)
sizes = [abs(w.cget("font").cget("size")) for w in walk(a.sidebar) if isinstance(w, ctk.CTkLabel)]
assert min(sizes) >= 11, sorted(set(sizes))
a.destroy()
print("glass layout UI tests passed")
