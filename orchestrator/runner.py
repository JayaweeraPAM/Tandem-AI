"""The pipeline: raw request -> Enhancer -> spec (approve) -> Analyst -> graph (approve) ->
execute (PM + agents) -> final validation -> report.  Also `resume` for a run that crashed.

Everything here runs on a worker thread; the UI is reached only through the small interface
documented on HeadlessUI (the desktop app implements the same methods).
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import llm
import settings
from orchestrator import analyst, enhancer, events, library, pm, procs, schemas, trace
from orchestrator.ask import ModelFailed, is_local_provider
from orchestrator.budget import Budget, RunStopped
from orchestrator.graph import GraphState
from orchestrator.scheduler import Cancelled, Scheduler
from orchestrator.worktrees import STATE_DIR, Repo


class HeadlessUI:
    """The UI interface the orchestrator needs. Defaults approve everything (tests, scripts)."""
    _stop_requested = False

    def log_terminal(self, msg, tag="info"):
        pass

    def log_tool_call(self, tool, detail):
        pass

    def refresh_file_tree(self):
        pass

    def _increment_tokens(self, n):
        pass

    def show_llm_error(self, data):
        pass

    def ask_user(self, title, message, buttons):
        return buttons[-1]                      # the safe answer (Stop)

    def ask_questions(self, questions):
        """Blocking questions from the Enhancer -> list of answers, or None to cancel."""
        return [q.get("default") or "use your best judgement" for q in questions]

    def approve_spec(self, spec, auto=False):
        """Return the (possibly edited) spec, or None to cancel."""
        return spec

    def approve_graph(self, graph, critique, auto=False):
        return graph

    def orch_stage(self, stage, detail=""):
        pass


class RunContext:
    def __init__(self, ui, root):
        self.ui = ui
        self.root = Path(root)
        self.state_dir = self.root / STATE_DIR
        self.repo = Repo(self.root)
        o = settings.get().orchestration()
        self.sched = Scheduler(o["local_concurrency"], o["cloud_concurrency"], is_local=is_local_provider)
        self.budget = Budget(settings.get().safety(), o["token_budget"], ask=ui.ask_user, should_stop=self.stop)
        self.spec = None

    def stop(self) -> bool:
        return bool(getattr(self.ui, "_stop_requested", False))

    def notify(self, text: str) -> None:
        self.ui.log_terminal(text)


class Pipeline:
    def __init__(self, ui, root):
        self.ui, self.root = ui, Path(root)
        self.rt = RunContext(ui, root)
        self.gs = None
        self.result = None

    # ── helpers ────────────────────────────────────────────────────────────────────
    def _stage(self, stage: str, detail: str = "") -> None:
        events.emit("pipeline", "pm", stage=stage, detail=detail)
        self.ui.orch_stage(stage, detail)
        self.ui.log_terminal(f"[pipeline] {stage}" + (f": {detail}" if detail else ""))

    def _model_stage(self, title: str, fn):
        """Run a cloud stage. A provider failure shows the error card and asks Retry / Stop;
        nothing is ever substituted for the model's answer."""
        while True:
            try:
                return fn()
            except ModelFailed as e:
                if e.data.get("error_card"):
                    self.ui.show_llm_error(e.data)
                choice = self.ui.ask_user(f"{title} failed", f"{str(e)[:500]}\n\nNothing was substituted. "
                                          "Fix the provider in Settings and retry, or stop.", ["Retry", "Stop"])
                if choice != "Retry":
                    raise RunStopped(f"{title} failed: {str(e)[:160]}")

    def _save(self, name: str, data) -> None:
        self.rt.state_dir.mkdir(parents=True, exist_ok=True)
        (self.rt.state_dir / name).write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")

    # ── the pipeline ───────────────────────────────────────────────────────────────────
    def run(self, raw_request: str, hints: str = "", auto: bool = False) -> dict:
        """Returns {"status": done|not_done|stopped|failed, "report": path, ...}. Never raises."""
        rt = self.rt
        try:
            library.reload()
            rt.repo.init()
            events.set_log_file(rt.state_dir / "events.jsonl")
            trace.attach(rt.state_dir, None)          # counts enhancer / analyst tokens before agents exist
            self._stage("enhance", "turning the request into a spec")
            tier_hint = settings.get().planning_hint()
            spec = self._model_stage("The Enhancer", lambda: enhancer.enhance(rt, raw_request, hints, None, tier_hint))
            blocking = [q for q in spec["open_questions"] if q["blocking"]]
            if blocking:
                answers = self.ui.ask_questions(blocking)
                if answers is None:
                    raise RunStopped("cancelled at the questions")
                qa = list(zip([q["question"] for q in blocking], answers))
                spec = self._model_stage("The Enhancer", lambda: enhancer.enhance(rt, raw_request, hints, qa, tier_hint))
            for q in spec["open_questions"]:
                if not q["blocking"] and q["default"]:
                    a = f"{q['question']} -> assumed: {q['default']}"
                    if a not in spec["assumptions"]:
                        spec["assumptions"].append(a)
            self._save("spec.draft.json", spec)
            spec = self.ui.approve_spec(spec, auto)
            if spec is None:
                raise RunStopped("spec not approved")
            spec = schemas.validate_spec(spec)
            rt.spec = spec

            self._stage("analyze", "critiquing the spec and building the agent graph")
            crit = self._model_stage("The Analyst (critique)", lambda: analyst.critique(rt, spec))
            spec = schemas.apply_critique(spec, crit)
            rt.spec = spec
            self._save("spec.json", spec)
            self._save("critique.json", crit)
            graph = self._model_stage("The Analyst (agent graph)", lambda: analyst.build_graph(rt, spec, crit))
            graph = self.ui.approve_graph(graph, crit, auto)
            if graph is None:
                raise RunStopped("agent graph not approved")
            graph = schemas.validate_graph(graph, library.roles(), set(__import__("orchestrator.validators",
                                                                                 fromlist=["IDS"]).IDS))
            return self._execute(GraphState(graph, rt.state_dir), fresh=True)
        except (RunStopped, Cancelled) as e:
            return self._finish("stopped", str(e))
        except schemas.SchemaError as e:
            return self._finish("failed", f"invalid spec or graph: {e}")
        except Exception as e:
            import traceback
            self.ui.log_terminal(traceback.format_exc()[-1500:], "error")
            return self._finish("failed", f"{type(e).__name__}: {e}")

    def resume(self) -> dict:
        """Continue a run from .tandem/ after a crash or a stop."""
        rt = self.rt
        try:
            library.reload()
            rt.repo.init()
            events.set_log_file(rt.state_dir / "events.jsonl")
            rt.spec = json.loads((rt.state_dir / "spec.json").read_text(encoding="utf-8"))
            gs = GraphState.load(rt.state_dir)
            self._stage("resume", f"{sum(1 for a in gs.agents.values() if a['state'] == 'done')} of "
                                  f"{len(gs.agents)} agents already done")
            return self._execute(gs, fresh=False)
        except (RunStopped, Cancelled) as e:
            return self._finish("stopped", str(e))
        except FileNotFoundError:
            return self._finish("failed", "there is no saved run in this folder to resume")
        except Exception as e:
            import traceback
            self.ui.log_terminal(traceback.format_exc()[-1500:], "error")
            return self._finish("failed", f"{type(e).__name__}: {e}")

    def _execute(self, gs: GraphState, fresh: bool) -> dict:
        rt = self.rt
        self.gs = gs
        gs.save(static=True)
        if fresh:
            notes = rt.root / "PROJECT_NOTES.md"
            if not notes.exists():
                s = rt.spec
                notes.write_text("# Project notes\n\n"
                                 f"Goal: {s['goal']}\nStack: {json.dumps(s['stack'])}\n\n## Assumptions\n"
                                 + "\n".join(f"- {a}" for a in s["assumptions"]) + "\n\n## Decisions\n", encoding="utf-8")
            from orchestrator.worktrees import git
            git(rt.root, "add", "-A")
            git(rt.root, "commit", "-m", "Project notes and run setup", "--allow-empty", check=False)
            rt.repo.tag("baseline")
        self._stage("execute", f"{len(gs.agents)} agents: " + ", ".join(gs.ids()))
        pm.supervise(rt, gs)
        self._stage("final", "checking the acceptance criteria")
        check = pm.done_check(rt, gs)
        report = pm.write_final_report(rt, gs, check)
        events.emit("done", "pm", done=check["done"], summary=check["summary"][:400], report=str(report))
        return self._finish("done" if check["done"] else "not_done", check["summary"], report, check)

    def _finish(self, status: str, detail: str, report=None, check=None) -> dict:
        killed = procs.kill_all()                           # nothing may outlive the run
        if self.gs is not None:
            self.gs.save()
        self.result = {"status": status, "detail": detail, "report": str(report) if report else "",
                       "check": check or {}, "budget": self.rt.budget.snapshot(), "killed": killed,
                       "state_dir": str(self.rt.state_dir)}
        self._stage(status, detail[:200])
        return self.result


def can_resume(root) -> bool:
    d = Path(root) / STATE_DIR
    if not (d / "graph.json").is_file() or not (d / "state.json").is_file() or not (d / "spec.json").is_file():
        return False
    try:
        st = json.loads((d / "state.json").read_text(encoding="utf-8"))
        return any(a.get("state") not in ("done", "dropped") for a in (st.get("agents") or {}).values())
    except ValueError:
        return False
