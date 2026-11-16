"""Tab order and the read-only Terminal. Needs a display."""
import os
import sys
import tempfile

tmp = tempfile.mkdtemp()
os.environ["APPDATA"] = tmp
os.environ["USERPROFILE"] = tmp
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import customtkinter as ctk  # noqa: E402
import agent  # noqa: E402

a = agent.AgentGUI()
res = {}


def walk(w):
    yield w
    for c in w.winfo_children():
        yield from walk(c)


def go():
    a.update()
    res["order"] = list(a.center_tabs._name_list)
    term = a.center_tabs.tab("Terminal")
    res["entries"] = [w for w in walk(term) if isinstance(w, (ctk.CTkEntry, ctk.CTkOptionMenu))]
    btns = [str(w.cget("text")) for w in walk(term) if isinstance(w, ctk.CTkButton)]
    res["buttons"] = sorted(btns)
    res["no_execute"] = not any("EXECUTE" in b for b in btns)
    res["state"] = str(a.terminal_box.cget("state"))
    # the app can still write to it, the user cannot type into it
    a.log_terminal("hello from the agent")
    a.update()
    res["logged"] = "hello from the agent" in a.terminal_box.get("1.0", "end")
    a.terminal_box._textbox.focus_force()
    a.terminal_box._textbox.insert("end", "typed by user")          # what a keystroke does
    for ch in "xyz":
        a.terminal_box._textbox.event_generate("<Key>", keysym=ch)
    a.update()
    res["user_blocked"] = "typed by user" not in a.terminal_box.get("1.0", "end") and \
        "xyz" not in a.terminal_box.get("1.0", "end")
    res["state_after"] = str(a.terminal_box.cget("state"))
    a.clear_log()
    res["cleared"] = a.terminal_box.get("1.0", "end").strip() == ""
    res["clear_state"] = str(a.terminal_box.cget("state"))
    # a run starts only from the composer
    a.agent_goal_box.delete("1.0", "end")
    a._composer_empty = True
    a.start_agent_pipeline()
    a.update()
    res["refused"] = a.ai_status_lbl.cget("text") == "Not started"
    a.destroy()


a.after(800, go)
a.update()
a.mainloop()
print(res)
assert res["order"] == ["AI Agent Mode", "Diff View", "Model Monitor", "Editor", "Terminal"], res
assert res["entries"] == [] and res["no_execute"], res
assert res["buttons"] == ["Clear", "\U0001f512 Auto-scroll"], res
assert res["state"] == "disabled" and res["logged"] and res["user_blocked"], res
assert res["state_after"] == "disabled" and res["cleared"] and res["clear_state"] == "disabled", res
assert res["refused"], res
print("tabs + read-only terminal test passed")
