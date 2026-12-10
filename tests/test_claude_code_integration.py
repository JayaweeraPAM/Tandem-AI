"""Local Coding Engine, integrated: the real installed Claude Code CLI, the real proxy process on
127.0.0.1:8082 and a scripted OpenAI-compatible upstream (a stand-in for llama-server, so this runs without
a GPU). The end-to-end acceptance test against the real llama.cpp server is tests/e2e_claude_code_llamacpp.py.

Covers: backend selection; the built-in agent path unchanged; a Claude Code task creating files, editing an
existing file, running a command; Model Monitor events from all three sources; tokens counted once;
workspace escape refused; approval denied; Tandem running the project's tests; cancellation (process tree
and upstream generation stop); preflight errors; session resume; a CLI crash reported, not retried.

Run: python tests/test_claude_code_integration.py
"""
import os
import re
import socket
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "fixtures"))
import engine_harness as H  # noqa: E402

from mock_openai_upstream import MockUpstream  # noqa: E402
from monitor import bus  # noqa: E402

from coding_engine import cli as cc_cli  # noqa: E402
from coding_engine.coordinator import TaskCoordinator  # noqa: E402
from coding_engine.proxy_manager import manager  # noqa: E402

UP = MockUpstream().start()
import settings as _settings  # noqa: E402
_settings.get().set_coding_engine(claude={"planner_spec": False, "fix_rounds": 0})
WAIT = 240


def drain():
    out = []
    while True:
        try:
            out.append(bus.q.get_nowait())
        except Exception:
            return out


def run_task(goal, ws, mode="normal", ui=None, goal_type="Write code", coord=None):
    UP.set_mode(mode)
    H.use_upstream(UP.base_url)
    ui = ui or H.FakeUI(ws)
    coord = coord or TaskCoordinator()
    drain()
    ui.set_running(True)
    name, tid = coord.start(ui, goal, goal_type)
    be = coord.backends[name]
    rec = be.tasks[tid]
    assert rec.done.wait(WAIT), f"task did not finish: {rec.state} {rec.detail}"
    time.sleep(0.3)
    return coord, be, rec, ui, drain()


def cli_present():
    return cc_cli.detect()["ok"]


def port_free():
    s = socket.socket()
    try:
        return s.connect_ex(("127.0.0.1", 8082)) != 0 or manager.health()["state"] == "running"
    finally:
        s.close()


# ── backend selection / built-in agent ──────────────────────────────────────────────────────────────
def test_backend_selection_and_builtin_path_unchanged():
    import agent_core
    import settings
    settings.get().set_coding_engine(backend="builtin")
    coord = TaskCoordinator()
    assert coord.selected() == "builtin"
    calls = []
    real = agent_core.start_planning_thread
    agent_core.start_planning_thread = lambda ui, goal, gt, hints: calls.append((goal, gt, hints))
    try:
        ui = H.FakeUI(H.workspace("builtin"))
        ui.running = True
        name, tid = coord.start(ui, "make a page", "Web Design", "dark theme")
        assert name == "builtin" and calls == [("make a page", "Web Design", "dark theme")]
        be = coord.backends["builtin"]
        assert be.get_status(tid)["state"] == "running"
        coord.stop()
        assert ui._stop_requested                                  # the existing stop flag
        ui.running = False
        assert be.tasks[tid].done.wait(5) and be.get_status(tid)["state"] == "cancelled"
    finally:
        agent_core.start_planning_thread = real
    settings.get().set_coding_engine(backend="claude_code")
    assert TaskCoordinator().selected() == "claude_code"


