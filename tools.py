import os
import json
import re
import subprocess
from pathlib import Path
from browser import browser_action
from memory import record_file_created

DEFAULT_TIMEOUT = 180          # seconds
LONG_TIMEOUT = 900             # npm install / builds are slow on a cold cache
MAX_OUTPUT_CHARS = 8000

# Commands that never return on their own -- they used to burn the whole
# timeout and stall the run.
BLOCKING_PATTERNS = [
    r"\bnpm\s+(run\s+)?(dev|start|serve|preview)\b",
    r"\b(yarn|pnpm|bun)\s+(dev|start|serve|preview)\b",
    r"\bvite\b(?!\s+build)",
    r"\bnext\s+dev\b",
    r"\b(http-server|live-server|serve)\b",
    r"python\s+-m\s+http\.server",
]

# Scaffolders that stop on an interactive prompt when run non-interactively.
INTERACTIVE_PATTERNS = [
    r"\bnpm\s+(create|init)\b",
    r"\b(yarn|pnpm|bun)\s+create\b",
    r"\bnpx\s+create-",
]

LONG_PATTERNS = [
    r"\bnpm\s+(install|i|ci|update)\b",
    r"\b(yarn|pnpm|bun)\s+(install|add)\b",
    r"\bnpm\s+run\s+build\b",
    r"\b(yarn|pnpm|bun)\s+build\b",
    r"\bvite\s+build\b",
    r"\bpip\s+install\b",
]


def parse_tool_call(tool_json: str) -> dict:
    try:
        data = json.loads(tool_json, strict=False)      # strict=False: raw newlines inside strings
        if isinstance(data, dict):
            return data
    except (json.JSONDecodeError, TypeError):
        pass

    # Fallback: models often emit almost-JSON with unescaped newlines/quotes.
    data = {}
    keys = ["tool", "path", "filepath", "file", "content", "code", "text",
            "command", "cmd", "message", "msg", "action", "url_or_path", "selector"]
    for key in keys:
        # key may be written `"key":"v"` or, by small models, `"key="v"`
        match = re.search(rf'"{key}"?\s*[:=]\s*"(.*?)"(?=\s*,\s*"[a-zA-Z0-9_]+"?\s*[:=]|\s*}})',
                          tool_json or "", re.DOTALL)
        if match:
            val = match.group(1)
            val = val.replace('\\"', '"').replace('\\n', '\n').replace('\\t', '\t')
            data[key] = val
    return data


