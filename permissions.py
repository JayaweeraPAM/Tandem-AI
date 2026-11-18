"""Permission rules for every agent tool (milestone 2 of replica/architecture.md).

A rule is  Tool  or  Tool(specifier):
    Bash(npm run test *)   shell: that prefix plus anything      Bash(npm run build)   exact command
    Edit(src/**)           writes/edits to matching paths        Read(./.env)          reads of that file
    Browser(*)             browser actions                        Bash                  every shell command
Tool names (friendly, Tandem): Bash=run_command, Read=read_file/glob/grep, Edit=edit_file/write_file,
Write=write_file, Browser=browser_action. Paths are workspace-relative globs (** = any depth).

Scopes, all merged (lists add up): user (%APPDATA%\\TandemAI\\settings.json), project shared
(<project>\\.tandem\\settings.json, commit it), project local (<project>\\.tandem\\settings.local.json, personal;
"Always allow" lands here). Evaluation: deny (any scope) > ask (any scope) > allow (any scope) > the tool's
default. Shell default is the user's mode: ask | allow_all | deny_unlisted. Built-in safe commands (build, test,
inspect) are allowed and destructive ones denied; a compound shell command never matches an allow rule."""
from __future__ import annotations

import fnmatch
import json
import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple

KINDS = ("allow", "ask", "deny")
SCOPES = ("user", "project", "local")
ALIASES = {"bash": ("run_command",), "shell": ("run_command",), "run_command": ("run_command",),
           "read": ("read_file", "glob", "grep"), "read_file": ("read_file",), "glob": ("glob",), "grep": ("grep",),
           "edit": ("edit_file", "write_file"), "edit_file": ("edit_file",), "write": ("write_file",),
           "write_file": ("write_file",), "browser": ("browser_action",), "browser_action": ("browser_action",)}
RULE_RX = re.compile(r"^\s*([A-Za-z_]+)\s*(?:\((.*)\))?\s*$", re.S)
COMPOUND = re.compile(r"&&|\|\||[;|<>`]|\$\(|\n")
ASK_TIMEOUT_S = 300            # an unanswered approval becomes a deny after 5 minutes (nobody at the keyboard)

SAFE_COMMANDS = ["npm install *", "npm install", "npm ci", "npm i", "npm run build", "npm run build *", "npm test",
                 "npm run test *", "npm run lint", "npx vite build *", "npx vite build", "node --check *", "node -v",
                 "python -m pytest *", "python -m pytest", "pytest *", "pytest", "python -m py_compile *",
                 "git status", "git diff *", "git diff", "git log *", "ls *", "ls", "dir", "dir *", "cat *",
                 "type *", "pwd", "echo *"]
DENY_COMMANDS = ["rm -rf /*", "rm -rf ~*", "format *", "del /s *", "rd /s *", "rmdir /s *", "shutdown *", "reg *",
                 "diskpart*", "mkfs*", "dd if=*", "* | sh", "* | bash", "curl * | *", "iwr * | iex*",
                 "powershell -enc*", "git push *", "git push", "npm publish*", "Remove-Item -Recurse * C:\\*"]


# ── parsing / validation ─────────────────────────────────────────────────────────────────────────────────────────
def parse(rule: str) -> Optional[Tuple[Tuple[str, ...], Optional[str]]]:
    """'Bash(npm run *)' -> (('run_command',), 'npm run *'). None when the rule is not valid."""
    m = RULE_RX.match(rule or "")
    if not m or m.group(1).lower() not in ALIASES:
        return None
    spec = m.group(2)
    return ALIASES[m.group(1).lower()], (spec.strip() if spec is not None and spec.strip() else None)


def validate(rule: str) -> str:
    """'' when valid, else why not (shown in Settings)."""
    if not (rule or "").strip():
        return "the rule is empty"
    if parse(rule) is None:
        return ("write Tool or Tool(specifier) with Tool one of Bash, Read, Edit, Write, Browser, e.g. "
                "Bash(npm run test *) or Edit(src/**)")
    return ""