# ── Claude Code tasks ───────────────────────────────────────────────────────────────────────────────
def test_task_creates_files_streams_events_counts_tokens_once():
    ws = H.workspace("create")
    coord, be, rec, ui, evs = run_task("Create hello.txt", ws)
    assert rec.state == "completed", (rec.state, rec.detail, ui.logs[-5:])
    assert (ws / "hello.txt").read_text() == "hello from the mock model\n"
    assert rec.result["changes"]["created"] == ["hello.txt"]
    types = [e["type"] for e in evs]
    for t in ("cc_session", "call_start", "chunk", "call_end", "tool_start", "tool_call", "cc_permission",
              "proxy_request", "upstream_usage", "cc_result"):
        assert t in types, t
    srcs = {e.get("source") for e in evs}
    assert {"claude_code", "proxy", "upstream"} <= srcs
    names = [e["name"] for e in evs if e["type"] == "tool_call"]
    assert names == ["Write", "Bash"], names
    bash = next(e for e in evs if e["type"] == "tool_call" and e["name"] == "Bash")
    assert bash["ok"] and "mock-bash-ran" in bash["result"] and bash["kind"] == "command"
    ups = [e for e in evs if e["type"] == "upstream_usage"]
    counted = sum((e["input_tokens"] or 0) + (e["output_tokens"] or 0) for e in ups)
    assert counted > 0 and bus.tokens_by_role.get("coder", 0) >= counted
    cli_ends = [e for e in evs if e["type"] == "call_end"]
    assert cli_ends and all(e["counted"] is False for e in cli_ends)   # CLI-relayed usage not counted again
    m = be.get_metrics(rec.spec.task_id)
    assert m["upstream_tokens"]["input"] + m["upstream_tokens"]["output"] == counted
    assert m["tool_calls"] == {"Write": 1, "Bash": 1} and m["exit_code"] == 0
    assert any(c[0].endswith("hello.txt") and c[1] is None for c in ui.changes)   # in the diff view
    # the Agent view timeline: a step + result per tool call, the model's text, Tandem's verdict last
    kinds = [x[0] for x in ui.timeline]
    assert kinds.count("step") == 2 and kinds.count("result") == 2, kinds
    streamed = "".join(x[2] for x in ui.timeline if x[0] == "stream" and x[1] == 1)
    assert streamed == "I'll create the file." and ("stream_end", 1) in ui.timeline     # live, then closed
    assert kinds.index("stream") < kinds.index("step")
    # the activity card's phases, in order of the run
    seq = [p for i, p in enumerate(ui.activity) if i == 0 or ui.activity[i - 1] != p]
    for a_, b_ in (("starting", "thinking"), ("thinking", "writing"), ("writing", "coding"), ("coding", "running"),
                   ("running", "validating")):
        assert seq.index(a_) < seq.index(b_), seq
    assert kinds[-1] == "engine_result" and ui.timeline[-1][1]["verdict"] == "completed"
    assert "Write" in ui.timeline[kinds.index("step")][3]
    # model mapping: every upstream request used the configured model
    assert {r["body"]["model"] for r in UP.requests} == {"mock-coder"}
    # the CLI got Tandem's proxy token and the upstream never saw it
    assert all("tandem-" not in str(r.get("auth")) for r in UP.requests)
    return coord, rec, ws


def test_edit_existing_file_and_resume_session():
    ws = H.workspace("edit")
    (ws / "app.py").write_text("VALUE = 'old'\n", encoding="utf-8")
    coord, be, rec, ui, evs = run_task("Change VALUE to 'new' in app.py", ws, mode="edit")
    assert rec.state == "completed", (rec.state, rec.detail)
    assert (ws / "app.py").read_text() == "VALUE = 'new'\n"
    assert rec.result["changes"]["modified"] == ["app.py"]
    ch = [c for c in ui.changes if c[0].endswith("app.py")]
    assert ch and ch[0][1] == "VALUE = 'old'\n" and ch[0][2] == "VALUE = 'new'\n"   # before/after for the diff
    kinds = [e.get("kind") for e in evs if e["type"] == "tool_call"]
    assert kinds == ["file_read", "file_edit"], kinds
    # resume the same session
    sid = rec.session_id
    n_before = len(UP.requests)
    UP.set_mode("normal")
    ui.set_running(True)
    coord.resume(ui, "Now also create hello.txt")
    name, tid2 = coord.current
    rec2 = be.tasks[tid2]
    assert rec2.done.wait(WAIT)
    assert rec2.session_id == sid and rec2.state in ("completed", "completed_with_issues"), (rec2.state, rec2.detail)
    hist = [r for r in UP.requests[n_before:] if r["body"].get("tools")]
    assert hist and any("app.py" in str(m.get("content")) for m in hist[0]["body"]["messages"]), \
        "the resumed session did not carry the earlier conversation"


