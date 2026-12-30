"""What a Claude Code task may do: Tandem's own permission rules, applied to Claude Code's tool calls.

Two checkpoints, both answered by Tandem over the CLI's control protocol:

  pre_tool(ws, tool, input)   PreToolUse hook, runs for EVERY tool call (also the ones Claude Code would
                              auto-approve): confines file tools to the workspace, applies Tandem's deny /
                              ask / allow rules (permissions.py) and refuses tools a task never gets.
  can_use_tool(...)           Claude Code's permission prompt: answered with tools._gate, the same gate the
                              built-in agent uses - deny > ask > allow, "Ask" shows Tandem's approval card
                              (Allow once / Always allow / Deny; no answer in 5 minutes = Deny).

Nothing here weakens Claude Code's own checks: the CLI runs in its normal 'default' permission mode and
these decisions are added on top. Project files (README, CLAUDE.md, code comments) cannot change them:
decisions are made in Tandem from the tool name and its input only.
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Optional, Tuple

FILE_READ = {"Read": "read_file", "NotebookRead": "read_file", "LS": "read_file"}
FILE_WRITE = {"Write": "write_file"}
FILE_EDIT = {"Edit": "edit_file", "MultiEdit": "edit_file", "NotebookEdit": "edit_file"}
SEARCH = {"Glob": "glob", "Grep": "grep"}
COMMAND = {"Bash": "run_command", "PowerShell": "run_command", "BashOutput": None, "KillShell": None,
           "KillBash": None}
HARMLESS = {"Task", "TodoWrite", "TaskStop", "TaskOutput", "Agent", "ToolSearch", "Monitor", "TaskCreate",
            "TaskUpdate", "TaskList", "TaskGet", "ExitPlanMode", "EnterPlanMode", "AskUserQuestion", "Skill"}
NEVER = {"WebFetch", "WebSearch", "CronCreate", "CronDelete", "ScheduleWakeup", "RemoteTrigger",
         "EnterWorktree", "ExitWorktree", "SendMessage", "Workflow"}

_ABS_PATH = re.compile(r"(?i)(?<![\w/])(?:[a-z]:[\\/][^\s\"'|&;<>]*|/[a-z]/[^\s\"'|&;<>]*|~[\\/][^\s\"'|&;<>]*)")


def category(tool: str) -> str:
    if tool in FILE_READ:
        return "file_read"
    if tool in FILE_WRITE:
        return "file_write"
    if tool in FILE_EDIT:
        return "file_edit"
    if tool in SEARCH:
        return "search"
    if tool in COMMAND:
        return "command"
    if tool in HARMLESS:
        return "task"
    return "other"


def tandem_tool(tool: str) -> Optional[str]:
    for table in (FILE_READ, FILE_WRITE, FILE_EDIT, SEARCH, COMMAND):
        if tool in table:
            return table[tool]
    return None


def tool_paths(tool: str, inp: dict) -> list:
    out = []
    for k in ("file_path", "notebook_path", "path"):
        v = (inp or {}).get(k)
        if isinstance(v, str) and v.strip():
            out.append(v.strip())
    return out


def resolve_in(ws: str, path: str) -> Optional[Path]:
    """The resolved path when it is inside the workspace (symlinks followed), else None."""
    root = Path(ws).resolve()
    p = Path(os.path.expanduser(path))
    if not p.is_absolute():
        p = root / p
    try:
        p = p.resolve()
    except OSError:
        return None
    return p if p == root or root in p.parents else None


def rel(ws: str, p: Path) -> str:
    return os.path.relpath(p, Path(ws).resolve()).replace(os.sep, "/")


def _path_forms(root: str) -> list:
    """Every way a command may spell a folder: back slashes, C:/a b, /c/a b (git-bash), in any case."""
    r = str(Path(root).resolve())
    forms = {r, r.replace("\\", "/")}
    if re.match(r"(?i)^[a-z]:", r):
        forms.add("/" + r[0].lower() + r[2:].replace("\\", "/"))
    return sorted(forms, key=len, reverse=True)


def outside_paths_in_command(ws: str, cmd: str, allowed=()) -> list:
    """Absolute paths a shell command names that are neither in the workspace nor in an allowed folder.
    Paths may contain spaces (C:/Users/me/Documents/AI Agent Builds/...): the workspace and the allowed folders
    are recognised as a whole first, in every spelling, quoted or not."""
    text = cmd or ""
    for root in [ws, *allowed]:
        for form in _path_forms(root):
            text = re.sub(re.escape(form), " ", text, flags=re.I)
    out = []
    for m in re.finditer(r'"([^"]*)"|\'([^\']*)\'', text):            # quoted paths may hold spaces
        raw = (m.group(1) or m.group(2) or "").strip()
        if re.match(r"(?i)^(?:[a-z]:[\\/]|/[a-z]/|~[\\/])", raw):
            out.append(raw)
    text = re.sub(r'"[^"]*"|\'[^\']*\'', " ", text)
    for m in _ABS_PATH.finditer(text):
        out.append(m.group(0).rstrip(".,)"))
    return out


_ENV_FILE = re.compile(r"(?i)^\.env(?:\.(?!example$|sample$|template$|dist$)[\w.-]+)?$")
_ENV_WORD = re.compile(r"(?i)(?<![\w.])\.env(?!\.(?:example|sample|template|dist)\b)(?:\.\w+)*(?![\w])")
# commands that name .env without showing what is in it
_ENV_OK = re.compile(r"(?i)^\s*(?:(?:!|if|then|do)\s+)*(?:ls|test|\[+|rm|git\s+(?:check-ignore|rm|status|ls-files)|"
                     r"node(?:mon)?\s(?!(?:.*\s)?-(?:e|p|pe|-eval|-print)\b)|npx\s|npm\s|docker\s|touch)")
ENV_REASON = ("Tandem keeps .env private: its values never go to a model. Read variables through process.env in the "
              "config file and list the names in .env.example; Tandem creates .env from them, and the user fills in "
              "the values.")


def reads_env(cmd: str) -> bool:
    """A command that could print or change .env. `ls .env`, `node --env-file=.env x.js`, `echo .env >> .gitignore`
    are fine."""
    text = re.sub(r"(?i)\b(?:echo|printf)\b[^|;&\n]*>>?\s*[\"']?\.(?:git|docker)ignore\b", " ", cmd or "")
    text = re.sub(r"(?is)<<-?\s*(['\"]?)(\w+)\1.*?^\2\s*$", " ", text, flags=re.M)      # a file written inline
    for part in re.split(r"\|\|?|&&?|;|\n", text):
        if _ENV_WORD.search(part) and not _ENV_OK.match(part) and not re.search(
                r"(?i)\bgrep\b[^|]*\.(?:git|docker)ignore\b", part):
            return True
    return False


def _in_roots(raw: str, roots) -> bool:
    return any(resolve_in(r, raw) is not None for r in roots)


def pre_tool(ws: str, tool: str, inp: dict, auto: bool = False, read_roots=()) -> Tuple[Optional[str], str]:
    """('allow' | 'deny' | 'ask' | None, reason). None = no objection; Claude Code's own flow decides.
    auto: the run was started in Auto-run, nobody is asked - what would ask is allowed, except a command that
    reaches outside the workspace, which is refused. read_roots: folders a task may read but never write
    (the UI/UX Pro Max skill Tandem gives Claude Code)."""
    import permissions
    inp = inp or {}
    if tool in NEVER or tool.startswith("mcp__"):
        return "deny", f"{tool} is not available in Tandem coding tasks (no web access or external services)"
    cat = category(tool)
    if cat in ("file_read", "file_write", "file_edit", "search"):
        paths = tool_paths(tool, inp)
        if cat == "search" and not paths:
            paths = [ws]
        for raw in paths:
            p = resolve_in(ws, raw)
            if p is None:
                if cat in ("file_read", "search") and _in_roots(raw, read_roots):
                    continue                                    # reading the bundled skill
                return "deny", (f"{raw} is outside the project workspace ({ws}); Tandem confines coding tasks "
                                f"to the workspace")
            if _ENV_FILE.match(p.name):
                return "deny", ENV_REASON
            verdict, why = permissions.decide(ws, tandem_tool(tool), {"path": rel(ws, p)})
            if verdict == "deny":
                return "deny", why
            if verdict == "ask":
                return ("allow", why + " (Auto-run)") if auto else ("ask", why)
        if tool == "Glob":                                      # a glob may be absolute; a Grep regex never is
            pat = str(inp.get("pattern") or "")
            if re.match(r"(?i)^(?:[a-z]:[\\/]|/[a-z]/)", pat) and resolve_in(ws, pat.split("*")[0]) is None \
                    and not _in_roots(pat.split("*")[0], read_roots):
                return "deny", f"the glob {pat} points outside the project workspace"
        return None, ""
    if cat == "command":
        cmd = str(inp.get("command") or "")
        if tandem_tool(tool) is None:                           # reading/killing a background shell
            return None, ""
        verdict, why = permissions.decide(ws, "run_command", {"command": cmd})
        if verdict == "deny":
            return "deny", why
        if reads_env(cmd):
            return "deny", ENV_REASON
        outside = outside_paths_in_command(ws, cmd, read_roots)
        if outside:
            why = f"the command names paths outside the workspace: {', '.join(outside[:3])}"
            return ("deny", why + ". Work inside the project workspace.") if auto else ("ask", why)
        if verdict == "allow":
            return "allow", why
        return ("allow", (why or "a command") + " (Auto-run: allowed without asking)") if auto else ("ask", why)
    if cat == "task":
        return None, ""
    return "deny", f"{tool} is not a tool Tandem coding tasks may use"


def can_use_tool(ws: str, ui, tool: str, inp: dict, auto: bool = False, read_roots=()) -> Tuple[bool, str]:
    """Claude Code asks permission: (allowed, message for the model when refused)."""
    import tools as _tools
    verdict, reason = pre_tool(ws, tool, inp, auto, read_roots)
    if verdict == "deny":
        return False, reason
    t = tandem_tool(tool)
    if t is None:
        return (category(tool) == "task"), (reason or f"{tool} is not allowed here")
    if auto or verdict == "allow":
        return True, ""                                         # Auto-run, or already allowed by a rule
    if t == "run_command":
        data = {"command": str(inp.get("command") or "")}
        if verdict == "ask" and "outside the workspace" in reason:
            return _ask(ui, ws, data["command"], reason)
    else:
        raw = (tool_paths(tool, inp) or [ws])[0]
        p = resolve_in(ws, raw)
        if p is None and _in_roots(raw, read_roots):
            return True, ""
        data = {"path": rel(ws, p) if p is not None else ""}
        if t in ("glob", "grep"):
            data = {"pattern": str(inp.get("pattern") or ""), "path": data["path"]}
    refusal = _tools._gate(t, data, ui, ws)
    return (not refusal), refusal


def _ask(ui, ws: str, cmd: str, reason: str) -> Tuple[bool, str]:
    import permissions
    ask = getattr(ui, "ask_user", None)
    if not callable(ask):
        return False, f"Refused: {reason}; nobody can approve it here."
    msg = (f"Claude Code wants to run a command in {os.path.basename(ws)}:\n\n{cmd}\n\n({reason})\n\n"
           f"No answer in {permissions.ASK_TIMEOUT_S // 60} minutes counts as Deny.")
    try:
        choice = ask("Allow this command?", msg, ["Allow once", "Deny"], timeout=permissions.ASK_TIMEOUT_S)
    except TypeError:
        choice = ask("Allow this command?", msg, ["Allow once", "Deny"])
    if choice == "Allow once":
        return True, ""
    return False, "Refused: the user denied it (or did not answer). Do not retry it."
