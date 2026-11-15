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
        data = json.loads(tool_json)
        if isinstance(data, dict):
            return data
    except (json.JSONDecodeError, TypeError):
        pass

    # Fallback: models often emit almost-JSON with unescaped newlines/quotes.
    data = {}
    keys = ["tool", "path", "filepath", "file", "content", "code", "text",
            "command", "cmd", "message", "msg", "action", "url_or_path", "selector"]
    for key in keys:
        match = re.search(rf'"{key}"\s*:\s*"(.*?)"(?=\s*,\s*"[a-zA-Z0-9_]+"\s*:|\s*}})',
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
    try:
        data = parse_tool_call(tool_json)
        if not data:
            msg = f"JSON parse error: Could not extract tool data.\nRaw: {tool_json[:200]}"
            ui_delegate.log_terminal(msg, tag="error")
            return msg

        tool = data.get("tool")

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

        if tool == "write_file":
            return _write_file(data, ui_delegate, workspace)
        elif tool == "read_file":
            return _read_file(data, ui_delegate)
        elif tool == "run_command":
            return _run_command(data, ui_delegate, workspace)
        elif tool == "browser_action":
            return _browser(data, ui_delegate, workspace)
        elif tool in ("step_done", "complete"):
            return _step_done(data, ui_delegate)
        else:
            msg = (f"Unknown tool: {tool!r}. Valid tools: write_file, read_file, "
                   "run_command, browser_action, step_done")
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

    # Truncated code is the most common way these runs produce a broken site.
    placeholder = re.search(r"(rest of (the )?code|your code here|\.\.\. ?omitted|TODO: fill)",
                            body, re.IGNORECASE)
    target = Path(data["path"])
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(body, encoding="utf-8")
    record_file_created(workspace, str(target))

    msg = f"Written -> {target} ({len(body)} chars)"
    if placeholder:
        msg += (f"\nWARNING: this file contains a placeholder ({placeholder.group(0)!r}). "
                "Rewrite it with the complete, runnable code.")
    ui_delegate.log_terminal(msg, tag="tool")
    ui_delegate._show_diff(str(target))
    ui_delegate.refresh_file_tree()
    # A file changed, so any earlier browser verification is now stale.
    _verify_state(ui_delegate)["ok"] = False
    return msg


def _read_file(data, ui_delegate) -> str:
    if not data.get("path"):
        return _missing(ui_delegate, "read_file", "path")
    p = data["path"]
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

    cmd = _normalize(cmd)
    timeout = LONG_TIMEOUT if _matches(LONG_PATTERNS, cmd) else DEFAULT_TIMEOUT
    if timeout == LONG_TIMEOUT:
        ui_delegate.log_terminal(f"Running (may take a few minutes, timeout {timeout}s): {cmd}",
                                 tag="info")
    state = _verify_state(ui_delegate)
    try:
        r = subprocess.run(cmd, shell=True, capture_output=True, text=True,
                           cwd=workspace, timeout=timeout,
                           encoding="utf-8", errors="replace")
        out = (r.stdout or "") + (r.stderr or "")
        status = "SUCCESS" if r.returncode == 0 else f"FAILED (exit {r.returncode})"
        msg = f"{status}: {cmd}\n{_truncate(out) or '(no output)'}"
        if r.returncode == 0 and re.search(r"\bbuild\b", cmd, re.IGNORECASE):
            state["built"] = True
        elif r.returncode != 0:
            state["ok"] = False
    except subprocess.TimeoutExpired:
        msg = (f"Command timed out after {timeout}s: {cmd}\n"
               "If this was a server, do not start servers -- build and open the file instead.")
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