def test_workspace_escape_is_refused():
    ws = H.workspace("escape")
    outside = H.TMP / "outside-target.txt"
    UP.httpd.outside = str(outside)
    coord, be, rec, ui, evs = run_task("write outside", ws, mode="escape")
    assert not outside.exists(), "a file was written outside the workspace"
    denied = [e for e in evs if e["type"] == "cc_permission" and e["decision"] == "deny"]
    assert denied and "outside the project workspace" in denied[0]["reason"]
    tc = [e for e in evs if e["type"] == "tool_call" and e["name"] == "Write"]
    assert tc and not tc[0]["ok"]
    assert rec.state == "completed_with_issues" and "no file in the workspace changed" in rec.detail


def test_destructive_command_needs_approval():
    ws = H.workspace("rmrf")
    (ws / "build").mkdir()
    (ws / "build" / "keep.txt").write_text("x")
    import settings
    settings.get().set_ui(run_mode="review")
    ui = H.FakeUI(ws, answer="Deny")
    coord, be, rec, ui, evs = run_task("clean up", ws, mode="rmrf", ui=ui)
    assert ui.asked and ui.asked[0][0] == "Allow this command?" and "rm -rf build" in ui.asked[0][1]
    assert (ws / "build" / "keep.txt").exists()
    tc = [e for e in evs if e["type"] == "tool_call" and e["name"] == "Bash"]
    assert tc and not tc[0]["ok"]


TEST_HELLO = "def test_content():\n    assert open('hello.txt').read().strip() == 'fixed'\n"


def test_fix_round_sends_findings_back_and_reverifies():
    import settings
    ws = H.workspace("fixround")
    (ws / "test_hello.py").write_text(TEST_HELLO)
    settings.get().set_coding_engine(claude={"fix_rounds": 2})
    coord, be, rec, ui, evs = run_task("Create hello.txt", ws)
    # round 1 wrote the wrong content -> pytest failed -> Tandem resumed the session with the failure -> fixed
    assert rec.state == "completed", (rec.state, rec.detail)
    assert (ws / "hello.txt").read_text().strip() == "fixed"
    assert rec.metrics["fix_rounds"] == [{"round": 1, "issues": 1}]
    fix_req = [r for r in UP.requests if "Tandem checked your work" in str(r["body"].get("messages"))]
    assert fix_req and "test_content" in str(fix_req[0]["body"]["messages"])       # the failure output went back
    assert any(x[0] == "note" and "sending them back" in x[1] for x in ui.timeline)
    assert "fixing" in ui.activity
    settings.get().set_coding_engine(claude={"fix_rounds": 0})                      # 0 = report only
    ws2 = H.workspace("fixround-off")
    (ws2 / "test_hello.py").write_text(TEST_HELLO)
    coord, be, rec2, ui2, evs2 = run_task("Create hello.txt", ws2)
    assert rec2.state == "completed_with_issues" and "fix_rounds" not in rec2.metrics
    settings.get().set_coding_engine(claude={"fix_rounds": 2})


def test_made_up_images_are_replaced_after_the_build():
    """The model wrote a 404 photo id, a placeholder service and a missing file: Tandem swaps each for a
    licensed photo found from its alt text (fake provider and status check: no network in tests)."""
    import images
    from coding_engine import image_fix
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from test_image_fix import FakeProvider
    prov = FakeProvider()
    real_enabled, real_status = images.enabled_providers, image_fix._http_status
    images.enabled_providers = lambda *a, **k: [prov]
    image_fix._http_status = lambda u: 404 if "deadbeef" in u else 200
    try:
        ws = H.workspace("badimg")
        coord, be, rec, ui, evs = run_task("Build a travel page", ws, mode="badimg", goal_type="Web Design")
    finally:
        images.enabled_providers, image_fix._http_status = real_enabled, real_status
    html = (ws / "index.html").read_text(encoding="utf-8")
    assert "deadbeef" not in html and "placeholder" not in html and "images/banff.jpg" not in html, html
    srcs = re.findall(r'src="([^"]+)"', html)
    assert len(srcs) == 3 and all((ws / s).is_file() for s in srcs), srcs
    assert rec.metrics.get("images_repaired") == 3
    assert any(q.startswith("Santorini Greece") for q in prov.queries), prov.queries
    assert any(x[0] == "note" and "broken image link" in x[1] for x in ui.timeline)
    assert any(str(ws / "index.html") == c[0] for c in ui.changes), ui.changes
    v = [e for e in evs if e["type"] == "validation" and e.get("check") == "image links"]
    assert v and v[0]["ok"]