# ── matching ─────────────────────────────────────────────────────────────────────────────────────────────────────
def command_matches(spec: str, cmd: str) -> bool:
    """'x *' = prefix x plus anything (word boundary: 'git diff *' does not match 'git diff-index');
    '*' elsewhere is a wildcard; otherwise exact. Case-insensitive, whitespace collapsed."""
    norm = lambda s: re.sub(r"\s+", " ", (s or "").strip()).lower()  # noqa: E731
    r, c = norm(spec), norm(cmd)
    if r.endswith(" *") and "*" not in r[:-2]:
        return c == r[:-2] or c.startswith(r[:-2] + " ")
    return fnmatch.fnmatchcase(c, r) if "*" in r else c == r


def path_matches(spec: str, rel: str) -> bool:
    """Workspace-relative glob; '**' spans folders, '*' stays inside one; './' and case ignored (Windows)."""
    s = spec.replace("\\", "/").strip().lstrip("./").lower()
    p = rel.replace("\\", "/").lstrip("./").lower()
    if s in ("", "*", "**", "**/*"):
        return True
    rx = re.escape(s).replace(r"\*\*/", "(?:.*/)?").replace(r"\*\*", ".*").replace(r"\*", "[^/]*").replace(r"\?", ".")
    if re.fullmatch(rx, p):
        return True
    # a plain folder name ('src', 'src/') covers what is inside it; a wildcard rule ('src/*') means one level only
    return "*" not in s and "?" not in s and re.fullmatch(re.escape(s.rstrip("/")) + "/.*", p) is not None


def _subject(tool: str, data: dict, ws: str) -> str:
    if tool == "run_command":
        return str(data.get("command") or "")
    if tool == "browser_action":
        return str(data.get("url_or_path") or data.get("url") or "")
    if tool in ("glob", "grep"):
        return str(data.get("glob") or data.get("pattern") or "")
    path = str(data.get("path") or data.get("file") or "")
    try:
        root = Path(ws).resolve()
        p = Path(path) if Path(path).is_absolute() else root / path
        return str(p.resolve().relative_to(root)).replace("\\", "/")
    except (ValueError, OSError):
        return path.replace("\\", "/")


def rule_applies(rule: str, tool: str, data: dict, ws: str) -> bool:
    parsed = parse(rule)
    if not parsed or tool not in parsed[0]:
        return False
    spec = parsed[1]
    if spec is None:
        return True
    subject = _subject(tool, data, ws)
    if tool == "run_command":
        return command_matches(spec, subject)
    if tool in ("glob", "grep"):
        return True                         # searches read many files; a Read(path) rule gates the read itself
    if tool == "browser_action":
        return fnmatch.fnmatchcase(subject.lower(), spec.lower())
    return path_matches(spec, subject)


# ── scopes ───────────────────────────────────────────────────────────────────────────────────────────────────────
def _scope_file(ws: str, scope: str) -> Optional[Path]:
    if scope == "project":
        return Path(ws) / ".tandem" / "settings.json"
    if scope == "local":
        return Path(ws) / ".tandem" / "settings.local.json"
    return None


def _read_json(p: Path) -> dict:
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def migrate(ws: str) -> None:
    """The first slice saved 'Always allow' rules as bare commands in .tandem/permissions.json; move them into the
    local scope as Bash(...) rules, once."""
    old = Path(ws) / ".tandem" / "permissions.json"
    if not old.is_file():
        return
    data = _read_json(old)
    for kind in ("allow", "deny"):
        for r in data.get(kind) or []:
            save_rule(ws, "local", kind, r if parse(r) and "(" in r else f"Bash({r})")
    try:
        old.rename(old.with_suffix(".json.migrated"))
    except OSError:
        pass


def scope_rules(ws: str, scope: str) -> Dict[str, List[str]]:
    if scope == "user":
        import settings
        perm = settings.get().data.get("permissions") or {}
    else:
        f = _scope_file(ws, scope)
        perm = (_read_json(f).get("permissions") or {}) if f else {}
    return {k: [str(r) for r in (perm.get(k) or []) if isinstance(r, str)] for k in KINDS}


def all_rules(ws: str) -> Dict[str, List[Tuple[str, str]]]:
    """{kind: [(rule, scope), ...]} merged across scopes. A bare command saved by older code counts as Bash(cmd)."""
    migrate(ws)
    out: Dict[str, List[Tuple[str, str]]] = {k: [] for k in KINDS}
    for scope in SCOPES:
        for kind, rules in scope_rules(ws, scope).items():
            for r in rules:
                out[kind].append((r if parse(r) else f"Bash({r})", scope))
    return out


