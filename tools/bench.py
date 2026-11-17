"""Headless benchmark of an engine on a goal (docs/PLANNER_REVIEWER_CODER.md §14.1).

    python tools/bench.py --engine solo --goal kiln --runs 3 --out docs/baseline_solo.json [--coder MODEL]

Real models from Settings (the --coder override is in memory only; settings.json is not written).
Metrics per run: cloud_calls/tokens by role, coder calls/tokens, wall time, files written vs rewritten
(a write to a file already verified), verifier defects (failing rows over the run), final pass/fail
(a fresh verifier run on the finished workspace)."""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import tempfile
import threading
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import agent_core  # noqa: E402
import llm  # noqa: E402
import settings  # noqa: E402
import verifier  # noqa: E402
import write_guard  # noqa: E402

GOALS = {"kiln": "Build a single-page landing page for Kiln Coffee, a small-batch coffee roaster, with plain HTML, "
                 "CSS and JS: sticky header with nav and a mobile hamburger menu, hero with a call to action, a menu "
                 "section with 3 drink cards, an about section, and a footer with address and hours. Warm dark "
                 "palette, responsive from 375px to 1440px."}
LOCAL_KINDS = ("ollama",)
GOAL_TYPE = "Web Design"


class HeadlessUI:
    def __init__(self, ws: str, log_path: Path):
        self.current_workspace_path = ws
        self.session_history, self.current_turns = [], []
        self._stop_requested = False
        self.planner_calls = 0
        self.verify_state, self.plan_brief, self.design_system, self.design_ctx = {}, {}, "", {}
        self.file_mode_enabled = True
        self._log = open(log_path, "w", encoding="utf-8")
        self.lock = threading.Lock()

    def log_terminal(self, m, tag="info"):
        with self.lock:
            self._log.write(f"[{tag}] {m}\n")
            self._log.flush()

    def log_ai_status(self, *a): pass
    def log_ai_step(self, *a): pass
    def log_ai_result(self, *a): pass
    def log_tool_call(self, *a): pass
    def log_plan_change(self, *a): self.log_terminal(" ".join(map(str, a)), "plan")
    def _show_diff(self, *a): pass
    def refresh_file_tree(self, *a): pass
    def _increment_tokens(self, n): pass
    def set_running(self, r): pass
    def update_checklist(self, p): pass
    def show_llm_error(self, d): self.log_terminal(f"LLM ERROR {d.get('error')}", "error")

    def ask_user(self, title, msg, buttons):
        self.log_terminal(f"ASK {title}: {msg[:300]} -> {buttons[-1]}", "ask")
        return buttons[-1]                          # headless: never continue past a safety stop


def is_cloud(role: str) -> bool:
    r = llm.resolve_role(role)
    return r.get("provider") != "ollama" or "cloud" in (r.get("model") or "")