def test_web_design_must_load_the_uiux_skill_and_gets_a_review_round():
    """A Web Design task: the first index.html write (before the skill) is refused, the Skill call unlocks it, and
    after the build Tandem measures the page in a browser and sends what it found in one round."""
    ws = H.workspace("skillgate")
    UP.requests.clear()
    coord, be, rec, ui, evs = run_task("Build a cafe landing page", ws, mode="skillgate", goal_type="Web Design")
    assert rec.state in ("completed", "completed_with_issues"), (rec.state, rec.detail)
    assert "<h1>Cafe</h1>" in (ws / "index.html").read_text(encoding="utf-8")
    sent = " ".join(str(r["body"].get("messages")) for r in UP.requests)
    assert "load the ui-ux-pro-max design skill before writing UI files" in sent       # the refusal reached it
    assert "Step 0 (required" in sent
    # the browser check measured the page (an accidental sideways scroller) and sent ONE evidence round
    assert "Tandem opened your page in a real browser" in sent and "scrolls sideways" in sent
    assert rec.metrics.get("uiux_skill") == "loaded" and rec.metrics.get("uiux_review") is True
    assert any(x[0] == "note" and "load the ui-ux-pro-max skill" in x[1] for x in ui.timeline), ui.timeline
    assert "fix_rounds" not in rec.metrics                                             # not an issue round


def test_auto_run_allows_commands_without_asking():
    import settings
    ws = H.workspace("auto")
    (ws / "build").mkdir()
    (ws / "build" / "old.txt").write_text("x")
    settings.get().set_ui(run_mode="auto")
    try:
        ui = H.FakeUI(ws, answer="Deny")                       # would refuse if it were asked
        coord, be, rec, ui, evs = run_task("clean up", ws, mode="rmrf", ui=ui)
    finally:
        settings.get().set_ui(run_mode="review")
    assert ui.asked == [], ui.asked
    tc = [e for e in evs if e["type"] == "tool_call" and e["name"] == "Bash"]
    assert tc and tc[0]["ok"] and not (ws / "build").exists()


def test_tandem_runs_the_projects_tests():
    ws = H.workspace("tests")
    (ws / "test_sample.py").write_text("def test_ok():\n    assert 1 + 1 == 2\n")
    coord, be, rec, ui, evs = run_task("Create hello.txt", ws)
    assert rec.state == "completed", (rec.state, rec.detail)
    assert rec.result["tests"] and rec.result["tests"][0]["label"] == "pytest" and rec.result["tests"][0]["ok"]
    assert any(e["type"] == "validation" and e["ok"] for e in evs)
    ws2 = H.workspace("tests-fail")
    (ws2 / "test_sample.py").write_text("def test_bad():\n    assert 1 + 1 == 3\n")
    coord, be, rec2, ui2, evs2 = run_task("Create hello.txt", ws2)
    # the CLI said success, the tests disagree: NOT completed
    assert rec2.state == "completed_with_issues", rec2.state
    assert any("pytest" in i and "failed" in i for i in rec2.result["issues"])
    assert (ws2 / ".tandem" / "quality.json").is_file()


def test_cancellation_stops_process_tree_and_upstream():
    import psutil
    ws = H.workspace("cancel")
    UP.set_mode("drip")
    UP.httpd.client_gone = False
    H.use_upstream(UP.base_url)
    ui = H.FakeUI(ws)
    coord = TaskCoordinator()
    drain()
    name, tid = coord.start(ui, "write a long essay", "Write code")
    be = coord.backends[name]
    rec = be.tasks[tid]
    deadline = time.time() + 120
    while time.time() < deadline and not any(r["body"].get("stream") and r["body"].get("tools")
                                             for r in UP.requests[-3:]):
        time.sleep(0.3)
    time.sleep(2)                                                 # the model is mid-generation now
    proc = be.procs.get(tid)
    assert proc is not None and proc.alive()
    pid = proc.pid
    t0 = time.time()
    coord.stop()
    assert rec.done.wait(60), rec.state
    assert rec.state == "cancelled", (rec.state, rec.detail)
    assert time.time() - t0 < 30
    assert not psutil.pid_exists(pid) or psutil.Process(pid).status() == psutil.STATUS_ZOMBIE
    end = time.time() + 10
    while time.time() < end and not UP.httpd.client_gone:
        time.sleep(0.2)
    assert UP.httpd.client_gone, "the upstream kept generating after the cancel"
    UP.set_mode("normal")


