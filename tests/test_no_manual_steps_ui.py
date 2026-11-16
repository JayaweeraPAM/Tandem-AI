"""Manual step controls are gone; tier menu present; AI Agent Mode is the default tab."""
import os
import sys
import tempfile

tmp = tempfile.mkdtemp()
os.environ["APPDATA"] = tmp
os.environ["USERPROFILE"] = tmp
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import customtkinter as ctk  # noqa: E402
import settings  # noqa: E402
import agent  # noqa: E402

S = settings.get()
assert S.planning_hint("simple") == "small, usually 4-10 steps"
assert S.planning_hint("normal") == "8-20 steps" and S.planning_hint("premium") == "15-40 steps"
assert S.planning_hint("custom") == ""
assert not any("default_steps" in str(v) for v in S.data["tiers"].values())

a = agent.AgentGUI()
res = {}


def walk(w):
    yield w
    for c in w.winfo_children():
        yield from walk(c)


def check():
    res["tab"] = a.center_tabs.get()
    res["no_slider"] = not any(isinstance(w, ctk.CTkSlider) and w.cget("to") == 40 for w in walk(a))
    res["no_steps_text"] = not any(isinstance(w, ctk.CTkLabel) and str(w.cget("text")).startswith("Steps")
                                   for w in walk(a))
    res["tier_menus"] = sum(1 for w in walk(a) if isinstance(w, ctk.CTkOptionMenu)
                            and "Normal" in w.cget("values"))
    a.destroy()


a.after(1200, check)
a.update()
a.mainloop()
print(res)
assert res["tab"] == "AI Agent Mode" and res["no_slider"] and res["no_steps_text"], res
assert res["tier_menus"] == 1, res          # Run settings card only (Terminal is read-only)
print("no manual steps UI test passed")