def _truncate(text: str, limit: int = MAX_OUTPUT_CHARS) -> str:
    if len(text) > limit:
        head = text[: limit // 2]
        tail = text[-(limit // 2):]
        return f"{head}\n... [output truncated] ...\n{tail}"
    return text


def _matches(patterns, command: str) -> bool:
    return any(re.search(p, command, re.IGNORECASE) for p in patterns)


NPM_INSTALL_RE = re.compile(r"\bnpm\s+(install|i|ci)\b", re.IGNORECASE)


def _normalize(cmd: str) -> str:
    """Quieter, faster npm: the audit/funding passes add minutes and noise."""
    if NPM_INSTALL_RE.search(cmd):
        for flag in ("--no-audit", "--no-fund"):
            if flag not in cmd:
                cmd = f"{cmd} {flag}"
    return cmd


def _verify_state(ui_delegate) -> dict:
    state = getattr(ui_delegate, "verify_state", None)
    if not isinstance(state, dict):
        state = {"ok": False, "rejections": 0, "errors": [], "built": False}
        ui_delegate.verify_state = state
    return state


def execute_tool(tool_json: str, ui_delegate) -> str:
    """Run one tool call, then the PostToolUse hooks (their feedback is appended for the model)."""
    result = _execute_tool(tool_json, ui_delegate)
    try:
        data = parse_tool_call(tool_json) or {}
        tool = data.get("tool")
        if tool in GATED and not str(result).startswith(("Refused to run", "JSON parse error")):
            import hooks
            out = hooks.fire("PostToolUse", ui_delegate.current_workspace_path,
                             {"tool": tool, "tool_input": {k: v for k, v in data.items() if k != "content"},
                              "tool_result": str(result)[:4000]},
                             ask=getattr(ui_delegate, "ask_user", None),
                             log=lambda m: ui_delegate.log_terminal(m, tag="info"))
            if out.context_text():
                result = f"{result}\n\n[hook feedback] {out.context_text()[:2000]}"
    except Exception as e:                          # hooks never break a tool call
        ui_delegate.log_terminal(f"PostToolUse hooks skipped: {e}", tag="info")
    return result


def _execute_tool(tool_json: str, ui_delegate) -> str:
    try:
        data = parse_tool_call(tool_json)
        if not data:
            msg = f"JSON parse error: Could not extract tool data.\nRaw: {tool_json[:200]}"
            ui_delegate.log_terminal(msg, tag="error")
            return msg

        tool = data.get("tool")
        if tool == "write_file":
            try:                                   # salvaged / cut-off JSON must never reach the disk
                json.loads(tool_json, strict=False)
            except (ValueError, TypeError):
                import write_guard
                return "JSON parse error: " + write_guard.CUT_MSG

        import coder_assist
        for pk in ("path", "filepath", "file"):
            if tool in ("write_file", "read_file") and pk in data and not coder_assist.valid_path(str(data[pk])):
                msg = (f"JSON parse error: {str(data[pk])[:80]!r} is not a valid file path. Reply with exactly "
                       '{"tool":"write_file","path":"src/App.tsx","content":"...complete file..."} '
                       "(valid JSON: every key quoted, a colon after each key).")
                ui_delegate.log_terminal(msg, tag="error")
                return msg

        # Multi-agent runs: an agent may only use the tools its role allows.
        allowed = getattr(ui_delegate, "tools_allowed", None)
        if allowed is not None and tool not in allowed:
            msg = (f"Refused to run {tool}: this agent may only use: {', '.join(allowed)}.")
            ui_delegate.log_terminal(msg, tag="error")
            return msg

        # Normalize the aliases the model tends to invent.
        path = data.get("path") or data.get("filepath") or data.get("file")
        if path:
            data["path"] = path

        content = data.get("content") or data.get("code") or data.get("text")
        if content is not None:
            data["content"] = content

        command = data.get("command") or data.get("cmd")
        if command:
            data["command"] = command

        message = data.get("message") or data.get("msg")
        if message:
            data["message"] = message

        workspace = ui_delegate.current_workspace_path
        if data.get("path") and not os.path.isabs(data["path"]):
            data["path"] = os.path.join(workspace, data["path"])

        ui_delegate.log_tool_call(tool, data.get("path", data.get("command", "")))

        if tool in GATED:                          # one permission engine for every tool (permissions.py)
            refusal = _gate(tool, data, ui_delegate, workspace)
            if refusal:
                ui_delegate.log_terminal(refusal, tag="error")
                return refusal
            import hooks                           # then your own PreToolUse hooks, which can block the call
            pre = hooks.fire("PreToolUse", workspace,
                             {"tool": tool, "tool_input": {k: v for k, v in data.items() if k != "content"},
                              "content_chars": len(str(data.get("content") or ""))},
                             ask=getattr(ui_delegate, "ask_user", None),
                             log=lambda m: ui_delegate.log_terminal(m, tag="info"))
            if pre.blocked:
                msg = f"Refused to run {tool}: a PreToolUse hook blocked it: {pre.reason[:600]}"
                ui_delegate.log_terminal(msg, tag="error")
                return msg

        if tool == "write_file":
            return _write_file(data, ui_delegate, workspace)
        elif tool == "read_file":
            return _read_file(data, ui_delegate)
        elif tool == "edit_file":
            return _edit_file(data, ui_delegate, workspace)
        elif tool in ("glob", "find_files"):
            import agent_tools
            res = agent_tools.glob(workspace, str(data.get("pattern") or data.get("glob") or "*"))
            ui_delegate.log_terminal(res.split("\n")[0], tag="tool")
            return res
        elif tool in ("grep", "search"):
            import agent_tools
            res = agent_tools.grep(workspace, str(data.get("pattern") or data.get("query") or ""),
                                   str(data.get("glob") or data.get("include") or ""),
                                   str(data.get("mode") or "content"), bool(data.get("ignore_case")))
            ui_delegate.log_terminal(res.split("\n")[0], tag="tool")
            return res
        elif tool == "run_command":
            return _run_command(data, ui_delegate, workspace)
        elif tool == "browser_action":
            return _browser(data, ui_delegate, workspace)
        elif tool in ("step_done", "complete"):
            return _step_done(data, ui_delegate)
        elif tool == "add_component":
            return _add_component(data, ui_delegate, getattr(ui_delegate, "component_root", None) or workspace)
        elif tool == "remember" and hasattr(ui_delegate, "remember"):
            return ui_delegate.remember(str(data.get("note") or ""))
        elif tool == "spawn_subtask" and hasattr(ui_delegate, "spawn_subtask"):
            return ui_delegate.spawn_subtask(data)
        elif tool == "contract_change" and hasattr(ui_delegate, "file_contract_change"):
            return ui_delegate.file_contract_change(data)
        else:
            msg = (f"Unknown tool: {tool!r}. Valid tools: write_file, read_file, edit_file, glob, grep, "
                   "run_command, browser_action, add_component, step_done")
            ui_delegate.log_terminal(msg, tag="error")
            return msg

    except Exception as e:
        msg = f"Tool error: {type(e).__name__}: {e}"
        ui_delegate.log_terminal(msg, tag="error")
        return msg


def _missing(ui_delegate, tool: str, field: str) -> str:
    msg = f"Tool '{tool}' is missing required field '{field}'."
    ui_delegate.log_terminal(msg, tag="error")
    return msg


def _write_file(data, ui_delegate, workspace) -> str:
    if not data.get("path"):
        return _missing(ui_delegate, "write_file", "path")
    body = data.get("content") or ""

    # Multi-agent runs: an agent may only write inside the paths it owns.
    owned = getattr(ui_delegate, "owned_paths", None)
    if owned is not None:
        from orchestrator.schemas import owns
        try:
            rel = os.path.relpath(os.path.abspath(data["path"]), os.path.abspath(workspace)).replace(os.sep, "/")
        except ValueError:
            rel = ".."
        excluded = getattr(ui_delegate, "excluded_paths", None) or []
        if not rel.startswith("..") and any(owns([x], rel) for x in excluded):
            msg = (f"Refused to run write_file: '{rel}' belongs to one of your sub-agents. "
                   "Send it a message through your step_done note instead of writing it yourself.")
            ui_delegate.log_terminal(msg, tag="error")
            return msg
        if rel.startswith("..") or not owns(owned, rel):
            msg = (f"Refused to run write_file: '{rel}' is outside the paths you own ({', '.join(owned)}). "
                   "Write only inside your own paths. If another agent's file or a contract must change, "
                   'use {"tool":"contract_change",...} or say so in your step_done message.')
            ui_delegate.log_terminal(msg, tag="error")
            return msg

    ctx = getattr(ui_delegate, "design_ctx", None) or {}
    if ctx.get("use_rb") and "components/reactbits/" in str(data["path"]).replace("\\", "/"):
        msg = ("Refused to run write_file: React Bits components must never be hand-written. "
               'Install them with {"tool":"add_component","ids":["<id>"]} (it copies the real source '
               "into src/components/reactbits/) and import them.")
        ui_delegate.log_terminal(msg, tag="error")
        return msg

    import write_guard
    target = Path(data["path"])
    try:
        rel = os.path.relpath(str(target), str(workspace)).replace(os.sep, "/")
    except ValueError:
        rel = str(target)
    verified_set = getattr(ui_delegate, "verified_files", None) or set()
    step_files = getattr(ui_delegate, "current_step_files", None)
    unlocked = getattr(ui_delegate, "unlocked_files", None) or set()
    if rel in verified_set and step_files is not None and rel not in step_files and rel not in unlocked:
        msg = (f"Refused to run write_file: '{rel}' is already verified and this step does not own it. "
               "Only read_file and step_done are allowed on it now.")
        _guard(ui_delegate, "rejected", rel, msg)
        return msg
    restored = write_guard.restore_if_damaged(workspace, target)
    if restored:
        _guard(ui_delegate, "restored", rel, f"the file was empty; restored {restored} chars from the backup")
    try:                                    # what the file looked like before the agent touched it
        before = target.read_text(encoding="utf-8") if target.is_file() else None
    except (OSError, UnicodeDecodeError):
        before = None
    # an edit APPLIED BY THE ENGINE (SEARCH/REPLACE on the current file) may remove code: the shrink guard is for
    # models replacing a whole file with a stub, not for exact edits
    engine_edit = bool(getattr(ui_delegate, "_engine_edit", False))
    problem = write_guard.check_write(rel, body, before, rel in verified_set and not engine_edit)
    if problem:
        msg = "Refused to run write_file: " + problem
        if before is not None:
            msg += f" (kept the existing {len(before)}-char version)"
        _guard(ui_delegate, "empty" if len((body or "").strip()) < write_guard.MIN_CHARS else "rejected", rel, problem)
        return msg
    write_guard.backup(workspace, target)
    write_guard.atomic_write(target, body)
    record_file_created(workspace, str(target))
    recorder = getattr(ui_delegate, "record_change", None)
    if recorder:
        recorder(str(target), before, body)  # feeds the live diff (accept / reject)

    msg = f"Written -> {target} ({len(body)} chars)"
    ui_delegate.log_terminal(msg, tag="tool")
    ui_delegate._show_diff(str(target))
    ui_delegate.refresh_file_tree()
    # A file changed, so any earlier browser verification is now stale.
    _verify_state(ui_delegate)["ok"] = False
    return msg


def _guard(ui, kind: str, path: str, reason: str) -> None:
    ui.log_terminal(f"⛔ {kind}: {path}: {reason}", tag="error")
    try:
        from monitor import bus
        bus.guard("coder", kind, path, reason)
    except Exception:
        pass


def _read_file(data, ui_delegate) -> str:
    if not data.get("path"):
        return _missing(ui_delegate, "read_file", "path")
    p = data["path"]
    guard = getattr(ui_delegate, "guard_read", None)
    if guard:
        refusal = guard(p)
        if refusal:
            ui_delegate.log_terminal(refusal, tag="error")
            return refusal
    if os.path.isfile(p):
        try:
            body = Path(p).read_text(encoding="utf-8")
        except UnicodeDecodeError:
            msg = f"Not a UTF-8 text file: {p}"
        else:
            msg = f"{p}:\n{_truncate(body)}"
            # The model gets the full text; the terminal only needs a receipt,
            # otherwise one read buries every other line in the log.
            ui_delegate.log_terminal(
                f"Read {p} ({len(body.splitlines())} lines, {len(body):,} chars)",
                tag="tool")
            return msg
    else:
        msg = f"File not found: {p}"
    ui_delegate.log_terminal(msg, tag="tool")
    return msg


def _edit_file(data, ui_delegate, workspace) -> str:
    """Exact, unique replacement in an existing file; goes through the normal write path (guards, backup, diff)."""
    import agent_tools
    p, new_text, msg = agent_tools.edit_file(workspace, data)
    if new_text is None:
        ui_delegate.log_terminal(msg, tag="error")
        return msg
    prev = getattr(ui_delegate, "_engine_edit", False)
    ui_delegate._engine_edit = True              # an exact edit may remove code on purpose: no shrink guard
    try:
        res = _write_file({"tool": "write_file", "path": p, "content": new_text}, ui_delegate, workspace)
    finally:
        ui_delegate._engine_edit = prev
    return (f"Edited -> {msg}" if res.startswith("Written ->") else res)


GATED = ("run_command", "read_file", "write_file", "edit_file", "glob", "grep", "browser_action")
ASK_TITLES = {"run_command": "Allow this command?", "read_file": "Allow reading this file?",
              "write_file": "Allow writing this file?", "edit_file": "Allow editing this file?",
              "browser_action": "Allow this browser action?", "glob": "Allow this search?", "grep": "Allow this search?"}


def _gate(tool: str, data: dict, ui_delegate, workspace) -> str:
    """'' when the call may run, else the refusal for the model. permissions.decide: deny > ask > allow > default.
    An approval nobody answers becomes a deny after permissions.ASK_TIMEOUT_S (unattended runs never hang)."""
    import permissions
    verdict, why = permissions.decide(workspace, tool, data)
    what = permissions._subject(tool, data, workspace) or tool
    if verdict == "allow":
        return ""
    if verdict == "deny":
        return f"Refused to run {tool} on '{what}': {why}. Use a different, safe approach."
    ask = getattr(ui_delegate, "ask_user", None)
    if not callable(ask):
        return f"Refused to run {tool} on '{what}': it needs the user's approval and nobody can approve it here."
    rule = permissions.suggest_rule(tool, data, workspace)
    msg = (f"The agent wants to run {tool} in {os.path.basename(str(workspace))}:\n\n{what}\n\n({why})\n\n"
           f"Always allow saves the rule {rule} for this project. No answer in "
           f"{permissions.ASK_TIMEOUT_S // 60} minutes counts as Deny.")
    buttons = ["Allow once", "Always allow", "Deny"]
    try:
        choice = ask(ASK_TITLES.get(tool, "Allow this action?"), msg, buttons, timeout=permissions.ASK_TIMEOUT_S)
    except TypeError:                            # a delegate without timeout support (Tk window, stand-ins)
        choice = ask(ASK_TITLES.get(tool, "Allow this action?"), msg, buttons)
    if choice == "Always allow":
        permissions.save_rule(workspace, "local", "allow", rule)
        return ""
    if choice == "Allow once":
        return ""
    return (f"Refused to run {tool} on '{what}': the user denied it (or did not answer). Do not retry it; find "
            "another way or explain in step_done.")


def _permission(cmd: str, ui_delegate, workspace) -> str:
    """Kept for callers of the first slice: the shell gate."""
    return _gate("run_command", {"command": cmd}, ui_delegate, workspace)


def _run_command(data, ui_delegate, workspace) -> str:
    cmd = data.get("command")
    if not cmd:
        return _missing(ui_delegate, "run_command", "command")

    if _matches(BLOCKING_PATTERNS, cmd):
        msg = (f"Refused to run '{cmd}': it starts a long-running server that never exits, "
               "which would stall the agent.\n"
               "Instead: run 'npm run build', then open the built file with browser_action "
               "(url_or_path 'dist/index.html'). Make sure vite.config.js sets base: './' "
               "so the built asset paths resolve from the filesystem.")
        ui_delegate.log_terminal(msg, tag="error")
        return msg

    if _matches(INTERACTIVE_PATTERNS, cmd):
        msg = (f"Refused to run '{cmd}': interactive scaffolders hang waiting for keyboard "
               "input here.\nInstead: write package.json, vite.config.js, index.html and "
               "src/* yourself with write_file, then run 'npm install'.")
        ui_delegate.log_terminal(msg, tag="error")
        return msg

    import coder_assist
    if coder_assist.needs_node(cmd) and not coder_assist.node_available():
        msg = coder_assist.NODE_MISSING_MSG.format(cmd=cmd[:80])
        ui_delegate.log_terminal(msg, tag="error")
        return msg

    cmd = _normalize(cmd)
    timeout = LONG_TIMEOUT if _matches(LONG_PATTERNS, cmd) else DEFAULT_TIMEOUT
    if timeout == LONG_TIMEOUT:
        ui_delegate.log_terminal(f"Running (may take a few minutes, timeout {timeout}s): {cmd}",
                                 tag="info")
    state = _verify_state(ui_delegate)
    # Killable: Stop or a timeout ends the whole process tree (npm, servers, browsers).
    from orchestrator import procs
    code, out, how = procs.run(cmd, cwd=workspace, timeout=timeout,
                               should_stop=lambda: bool(getattr(ui_delegate, "_stop_requested", False)),
                               env=getattr(ui_delegate, "command_env", None))
    if how == "timeout":
        msg = (f"Command timed out after {timeout}s: {cmd}\n"
               "If this was a server, do not start servers -- build and open the file instead.")
    elif how == "stopped":
        msg = f"Command stopped: {cmd}"
    else:
        status = "SUCCESS" if code == 0 else f"FAILED (exit {code})"
        msg = f"{status}: {cmd}\n{_truncate(out) or '(no output)'}"
        if code == 0 and re.search(r"\bbuild\b", cmd, re.IGNORECASE):
            state["built"] = True
        elif code != 0:
            state["ok"] = False
    ui_delegate.log_terminal(msg, tag="tool")
    return msg


def _browser(data, ui_delegate, workspace) -> str:
    def logger_callback(msg, is_error=False):
        ui_delegate.log_terminal(msg, tag="error" if is_error else "tool")

    result = browser_action(data, workspace, logger_callback)
    state = _verify_state(ui_delegate)
    state["ok"] = bool(result.get("ok"))
    state["errors"] = result.get("errors", [])
    return result.get("text", "")


def _add_component(data, ui_delegate, workspace) -> str:
    """Install React Bits components: scaffold if needed, copy the real source, merge deps,
    run npm install only when something changed. The Coder never writes these itself."""
    import reactbits as rb
    import settings
    ctx = getattr(ui_delegate, "design_ctx", None) or {}
    if not ctx.get("use_rb"):
        return "Refused to run add_component: React Bits is not enabled for this build."
    ids = data.get("ids") or ([data.get("id")] if data.get("id") else [])
    ids = [str(i).strip() for i in (ids if isinstance(ids, list) else [ids]) if str(i).strip()]
    if not ids:
        return _missing(ui_delegate, "add_component", "ids")

    disabled = settings.get().disabled_components()
    budget = ctx.get("budget") or {"max": 0, "max_heavy": 0}
    have = set(getattr(ui_delegate, "reactbits_installed", set()) or set())
    unknown = [i for i in ids if rb.get(i) is None or i in disabled]
    if unknown:
        return (f"Refused to run add_component: {unknown} not available. Valid ids: "
                + ", ".join(i for i in rb.ids() if i not in disabled))
    total = have | set(ids)
    if len(total) > budget["max"]:
        return (f"Refused to run add_component: this build may use at most {budget['max']} React Bits "
                f"components and {len(have)} are already installed.")
    if sum(1 for i in total if rb.is_heavy(i)) > budget["max_heavy"]:
        return (f"Refused to run add_component: at most {budget['max_heavy']} heavy (WebGL) "
                "components are allowed for this build.")

    created = rb.ensure_scaffold(workspace)
    notes, installed, failed = [], [], []
    for cid in ids:
        try:
            r = rb.install(cid, workspace)
            installed.append(r)
        except rb.ReactBitsError as e:
            failed.append(f"{cid}: {e}")
    if not installed:
        return "FAILED: add_component installed nothing.\n" + "\n".join(failed) + (
            "\nBuild that section with plain Tailwind instead; do not hand-write the component.")
    ui_delegate.reactbits_installed = have | {r["id"] for r in installed}

    added = rb.ensure_dev_deps(workspace)
    probs = rb.tooling_problems(workspace)
    needs_install = bool(created or added or any(r["deps_added"] for r in installed)
                         or not os.path.isdir(os.path.join(workspace, "node_modules")))
    npm = ""
    if needs_install:
        npm = _run_command({"command": "npm install"}, ui_delegate, workspace)
        npm = npm.splitlines()[0] if npm else ""
    lines = [f"Added {', '.join(r['id'] for r in installed)} to src/components/reactbits/."]
    if created:
        lines.append("Created project scaffold: " + ", ".join(created))
    if needs_install:
        lines.append(f"npm install: {npm}")
    if failed:
        lines.append("NOT installed: " + "; ".join(failed))
    if probs:
        lines.append("FIX BEFORE BUILDING: " + "; ".join(probs))
    lines.append("Import and use them exactly like this (paths are relative to src/App.tsx):")
    for r in installed:
        lines.append(f"- {r['id']} [{r['weight']}]: {r['import']}\n  {r['usage_snippet']}")
    ui_delegate.log_terminal("add_component: " + ", ".join(r["id"] for r in installed), tag="tool")
    ui_delegate.refresh_file_tree()
    _verify_state(ui_delegate)["ok"] = False
    return "\n".join(lines)


def _step_done(data, ui_delegate) -> str:
    """The coder says the current plan step is finished. Whether the whole job is
    finished is the Planner's call, made against the acceptance checks."""
    msg = f"Step done: {data.get('message', '')}"
    ui_delegate.log_terminal(msg, tag="info")
    return "STEP_DONE"


def _complete(data, ui_delegate) -> str:
    """Completion is a claim, not a fact -- make the agent prove it first."""
    state = _verify_state(ui_delegate)
    requires_check = getattr(ui_delegate, "require_verification", False)

    if requires_check and not state["ok"] and state["rejections"] < 2:
        state["rejections"] += 1
        detail = ""
        if state["errors"]:
            detail = ("\nUnresolved problems from the last check:\n"
                      + "\n".join(f"  - {e}" for e in state["errors"][:8]))
        msg = ("NOT ACCEPTED. You have not verified the result since your last file change.\n"
               "Before calling complete you must open the page with browser_action "
               "(url_or_path 'index.html', or 'dist/index.html' for a built app) and get a "
               "clean load: no JS exceptions, no console errors, no failed requests, and "
               "visible rendered content." + detail +
               "\nFix any problems, then re-open the page and verify again.")
        ui_delegate.log_terminal("Completion rejected - the site is not verified yet.",
                                 tag="error")
        return msg

    if requires_check and not state["ok"]:
        ui_delegate.log_terminal(
            "Accepting completion after repeated verification failures - check the site manually.",
            tag="error")

    msg = f"\nDone: {data.get('message', '')}"
    ui_delegate.log_terminal(msg, tag="info")
    return "COMPLETE"
