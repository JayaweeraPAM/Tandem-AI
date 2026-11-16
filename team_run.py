"""Team engine glue: runs orchestrator.runner.Pipeline on a worker thread and gives it the UI hooks
it needs (dialogs, the Agent Map approval). All blocking prompts marshal onto the Tk thread."""
from __future__ import annotations

import json
import threading
from pathlib import Path

import settings
from orchestrator.runner import HeadlessUI, Pipeline


def _blocking(app, fn, *args):
    """Run fn(*args) on the UI thread and wait for its return value (worker threads only)."""
    done, box = threading.Event(), {}

    def go():
        try:
            box["v"] = fn(*args)
        except Exception as e:
            box["e"] = e
        finally:
            done.set()
    app._ui_call(go)
    done.wait()
    if "e" in box:
        raise box["e"]
    return box.get("v")


class TeamUI(HeadlessUI):
    def __init__(self, app):
        self.app = app

    @property
    def _stop_requested(self):
        return bool(self.app._stop_requested)

    def log_terminal(self, msg, tag="info"):
        self.app.log_terminal(msg, tag)

    def refresh_file_tree(self):
        self.app.refresh_file_tree()

    def show_llm_error(self, data):
        self.app.show_llm_error(data)

    def ask_user(self, title, message, buttons):
        return self.app.ask_user(title, message, buttons)

    def ask_questions(self, questions):
        out = []
        for q in questions:
            ans = _blocking(self.app, self.app.ask_text_now, q["question"], f"The Enhancer needs this to proceed.\n\n"
                            f"Suggested: {q.get('default') or '(none)'}")
            if ans is None:
                return None
            out.append(ans.strip() or q.get("default") or "use your best judgement")
        return out

    def approve_spec(self, spec, auto=False):
        if auto:
            return spec
        return _blocking(self.app, self.app.review_json, "Approve the spec", spec)

    def approve_graph(self, graph, critique, auto=False):
        if auto:
            return graph
        done, box = threading.Event(), {}

        def decide(result):
            box["g"] = result
            done.set()
        self.app._ui_call(self.app.agent_map.review, graph, critique, decide)
        done.wait()
        return box.get("g")

    def orch_stage(self, stage, detail=""):
        self.app._ui_call(self.app.team_stage, stage, detail)


def start(app, goal: str, hints: str) -> None:
    ui = TeamUI(app)
    pipe = Pipeline(ui, app.current_workspace_path)
    app.team = pipe
    auto = settings.get().run_mode == "auto"

    def work():
        try:
            res = pipe.run(goal, hints, auto=auto)
        except Exception as e:                       # Pipeline.run never raises; belt and braces
            res = {"status": "failed", "detail": str(e), "report": ""}
        app._ui_call(app.team_finished, res)
    threading.Thread(target=work, daemon=True, name="team-run").start()


def resume(app) -> None:
    ui = TeamUI(app)
    pipe = Pipeline(ui, app.current_workspace_path)
    app.team = pipe

    def work():
        res = pipe.resume()
        app._ui_call(app.team_finished, res)
    threading.Thread(target=work, daemon=True, name="team-resume").start()