def test_planner_runs_before_the_upstream_is_checked():
    """A goal goes to the Planner first. With the coder's upstream down, the Planner still runs (and is shown),
    then the task fails on the upstream: the Planner is never skipped by an upstream error."""
    import agent_core
    import settings
    ws = H.workspace("planner_first")
    order = []

    class Plan:
        steps, reasoning = [], "r"

    def fake_generate_plan(ui, goal, goal_type, hints, model=""):
        order.append("planner")
        return Plan(), None

    real = (agent_core.generate_plan, agent_core.call_planner)
    agent_core.generate_plan = fake_generate_plan
    agent_core.call_planner = lambda ui, prompt: {"response": "WIREFRAME:" + chr(10) + "```" + chr(10) + "+--+" + chr(10) + "```" + chr(10) + "ACCEPTANCE:" + chr(10) + "- ok"}
    settings.get().set_coding_engine(backend="claude_code", claude={"planner_spec": True},
                                     upstream={"provider": "llamacpp", "host": "127.0.0.1", "port": 1, "path": "/v1",
                                               "model": "mock-coder"})
    settings.get().set_ui(run_mode="auto")
    coord = TaskCoordinator()
    ui = H.FakeUI(ws)
    try:
        name, tid = coord.start(ui, "hi", "Write code")
        rec = coord.backends[name].tasks[tid]
        assert rec.done.wait(60)
    finally:
        agent_core.generate_plan, agent_core.call_planner = real
        settings.get().set_coding_engine(claude={"planner_spec": False})
        H.use_upstream(UP.base_url)                      # later tests need the working mock upstream back
    assert order == ["planner"], order
    assert rec.state == "failed" and rec.result["error_kind"] == "upstream_unreachable", rec.result


def test_preflight_errors_are_specific():
    import settings
    ws = H.workspace("pre")
    coord = TaskCoordinator()

    def fail_with(expect_kind, setup):
        setup()
        ui = H.FakeUI(ws)
        name, tid = coord.start(ui, "x", "Write code")
        rec = coord.backends[name].tasks[tid]
        assert rec.done.wait(60)
        assert rec.state == "failed" and rec.result["error_kind"] == expect_kind, (expect_kind, rec.result)
        assert ui.errors and ui.errors[0]["error_card"]["kind"] == expect_kind
        return rec.result["message"]

    msg = fail_with("upstream_unreachable", lambda: settings.get().set_coding_engine(
        backend="claude_code", upstream={"provider": "llamacpp", "host": "127.0.0.1", "port": 1, "path": "/v1",
                                         "model": "mock-coder"}))
    assert "127.0.0.1:1" in msg
    msg = fail_with("model_not_found", lambda: H.use_upstream(UP.base_url, model="no-such-model"))
    assert "no-such-model" in msg
    msg = fail_with("upstream_config", lambda: H.use_upstream(UP.base_url, model=""))
    real_find = cc_cli.find_executable
    cc_cli.find_executable = lambda: None
    cc_cli._cache.clear()
    try:
        msg = fail_with("not_installed", lambda: H.use_upstream(UP.base_url))
        assert "not installed" in msg
    finally:
        cc_cli.find_executable = real_find
        cc_cli._cache.clear()
    ui = H.FakeUI(Path.home())
    name, tid = coord.start(ui, "x", "Write code")
    rec = coord.backends[name].tasks[tid]
    assert rec.done.wait(30) and rec.result["error_kind"] == "workspace", rec.result


def test_cli_crash_is_reported_not_retried():
    ws = H.workspace("crash")
    wrapper = H.TMP / "fake_claude.cmd"
    wrapper.write_text(f'@echo off\r\n"{sys.executable}" "{Path(__file__).parent / "fixtures" / "fake_claude.py"}" %*\r\n')
    os.environ["TANDEM_CLAUDE_EXE"] = str(wrapper)
    cc_cli._cache.clear()
    try:
        H.use_upstream(UP.base_url)
        coord, be, rec, ui, evs = run_task("x", ws)
        assert rec.state == "failed", rec.state
        assert "without reporting a result" in rec.detail
        errs = [e for e in evs if e["type"] == "error" and e["kind"] == "cli_crash"]
        assert errs and "code 3" in errs[0]["message"] and "simulated crash" in errs[0]["message"]
        assert any(e["type"] == "cc_malformed" for e in evs)          # the half-written event, reported
        assert len([t for t in be.tasks.values() if t.spec.workspace == str(ws)]) == 1   # no silent restart
    finally:
        os.environ.pop("TANDEM_CLAUDE_EXE", None)
        cc_cli._cache.clear()