def mode() -> str:
    import settings
    m = (settings.get().data.get("permissions") or {}).get("mode") or "ask"
    return m if m in ("ask", "allow_all", "deny_unlisted") else "ask"


def save_rule(ws: str, scope: str, kind: str, rule: str) -> str:
    """Add a rule; '' on success, else the reason."""
    if kind not in KINDS or scope not in SCOPES:
        return "unknown scope or kind"
    why = validate(rule)
    if why:
        return why
    rule = rule.strip()
    if scope == "user":
        import settings
        S = settings.get()
        with S._lock:
            lst = S.data.setdefault("permissions", {}).setdefault(kind, [])
            if rule not in lst:
                lst.append(rule)
            S.save()
        return ""
    f = _scope_file(ws, scope)
    data = _read_json(f)
    lst = data.setdefault("permissions", {}).setdefault(kind, [])
    if rule not in lst:
        lst.append(rule)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return ""


def remove_rule(ws: str, scope: str, kind: str, rule: str) -> bool:
    if scope == "user":
        import settings
        S = settings.get()
        with S._lock:
            lst = (S.data.get("permissions") or {}).get(kind) or []
            if rule in lst:
                lst.remove(rule)
                S.save()
                return True
        return False
    f = _scope_file(ws, scope)
    data = _read_json(f)
    lst = (data.get("permissions") or {}).get(kind) or []
    if rule not in lst:
        return False
    lst.remove(rule)
    f.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return True


# ── the decision ─────────────────────────────────────────────────────────────────────────────────────────────────
def decide(ws: str, tool: str, data: dict) -> Tuple[str, str]:
    """('allow' | 'ask' | 'deny', why) for one tool call."""
    rules = all_rules(ws)
    cmd = str(data.get("command") or "") if tool == "run_command" else ""
    compound = bool(cmd and COMPOUND.search(cmd))
    # a deny rule must catch a denied command anywhere in a chain: 'npm test && git push' contains 'git push'
    parts = [cmd] + ([p.strip() for p in re.split(r"&&|\|\||;|\||\n", cmd) if p.strip()] if compound else [])
    if tool == "run_command":
        for spec in DENY_COMMANDS:
            if any(command_matches(spec, p) for p in parts):
                return "deny", f"matches the built-in deny rule Bash({spec})"
    for rule, scope in rules["deny"]:
        if any(rule_applies(rule, tool, dict(data, command=p) if tool == "run_command" else data, ws) for p in parts):
            return "deny", f"matches the {scope} deny rule {rule}"
    for rule, scope in rules["ask"]:
        if rule_applies(rule, tool, data, ws):
            return "ask", f"matches the {scope} ask rule {rule}"
    if not compound:
        for rule, scope in rules["allow"]:
            if rule_applies(rule, tool, data, ws):
                return "allow", f"matches the {scope} allow rule {rule}"
        if tool == "run_command":
            for spec in SAFE_COMMANDS:
                if command_matches(spec, cmd):
                    return "allow", f"a safe build/test/inspect command (Bash({spec}))"
    if tool != "run_command":
        return "allow", "file and browser tools are allowed unless a rule says otherwise"
    m = mode()
    if m == "allow_all" and not compound:
        return "allow", "commands are set to run without asking"
    if m == "deny_unlisted":
        return "deny", "only allowed commands may run (Settings > Permissions)"
    return "ask", ("a chained command always asks" if compound else "not on the allow list")


def suggest_rule(tool: str, data: dict, ws: str) -> str:
    """What 'Always allow' saves: 'npm run dev' -> Bash(npm run *); a file -> Edit(<folder>/**)."""
    if tool == "run_command":
        words = str(data.get("command") or "").strip().split()
        return f"Bash({' '.join(words[:2]) + ' *' if len(words) > 2 else ' '.join(words)})"
    subject = _subject(tool, data, ws)
    folder = subject.rsplit("/", 1)[0] + "/**" if "/" in subject else subject
    friendly = {"read_file": "Read", "edit_file": "Edit", "write_file": "Edit", "browser_action": "Browser"}
    return f"{friendly.get(tool, 'Read')}({folder})"