def run_once(engine: str, goal: str, run_dir: Path) -> dict:
    ws = run_dir / "ws"
    ws.mkdir(parents=True, exist_ok=True)
    ui = HeadlessUI(str(ws), run_dir / "log.txt")
    m = {"cloud_calls": Counter(), "cloud_tokens": Counter(), "coder_calls": 0, "coder_tokens": 0,
         "files_written": 0, "files_rewritten": 0, "verifier_defects": 0, "verifier_runs": 0}
    writes = Counter()
    real_call, real_write, real_verify = llm.call_role, write_guard.atomic_write, verifier.verify

    def counted(role, prompt, *a, **k):
        data = real_call(role, prompt, *a, **k)
        toks = int(data.get("eval_count") or 0) + int(data.get("prompt_eval_count") or 0)
        if role == "coder" and not is_cloud("coder"):
            m["coder_calls"] += 1
            m["coder_tokens"] += toks
        else:
            m["cloud_calls"][role] += 1
            m["cloud_tokens"][role] += toks
        return data

    def write(target, body):
        rel = os.path.relpath(str(target), str(ws)).replace("\\", "/")
        if rel in (getattr(ui, "verified_files", None) or set()):
            m["files_rewritten"] += 1
        writes[rel] += 1
        return real_write(target, body)

    def verify(*a, **k):
        rep = real_verify(*a, **k)
        m["verifier_runs"] += 1
        m["verifier_defects"] += len(rep.failures()) + (1 if rep.error else 0)
        return rep

    agent_core.call_role, llm.call_role, write_guard.atomic_write, verifier.verify = counted, counted, write, verify
    t0 = time.time()
    outcome = "done"
    try:
        if engine != "solo":
            raise SystemExit(f"engine {engine} is not implemented yet")
        plan, brief = agent_core.generate_plan(ui, goal, GOAL_TYPE, "", "")
        ui.plan_brief = brief
        agent_core.agent_loop(ui, goal, GOAL_TYPE, llm.resolve_role("coder").get("model", ""), plan, "", "")
    except Exception as e:                                       # PlannerFailed, RunStopped, crashes: recorded, not hidden
        outcome = f"{type(e).__name__}: {e}"[:300]
    finally:
        agent_core.call_role, llm.call_role, write_guard.atomic_write, verifier.verify = (
            real_call, real_call, real_write, real_verify)
    wall = time.time() - t0
    final = verifier.verify(ws, goal, design=True, image_needs=getattr(ui, 'image_needs', None), tier='normal')
    m["files_written"] = len(writes)
    m["writes_total"] = sum(writes.values())
    return {"outcome": outcome, "wall_s": round(wall, 1), "cloud_calls": dict(m["cloud_calls"]),
            "cloud_calls_total": sum(m["cloud_calls"].values()), "cloud_tokens": dict(m["cloud_tokens"]),
            "cloud_tokens_total": sum(m["cloud_tokens"].values()), "coder_calls": m["coder_calls"],
            "coder_tokens": m["coder_tokens"], "files_written": m["files_written"], "writes_total": m["writes_total"],
            "files_rewritten": m["files_rewritten"], "verifier_runs": m["verifier_runs"],
            "images": (ui.image_result or {}).get("report", "no image needs") if getattr(ui, "image_result", None) else "no image needs",
            "attribution": (ws / "ATTRIBUTION.md").is_file(),
            "efficiency": {k: v for k, v in (getattr(ui, "eff", {}) or {}).items()},
            "design_fail_rows": [f"{r.viewport} {r.check}: {r.detail[:90]}" for r in final.rows
                                 if r.check.startswith("design:") and not r.ok][:12],
            "verifier_defects": m["verifier_defects"], "final_pass": final.passed,
            "final_failures": [f"{r.viewport}px {r.check}: {r.detail[:100]}" for r in final.failures()][:12]
            + ([final.error] if final.error else []), "files": sorted(writes), "workspace": str(ws)}


def summary(runs):
    keys = ("wall_s", "cloud_calls_total", "cloud_tokens_total", "coder_calls", "coder_tokens", "files_written",
            "writes_total", "files_rewritten", "verifier_defects")
    return {k: round(statistics.mean(r[k] for r in runs), 1) for k in keys} | {
        "final_pass": f"{sum(r['final_pass'] for r in runs)}/{len(runs)}"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--engine", default="solo")
    ap.add_argument("--goal", default="kiln")
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--out", required=True)
    ap.add_argument("--coder", default="")
    a = ap.parse_args()
    s = settings.get()
    if a.coder:
        s.data["roles"]["coder"]["model"] = a.coder               # in memory only
    s.save = lambda *x, **k: None                                 # the bench never writes settings.json
    base = Path(tempfile.mkdtemp(prefix="tandem_bench_"))
    out = Path(a.out)
    roles = {r: {k: llm.resolve_role(r).get(k) for k in ("provider", "model")} for r in ("planner", "coder", "reviewer")}
    runs = []
    for i in range(a.runs):
        print(f"run {i + 1}/{a.runs} ...", flush=True)
        r = run_once(a.engine, GOALS.get(a.goal, a.goal), base / f"run{i + 1}")
        runs.append(r)
        print(json.dumps({k: r[k] for k in ("outcome", "wall_s", "cloud_calls_total", "coder_calls", "final_pass")}),
              flush=True)
        doc = {"engine": a.engine, "goal": a.goal, "tier": "simple", "models": roles,
               "date": time.strftime("%Y-%m-%d %H:%M"), "runs": runs, "mean": summary(runs)}
        out.write_text(json.dumps(doc, indent=1), encoding="utf-8")
    print(json.dumps(summary(runs), indent=1))


if __name__ == "__main__":
    main()