def test_duplicate_task_in_workspace_is_refused():
    from coding_engine.base import BackendError, TaskSpec
    ws = H.workspace("dup")
    UP.set_mode("drip")
    H.use_upstream(UP.base_url)
    be = TaskCoordinator().backends["claude_code"]
    ui = H.FakeUI(ws)
    tid = be.start_task(TaskSpec(goal="x", workspace=str(ws), ui=ui))
    try:
        be.start_task(TaskSpec(goal="y", workspace=str(ws), ui=ui))
        raise AssertionError("a second task started in the same workspace")
    except BackendError as e:
        assert e.kind == "duplicate"
    be.stop_task(tid)
    assert be.tasks[tid].done.wait(90)
    UP.set_mode("normal")


def test_planner_build_spec_reaches_claude_code():
    """The Planner analyses first: wireframe, files, exact fonts / colour tokens / copy go to Claude Code."""
    import agent_core
    import design_brief
    import settings
    from plan import Plan, Step
    ws = H.workspace("spec")
    plan = Plan([Step("s1", "Page skeleton", "Write the HTML for the to-do app", ["index.html"]),
                 Step("s2", "Styles", "Write the stylesheet from the tokens", ["style.css"]),
                 Step("s3", "Behaviour", "Add, complete, delete; localStorage", ["app.js"])],
                reasoning="A static three-file to-do app; no build step.")
    calls = []

    def fake_generate_plan(ui, goal, goal_type, hints, model=""):
        calls.append("plan")
        ui.design_ctx = {"visual": True}
        ui.design_brief, ui.image_needs, notes = design_brief.validate(
            {"palette": {"bg": "#0f172a", "accent": "#22d3ee"}, "fonts": {"display": "Sora", "body": "Inter"}}, [])
        ui.image_result = None
        import handoff
        ui.file_map, _ = handoff.validate_file_map(
            [{"path": "index.html", "role": "the app page", "links_to": ["style.css", "app.js"],
              "provides": ["#tasks", "#add"]},
             {"path": "app.js", "role": "task behaviour", "provides": ["addTask"], "uses": ["#tasks"]}], plan)
        ui.ui_brief, _ = handoff.validate_ui_brief(
            {"user_need": "Capture small tasks and tick them off fast.", "primary_action": "add a task",
             "sections": [{"id": "tasks", "class": "task-list", "purpose": "the list"}],
             "interactions": [{"trigger": "submit form#add", "result": "task appears at the top"}]})
        ui.site_content = {"site_name": "Tickd", "tagline": "Small lists, done.",
                           "items": [{"id": "desk", "title": "Tidy desk", "location": "Home office",
                                      "image": "https://images.unsplash.com/photo-1234567890123-made0up00000"}]}
        return plan, {"analysis": plan.reasoning}

    def fake_call_planner(ui, prompt):
        calls.append("wireframe")
        assert "Write the HTML for the to-do app" in prompt               # the plan is in the wireframe prompt
        assert "#tasks .task-list" in prompt                               # the decided section ids too
        wire = "\n".join([
            "WIREFRAME:", "```",
            "+------ header.app-header ------+",
            "| Tickd        [theme] |",
            "+-------------------------------+",
            "| form#add  [ input ][ Add ] |",
            "| ul#tasks  li.task  [x] text [del] |",
            "+-------------------------------+",
            "```",
            "ACCEPTANCE:",
            "- Adding a task shows it in the list",
            "- Tasks survive a reload", ""])
        return {"response": wire}

    import images
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from test_image_fix import FakeProvider
    real_enabled = images.enabled_providers
    images.enabled_providers = lambda *a, **k: [FakeProvider()]          # no network: generated photos
    real = (agent_core.generate_plan, agent_core.call_planner)
    agent_core.generate_plan, agent_core.call_planner = fake_generate_plan, fake_call_planner
    settings.get().set_coding_engine(claude={"planner_spec": True})
    settings.get().set_ui(run_mode="review")
    ui = H.FakeUI(ws, answer="Build it")
    ui.timeline_specs = []
    ui.engine_spec = lambda sp: ui.timeline_specs.append(sp)
    try:
        n_before = len(UP.requests)
        coord, be, rec, ui, evs = run_task("A to-do list page", ws, ui=ui, goal_type="Web Design")
    finally:
        agent_core.generate_plan, agent_core.call_planner = real
        images.enabled_providers = real_enabled
        settings.get().set_coding_engine(claude={"planner_spec": False})
        settings.get().set_ui(run_mode="auto")
    assert calls == ["plan", "wireframe"], calls
    assert ui.asked and ui.asked[0][0] == "Build from this spec?"           # review mode: approve first
    sp = ui.timeline_specs[0]
    assert sp["plan_steps"] == 3 and sp["files"] == ["index.html", "style.css", "app.js"]
    assert "ul#tasks" in sp["wireframe"] and sp["fonts"] == {"display": "Sora", "body": "Inter"}
    md = (ws / ".tandem" / "spec.md").read_text(encoding="utf-8")
    for must in ("ul#tasks", "fonts.googleapis.com/css2?family=Sora", "--accent: #22d3ee", "Tickd",
                 "Tasks survive a reload", "`style.css`", "## File structure and links", "addTask",
                 "## What the user needs (UI brief)", "Capture small tasks", "task appears at the top"):
        assert must in md, must
    # Claude Code received the spec in its task (first upstream request with tools carries the user message)
    first = next(r for r in UP.requests[n_before:] if r["body"].get("tools"))
    user_text = " ".join(str(m.get("content")) for m in first["body"]["messages"] if m["role"] == "user")
    assert "Follow it exactly" in user_text and "ul#tasks" in user_text and "#22d3ee" in user_text
    assert rec.metrics["spec"]["plan_steps"] == 3
    # no image needs from the Planner: a hero and one photo per content item were fetched, and the invented URL
    # in the content was replaced by the downloaded file
    assert sp["images"] == 2 and "made0up" not in md and '"image": "images/desk-' in md, md[-1500:]
    assert (ws / "images").is_dir() and any((ws / "images").glob("desk-*.jpg"))
    # declining the spec cancels before Claude Code starts
    agent_core.generate_plan, agent_core.call_planner = fake_generate_plan, fake_call_planner
    settings.get().set_coding_engine(claude={"planner_spec": True})
    settings.get().set_ui(run_mode="review")
    try:
        n_req = len(UP.requests)
        _, _, rec2, _, _ = run_task("A to-do list page", H.workspace("spec-no"), ui=H.FakeUI(ws, answer="Cancel"),
                                    goal_type="Web Design")
    finally:
        agent_core.generate_plan, agent_core.call_planner = real
        settings.get().set_coding_engine(claude={"planner_spec": False})
        settings.get().set_ui(run_mode="auto")
    assert rec2.state == "cancelled" and len(UP.requests) == n_req


def test_planner_failure_does_not_block_the_task():
    import settings
    ws = H.workspace("spec-fail")
    settings.get().set_coding_engine(claude={"planner_spec": True})
    settings.get().set_role("planner", provider="openai_compat", model="nope")   # nothing listens there
    try:
        coord, be, rec, ui, evs = run_task("Create hello.txt", ws)
    finally:
        settings.get().set_coding_engine(claude={"planner_spec": False})
    assert rec.state == "completed", (rec.state, rec.detail)
    assert any("No build spec" in l for _, l in ui.logs)


if __name__ == "__main__":
    if not cli_present():
        print("SKIPPED: Claude Code CLI is not installed:", cc_cli.detect()["message"])
        sys.exit(0)
    if not port_free():
        print("SKIPPED: 127.0.0.1:8082 is used by another program")
        sys.exit(0)
    try:
        for name, fn in list(globals().items()):
            if name.startswith("test_") and callable(fn):
                t0 = time.time()
                fn()
                print(f"ok {name} ({time.time() - t0:.1f} s)", flush=True)
        print("claude code integration tests passed")
    finally:
        manager.stop()
        UP.stop()
