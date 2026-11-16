"""Review mode: edit / reorder / delete / add steps, then run the edited plan.
Auto-run: no review window; a generic fallback plan is still never auto-approved.
Needs a display. Run: python tests/test_review_and_auto_ui.py <review|auto>"""
import json
import os
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

MODE = sys.argv[1] if len(sys.argv) > 1 else "review"
tmp = tempfile.mkdtemp()
os.environ["APPDATA"] = tmp
os.environ["USERPROFILE"] = tmp
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

PLAN = {"complexity": "low", "reasoning": "Three tiny files.", "steps": [
    {"id": f"s{i}", "title": f"Write {c}.txt", "instruction": f"write {c}",
     "acceptance_check": "exists", "depends_on": [f"s{i-1}"] if i > 1 else []}
    for i, c in ((1, "a"), (2, "b"), (3, "c"))]}
seen = {"coder_prompts": [], "planner": [], "n": 0}


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, body):
        d = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(d)))
        self.end_headers()
        self.wfile.write(d)

    def do_GET(self):
        self._send({"data": [{"id": "m"}], "models": [{"name": "qwen2.5-coder:14b"}]})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
        if self.path.endswith("/api/chat"):
            seen["coder_prompts"].append(body["messages"][0]["content"])
            seen["n"] += 1
            n = seen["n"]
            tool = (json.dumps({"tool": "write_file", "path": f"f{(n + 1) // 2}.txt",
                                "content": "hello world"}) if n % 2 else
                    json.dumps({"tool": "step_done", "message": "done"}))
            return self._send({"message": {"content": tool}, "done": True})
        prompt = body["messages"][0]["content"]
        if "A run is in progress" in prompt:
            final = "All steps are done" in prompt
            seen["planner"].append("final" if final else "mid")
            ops = [{"op": "done", "summary": "ok"}] if final else [{"op": "continue"}]
            text = json.dumps({"ops": ops, "note": "ok"})
        else:
            seen["planner"].append("create")
            text = json.dumps(PLAN)
        self._send({"choices": [{"message": {"content": text}}], "usage": {}})


srv = HTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{srv.server_port}"

import customtkinter as ctk  # noqa: E402
import settings  # noqa: E402

S = settings.get()
S.set_provider("openai_compat", enabled=True, base_url=base + "/v1")
S.set_provider("ollama", base_url=base)
S.set_role("planner", provider="openai_compat", model="m", retries=0)
S.set_role("coder", provider="ollama", model="qwen2.5-coder:14b", retries=0)
S.set_ui(run_mode=MODE)

import agent  # noqa: E402

a = agent.AgentGUI()
res = {}


def walk(w):
    yield w
    for c in w.winfo_children():
        yield from walk(c)


def tops():
    return [w for w in a.winfo_children() if isinstance(w, ctk.CTkToplevel)]


def plan_modal():
    return a.plan_section if a.plan_section.reviewing else None


def keyup(widget):
    """Key events go to the focus window, so focus the inner widget first."""
    inner = getattr(widget, "_entry", None) or getattr(widget, "_textbox", widget)
    inner.focus_force()
    inner.update()
    inner.event_generate("<KeyRelease>")
    inner.update()


def buttons(root, text):
    return [w for w in walk(root) if isinstance(w, ctk.CTkButton) and w.cget("text") == text]


def edit_and_approve():
    m = plan_modal()
    res["modal_in_review"] = m is not None
    if m is None:
        return
    buttons(m, "Edit")[0].invoke()            # review is read-only until Edit is pressed
    m.update()
    entries = lambda: [w for w in walk(m) if isinstance(w, ctk.CTkEntry) and w.get().startswith("Write ")]
    # edit step 1's title + instruction
    e = entries()[0]
    e.delete(0, "end"); e.insert(0, "Write A file"); keyup(e)
    tb = [w for w in walk(m) if isinstance(w, ctk.CTkTextbox)][0]
    tb.delete("1.0", "end"); tb.insert("1.0", "EDITED INSTRUCTION"); keyup(tb)
    # move step 3 up, delete (the now) step 3 = original s2, then add a step
    buttons(m, "↑")[2].invoke()          # s3 above s2
    m.update()
    buttons(m, "✕")[2].invoke()          # delete s2 (now third)
    m.update()
    buttons(m, "+ Add step")[0].invoke()
    m.update()
    ents = [w for w in walk(m) if isinstance(w, ctk.CTkEntry) and w.get() == "New step"]
    ents[0].delete(0, "end"); ents[0].insert(0, "Extra"); keyup(ents[0])
    tbs = [w for w in walk(m) if isinstance(w, ctk.CTkTextbox)]
    tbs[-1].insert("1.0", "do extra"); keyup(tbs[-1])
    res["edited_headline"] = "edited by you" in m.sub_lbl.cget("text")
    buttons(m, "Approve & run")[0].invoke()


def finish():
    res["mode"] = MODE
    res["running"] = a._agent_running
    res["status"] = a.ai_status_lbl.cget("text")
    labels = [str(w.cget("text")) for w in walk(a.checklist) if isinstance(w, ctk.CTkLabel)]
    res["checklist"] = [t.split(". ", 1)[1] for t in labels if t[:1].isdigit() and ". " in t]
    res["planner"] = list(seen["planner"])
    res["coder_saw_edit"] = any("EDITED INSTRUCTION" in p for p in seen["coder_prompts"])
    res["coder_saw_deleted"] = any("Write b.txt" in p for p in seen["coder_prompts"])
    res["modal_left_open"] = plan_modal() is not None
    a.destroy()


a._composer_placeholder_off()
a.agent_goal_box.insert("1.0", "write files")
a.after(300, a.start_agent_pipeline)
if MODE == "review":
    a.after(5000, edit_and_approve)
else:
    a.after(5000, lambda: res.__setitem__("modal_in_auto", plan_modal() is not None))
a.after(15000, finish)
a.update()
a.mainloop()
print(res)
if MODE == "review":
    assert res["modal_in_review"] and res["edited_headline"], res
    assert res["checklist"] == ["Write A file", "Write c.txt", "Extra"], res     # edited+reordered+deleted+added
    assert res["coder_saw_edit"] and not res["coder_saw_deleted"], res
    assert res["status"] == "Complete" and not res["running"], res
    assert res["planner"] == ["create", "final"], res
    print("review mode UI test passed")
else:
    assert res["modal_in_auto"] is False and not res["modal_left_open"], res     # no review window
    assert res["status"] == "Complete" and res["planner"] == ["create", "final"], res
    print("auto-run UI test passed")
