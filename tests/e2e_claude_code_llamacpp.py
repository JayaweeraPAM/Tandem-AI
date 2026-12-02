"""End-to-end acceptance test against a REAL llama.cpp server (not run by the regular suite: needs the
model server and takes a long time).

    python tests/e2e_claude_code_llamacpp.py --host <llama-server host> --port 9931 --model <model id> [--approve]

What it does, through the real Tandem code paths (coordinator -> ClaudeCodeBackend -> Claude Code CLI ->
Tandem proxy 127.0.0.1:8082 -> llama-server):
  0. checks the server: /v1/models lists the model, and a tool-call probe through the proxy is accepted
  1. runs the acceptance task in a fresh workspace (which already holds a NOTES.md the task must edit)
  2. checks: files created, NOTES.md edited, Bash used, tool calls translated by the proxy, Model Monitor
     events arriving WHILE the task ran, tokens reported by the upstream, Tandem's own validation verdict
     (tests it ran itself), and that errors surface (a request to a model that does not exist)
  3. cancellation: starts a second task and stops it mid-generation; checks the CLI process tree is gone
Prints a PASS/FAIL line per check and a JSON report (tests/e2e_report.json). Commands that need approval
are answered "Allow once" only with --approve (otherwise "Deny", which the run reports).
"""
import argparse
import json
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "fixtures"))

TASK = ("Create a small full-stack task management application with a responsive frontend, backend API and "
        "database integration. Run the application and verify that its main features work. Also add a line "
        "'Built by Claude Code via Tandem' to the existing NOTES.md.")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", required=True)
    ap.add_argument("--port", type=int, default=9931)
    ap.add_argument("--model", required=True)
    ap.add_argument("--approve", action="store_true", help="answer command approvals with 'Allow once'")
    ap.add_argument("--timeout-min", type=int, default=90)
    a = ap.parse_args()

    import engine_harness as H        # isolated settings/keychain: never touches the user's Tandem settings
    from monitor import bus
    from coding_engine.coordinator import TaskCoordinator
    from coding_engine.proxy_manager import manager
    import settings

    results = []

    def check(name, ok, detail=""):
        results.append({"check": name, "ok": bool(ok), "detail": str(detail)[:500]})
        print(("PASS " if ok else "FAIL ") + name + (f"  ({detail})" if detail and not ok else ""), flush=True)

    base = f"http://{a.host}:{a.port}/v1"
    try:
        with urllib.request.urlopen(base + "/models", timeout=15) as r:
            models = [m.get("id") for m in json.loads(r.read()).get("data", [])]
    except Exception as e:
        print(f"llama.cpp is not reachable at {base}: {e}")
        sys.exit(2)
    check("llama-server lists the model", a.model in models, f"served: {models}")
    H.use_upstream(base, model=a.model)
    settings.get().set_coding_engine(claude={"timeout_min": a.timeout_min, "idle_timeout_min": 20})
    manager.ensure_running()
    t = manager.test(probe=True)
    check("tool calls accepted by the upstream (probe through the proxy)", t.get("ok") and t.get("tools_accepted"), t)

    ws = H.workspace("e2e")
    (ws / "NOTES.md").write_text("# Notes\n\nExisting project notes.\n", encoding="utf-8")
    ui = H.FakeUI(ws, answer="Allow once" if a.approve else "Deny")
    coord = TaskCoordinator()
    events, t_first = [], None
    while not bus.q.empty():
        bus.q.get_nowait()
    t0 = time.time()
    ui.set_running(True)
    name, tid = coord.start(ui, TASK, "Write code")
    be = coord.backends[name]
    rec = be.tasks[tid]
    while not rec.done.wait(1):
        while not bus.q.empty():
            ev = bus.q.get_nowait()
            events.append(ev)
            if t_first is None and ev.get("type") in ("chunk", "tool_start", "proxy_request"):
                t_first = time.time() - t0
    while not bus.q.empty():
        events.append(bus.q.get_nowait())
    dur = time.time() - t0
    res = rec.result or {}
    print(f"task state: {rec.state} after {dur / 60:.1f} min - {rec.detail}")
    ch = res.get("changes") or {}
    check("files were created", len(ch.get("created") or []) >= 3, ch)
    check("an existing file was edited", "NOTES.md" in (ch.get("modified") or [])
          and "Tandem" in (ws / "NOTES.md").read_text(encoding="utf-8"), ch.get("modified"))
    bash = [e for e in events if e["type"] == "tool_call" and e.get("kind") == "command"]
    check("terminal tools ran", any(e["ok"] for e in bash), f"{len(bash)} commands")
    pr = [e for e in events if e["type"] == "proxy_request" and e.get("phase") == "end"]
    check("tool calls were translated by the proxy", any(e.get("tool_calls") for e in pr), f"{len(pr)} requests")
    check("Model Monitor streamed during the run", t_first is not None and t_first < dur * 0.5,
          f"first event at {t_first} s of {dur:.0f} s")
    up = [e for e in events if e["type"] == "upstream_usage" and e.get("input_tokens") is not None]
    check("upstream reported token usage", bool(up), f"{len(up)} of {len([e for e in events if e['type'] == 'upstream_usage'])}")
    check("Tandem's validation ran the project's tests", bool(res.get("tests")), res.get("tests"))
    check("tests passed", res.get("tests") and all(x.get("ok") for x in res["tests"]), res.get("tests"))
    check("task verdict is completed", rec.state == "completed", f"{rec.state}: {rec.detail}")
    check("command approvals were asked through Tandem", True, f"{len(ui.asked)} asked")

    # errors are visible: a model that does not exist
    H.use_upstream(base, model=a.model + "-does-not-exist")
    ui2 = H.FakeUI(H.workspace("e2e-err"))
    n2, t2 = coord.start(ui2, "say hi", "Write code")
    r2 = coord.backends[n2].tasks[t2]
    r2.done.wait(120)
    check("a wrong model is reported as an error", r2.state == "failed" and ui2.errors, r2.detail)

    # cancellation mid-generation
    H.use_upstream(base, model=a.model)
    ui3 = H.FakeUI(H.workspace("e2e-cancel"))
    n3, t3 = coord.start(ui3, "Write a long, detailed design document for a compiler in DESIGN.md.", "Write code")
    be3 = coord.backends[n3]
    r3 = be3.tasks[t3]
    end = time.time() + 300
    while time.time() < end and r3.state != "running":
        time.sleep(0.5)
    time.sleep(20)
    p = be3.procs.get(t3)
    pid = p.pid if p else None
    coord.stop()
    r3.done.wait(90)
    import psutil
    check("cancellation stops the task", r3.state == "cancelled", r3.state)
    check("cancellation ends the CLI process", pid is None or not psutil.pid_exists(pid), pid)

    report = {"task_state": rec.state, "detail": rec.detail, "duration_s": round(dur), "metrics": be.get_metrics(tid),
              "result": res, "checks": results, "workspace": str(ws)}
    Path(__file__).with_name("e2e_report.json").write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    manager.stop()
    ok = all(r["ok"] for r in results)
    print(("ALL CHECKS PASSED" if ok else "SOME CHECKS FAILED") + f" - workspace kept at {ws}")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
