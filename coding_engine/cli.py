"""Claude Code CLI: find it, check its version and flags, and build the argv + environment for one task.

The argv is a list (never a shell string) built only from constants, a validated model id, a UUID and
file paths Tandem created; the task text goes to the process on stdin as a stream-json message, so nothing
the user or a project file says can become a command-line switch.

Flags were chosen against the installed CLI (2.1.x) and are verified at runtime: detect() reads
`claude --help` and refuses to run when a required flag is missing, instead of guessing.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import uuid
from pathlib import Path
from typing import Dict, List, Optional

from proxy import config as pc

MIN_VERSION = (2, 0, 0)
REQUIRED_FLAGS = ("--print", "--output-format", "--input-format", "--verbose", "--permission-prompt-tool",
                  "--permission-mode", "--setting-sources", "--strict-mcp-config", "--model", "--session-id",
                  "--resume", "--tools", "--disallowedTools")
OPTIONAL_FLAGS = ("--include-partial-messages", "--append-system-prompt-file", "--append-system-prompt",
                  "--no-chrome")

# Built-in tools a coding task gets. Everything else (web access, cron/wake-ups, worktrees that leave the
# workspace, remote triggers, messaging other sessions) is left out; unknown names are ignored by the CLI.
TOOLS = ("Bash", "Read", "Edit", "Write", "MultiEdit", "Glob", "Grep", "LS", "NotebookEdit", "TodoWrite",
         "Task", "TaskStop", "Skill")
# Web Design builds: no subagents (each would hit the same local model and evict its prompt cache).
VISUAL_TOOLS = tuple(t for t in TOOLS if t not in ("Task", "TaskStop", "NotebookEdit"))
SOLO_TOOLS = tuple(t for t in TOOLS if t not in ("Task", "TaskStop"))      # a full-stack build on a local model
DISALLOWED = ("WebFetch", "WebSearch", "CronCreate", "CronDelete", "ScheduleWakeup", "RemoteTrigger",
              "EnterWorktree", "ExitWorktree", "SendMessage", "Workflow")

# The only parent environment variables a Claude Code task inherits (Windows needs these to run node, git,
# npm and python). API keys, tokens and the parent's own Claude/Anthropic settings are NOT passed on.
ENV_ALLOW = ("SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PATHEXT", "PATH", "TEMP", "TMP",
             "USERPROFILE", "HOMEDRIVE", "HOMEPATH", "HOME", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA",
             "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMW6432", "COMMONPROGRAMFILES", "COMMONPROGRAMFILES(X86)",
             "USERNAME", "USERDOMAIN", "COMPUTERNAME", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE",
             "PROCESSOR_IDENTIFIER", "OS", "LANG", "LC_ALL", "TZ", "PUBLIC", "NVM_HOME", "NVM_SYMLINK",
             "PSMODULEPATH", "TERM")

_MODEL_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@+\-]{0,199}$")
_VERSION_RX = re.compile(r"(\d+)\.(\d+)\.(\d+)")


class CLIError(RuntimeError):
    """kind: not_installed | unsupported_version | missing_flags | broken"""

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind, self.message = kind, message


def find_executable() -> Optional[str]:
    override = os.environ.get("TANDEM_CLAUDE_EXE")
    if override and Path(override).is_file():
        return override
    found = shutil.which("claude")
    if found:
        return found
    home = Path.home()
    for cand in (home / ".local" / "bin" / "claude.exe", home / ".claude" / "local" / "claude.exe",
                 Path(os.environ.get("APPDATA", "")) / "npm" / "claude.cmd",
                 home / ".local" / "bin" / "claude"):
        if cand.is_file():
            return str(cand)
    return None


def _run(argv: List[str], timeout: float = 30) -> str:
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    r = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
                       creationflags=flags, stdin=subprocess.DEVNULL)
    return (r.stdout or "") + (r.stderr or "")


_cache: Dict[str, dict] = {}


def detect(refresh: bool = False) -> dict:
    """{'ok', 'path', 'version', 'flags', 'message'}. Never raises."""
    exe = find_executable()
    if not exe:
        return {"ok": False, "kind": "not_installed", "path": "", "version": "",
                "message": "Claude Code CLI is not installed (no 'claude' on PATH). Install it from "
                           "https://claude.com/claude-code, then reopen Tandem."}
    if exe in _cache and not refresh:
        return _cache[exe]
    try:
        out = _run([exe, "--version"])
    except (OSError, subprocess.SubprocessError) as e:
        return {"ok": False, "kind": "broken", "path": exe, "version": "", "message": f"'{exe} --version' failed: {e}"}
    m = _VERSION_RX.search(out)
    if not m:
        return {"ok": False, "kind": "broken", "path": exe, "version": "",
                "message": f"Could not read the Claude Code version from: {out.strip()[:200]}"}
    ver = tuple(int(x) for x in m.groups())
    res = {"ok": True, "kind": "", "path": exe, "version": ".".join(map(str, ver)), "message": ""}
    if ver < MIN_VERSION:
        res.update(ok=False, kind="unsupported_version",
                   message=f"Claude Code {res['version']} is too old; Tandem needs "
                           f"{'.'.join(map(str, MIN_VERSION))} or newer (run: claude update).")
        return res
    try:
        help_text = _run([exe, "--help"])
    except (OSError, subprocess.SubprocessError) as e:
        res.update(ok=False, kind="broken", message=f"'claude --help' failed: {e}")
        return res
    have = {f for f in REQUIRED_FLAGS + OPTIONAL_FLAGS if re.search(re.escape(f) + r"\b", help_text)}
    if "--print" not in have and re.search(r"-p, --print", help_text):
        have.add("--print")
    if re.search(r"--agents <json-or-file>", help_text):        # older versions take only JSON on the command line
        have.add("--agents")
    missing = [f for f in REQUIRED_FLAGS if f not in have]
    res["flags"] = sorted(have)
    if missing:
        res.update(ok=False, kind="missing_flags",
                   message=f"This Claude Code ({res['version']}) lacks options Tandem relies on: {', '.join(missing)}.")
    _cache[exe] = res
    return res


def config_dir() -> Path:
    """Claude Code's own state for Tandem tasks (sessions, settings) - separate from the user's personal
    ~/.claude, so a task never reads the user's Claude login, plugins, hooks or MCP servers."""
    import paths
    d = Path(os.environ.get("TANDEM_CLAUDE_CONFIG_DIR") or (paths.SETTINGS_DIR / "claude-code"))
    d.mkdir(parents=True, exist_ok=True)
    return d


def write_settings(cfg_dir: Path) -> Path:
    """settings.json in the isolated config dir (the only setting source a task loads: --setting-sources
    user). Project .claude/settings.json files are NOT loaded, so a cloned repo cannot add hooks or
    permissions of its own."""
    import json
    s = {"permissions": {"defaultMode": "default",
                         "deny": ["Read(~/.ssh/**)", "Read(~/.aws/**)", "Read(~/.config/gcloud/**)",
                                  "Read(**/.env)", "Read(**/.env.local)", "Read(**/.env.*.local)",
                                  "Read(**/.env.development)", "Read(**/.env.production)", "Read(**/.env.test)",
                                  "Read(~/.claude/**)",
                                  "Edit(~/.claude/**)", "WebFetch", "WebSearch"]},
         "includeCoAuthoredBy": False, "cleanupPeriodDays": 30}
    # Keep this file to keys the CLI knows: in --print mode a settings file that fails validation is
    # ignored silently. Workspace confinement does not depend on it (the PreToolUse hook enforces it).
    p = cfg_dir / "settings.json"
    p.write_text(json.dumps(s, indent=2), encoding="utf-8")
    return p


SKILLS_SRC = Path(__file__).resolve().parent.parent / "skills"
SKILLS = ("ui-ux-pro-max",)


def _localise_skill_paths(dst: Path, name: str) -> None:
    """The bundled SKILL.md runs its scripts from "${CLAUDE_PLUGIN_ROOT}/.claude/skills/<name>", which does not
    exist in Tandem's isolated install; the coder then hunts for search.py outside the workspace and is refused.
    Point every such reference at the installed folder (forward slashes, works in git-bash and cmd)."""
    real = str(dst.resolve()).replace("\\", "/")
    for md in dst.rglob("*.md"):
        try:
            text = md.read_text(encoding="utf-8")
        except OSError:
            continue
        new = text.replace("${CLAUDE_PLUGIN_ROOT}/.claude/skills/" + name, real)
        if new != text:
            md.write_text(new, encoding="utf-8")


CONDENSED_TAIL = """## Running the search tool (Tandem)

Run it by its full path, once per page, before writing UI files:

```bash
python "${CLAUDE_PLUGIN_ROOT}/.claude/skills/{name}/scripts/search.py" "<2-4 words: product + style>" --design-system --format markdown
```

It prints a recommended pattern, style, colours, typography, effects and anti-patterns for the product. Tandem's
build spec already fixes the colours, fonts and base layout: take the skill's hierarchy, spacing, component states
and motion advice, and keep the spec's values. Targeted lookups when needed:
`--domain ux "<topic>"`, `--domain landing "<topic>"`, `--domain typography "<topic>"`.

Everything else (all steps, stacks, design dials, output formats): `references/full-skill.md`. Full rule text:
`references/quick-reference.md`. Pre-delivery checklist: `references/pro-rules.md` (Tandem measures the rendered
page against it after the build, so there is no need to load it up front).
"""


def _condense_skill(dst: Path, name: str) -> None:
    """The bundled SKILL.md is ~19k chars: loading it costs a local model minutes of prompt processing on every
    turn after. Keep its header and priority table, add the exact search command, and move the full text to
    references/full-skill.md (still readable on demand)."""
    md, full = dst / "SKILL.md", dst / "references" / "full-skill.md"
    if full.is_file():
        return
    text = md.read_text(encoding="utf-8")
    cut = text.find("## Running the search tool")
    if cut < 0:
        return
    full.parent.mkdir(parents=True, exist_ok=True)
    full.write_text(text, encoding="utf-8")
    md.write_text(text[:cut].rstrip() + "\n\n" + CONDENSED_TAIL.replace("{name}", name), encoding="utf-8")


def install_skills(cfg_dir: Path) -> Optional[Path]:
    """Copy Tandem's bundled UI/UX Pro Max skill into Claude Code's (isolated) user skills folder, so the
    Skill tool can load it. Re-copied only when the bundle is newer. Returns the installed folder or None."""
    import shutil
    installed = None
    for name in SKILLS:
        src = SKILLS_SRC / name
        if not (src / "SKILL.md").is_file():
            continue
        dst = cfg_dir / "skills" / name
        stamp = dst / ".tandem-source-mtime"
        cur = str(int(max(p.stat().st_mtime for p in src.rglob("*") if p.is_file())))
        if not (dst / "SKILL.md").is_file() or not stamp.is_file() or stamp.read_text().strip() != cur:
            if dst.exists():
                shutil.rmtree(dst, ignore_errors=True)
            shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            stamp.write_text(cur)
        _condense_skill(dst, name)
        _localise_skill_paths(dst, name)
        installed = dst
    return installed


def validate_model(model: str) -> str:
    model = (model or "").strip()
    if not _MODEL_RX.match(model):
        raise CLIError("broken", f"'{model}' is not a valid model identifier")
    return model


def build_argv(exe: str, model: str, session_id: str, resume: bool = False, flags=(),
               append_prompt_file: Optional[Path] = None, tools=TOOLS,
               agents_file: Optional[Path] = None) -> List[str]:
    model = validate_model(model)
    uuid.UUID(session_id)                                   # raises on anything that is not a UUID
    argv = [exe, "--print", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
            "--permission-prompt-tool", "stdio", "--permission-mode", "default",
            "--setting-sources", "user", "--strict-mcp-config", "--model", model,
            "--tools", ",".join(tools), "--disallowedTools", ",".join(DISALLOWED)]
    if "--include-partial-messages" in flags:
        argv.append("--include-partial-messages")
    if "--no-chrome" in flags:
        argv.append("--no-chrome")
    argv += ["--resume", session_id] if resume else ["--session-id", session_id]
    if append_prompt_file is not None and "--append-system-prompt-file" in flags:
        argv += ["--append-system-prompt-file", str(append_prompt_file)]
    if agents_file is not None and "--agents" in flags:
        argv += ["--agents", str(agents_file)]
    return argv


DEFAULT_LOCAL_CTX = 65536


def upstream_context(timeout: float = 3.0) -> int:
    """The context window of the proxy's upstream when it is a local llama.cpp server (its /props n_ctx), else
    0 for a cloud upstream. Claude Code assumes a 200k window, so without this it never compacts before a 64k
    local model overflows: the last Writes are cut off at ~1k tokens and the files are silently lost."""
    try:
        import json
        import urllib.request
        from proxy import config as pcfg
        up = pcfg.UpstreamConfig().get()
        base = str(up.get("base_url") or "").rstrip("/")
        local = str(up.get("provider_id") or "") in ("llamacpp", "ollama", "lmstudio", "vllm") or             any(h in base for h in ("localhost", "127.0.0.1", "192.168.", "10.", "172."))
        if not local:
            return 0
        root = base[:-3] if base.endswith("/v1") else base
        try:
            with urllib.request.urlopen(root + "/props", timeout=timeout) as r:
                n = int((json.load(r).get("default_generation_settings") or {}).get("n_ctx") or 0)
            if n > 0:
                return n
        except Exception:
            pass
        return DEFAULT_LOCAL_CTX
    except Exception:
        return 0


# (context window, longest reply) of cloud models whose provider does not report the window
CLOUD_MODELS = ((re.compile(r"deepseek-v4", re.I), 1_000_000), (re.compile(r"nemotron-3\.5", re.I), 1_000_000))
CLOUD_WINDOW = 400_000        # room for a whole build without compacting; beyond it every turn gets slow and dear


def cloud_context(provider: str, model: str) -> int:
    """The window to budget for with a cloud model, 0 when unknown (Claude Code then assumes 200k). A smaller model
    would overflow long before Claude Code thinks it has to compact; a larger one compacts for no reason."""
    ctx = 0
    try:
        import free_models
        ctx = next((int(m.get("context") or 0) for m in free_models._models(provider, True) if m.get("id") == model), 0)
    except Exception:
        pass
    ctx = ctx or next((n for rx, n in CLOUD_MODELS if rx.search(model or "")), 0)
    return min(ctx, CLOUD_WINDOW)


def cloud_env(ctx: int) -> Dict[str, str]:
    if not ctx:
        return {}
    # reasoning counts as output: 32k can end in the middle of a large file
    out = 64_000 if ctx >= 256_000 else max(8192, min(32_000, ctx // 4))
    return {"CLAUDE_CODE_AUTO_COMPACT_WINDOW": str(ctx), "CLAUDE_CODE_MAX_CONTEXT_TOKENS": str(ctx),
            "CLAUDE_CODE_MAX_OUTPUT_TOKENS": str(out)}


def context_env(ctx: int) -> Dict[str, str]:
    """Make Claude Code budget for the real window: compact before it fills and keep replies short enough
    that a whole file still fits after the prompt."""
    if not ctx:
        return {}
    out = max(4096, min(16000, ctx // 4))
    return {"CLAUDE_CODE_AUTO_COMPACT_WINDOW": str(ctx), "CLAUDE_CODE_MAX_CONTEXT_TOKENS": str(ctx),
            "CLAUDE_CODE_MAX_OUTPUT_TOKENS": str(out)}


def build_env(model: str, token: str, cfg_dir: Path, api_timeout_s: int = 900,
              parent: Optional[dict] = None, context_tokens: int = 0) -> Dict[str, str]:
    parent = dict(os.environ if parent is None else parent)
    allow = {k.upper() for k in ENV_ALLOW}
    env = {k: v for k, v in parent.items() if k.upper() in allow}
    model = validate_model(model)
    env.update({
        "ANTHROPIC_BASE_URL": pc.ORIGIN,                  # the CLI appends /v1/messages -> pc.BASE_URL
        "ANTHROPIC_API_KEY": token,                       # Tandem's proxy token, not a provider key
        "ANTHROPIC_MODEL": model,
        "ANTHROPIC_DEFAULT_OPUS_MODEL": model, "ANTHROPIC_DEFAULT_SONNET_MODEL": model,
        "ANTHROPIC_DEFAULT_HAIKU_MODEL": model, "ANTHROPIC_SMALL_FAST_MODEL": model,
        "CLAUDE_CODE_SUBAGENT_MODEL": model,
        "CLAUDE_CONFIG_DIR": str(cfg_dir),
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",  # no telemetry, error reports or update checks
        "DISABLE_TELEMETRY": "1", "DISABLE_ERROR_REPORTING": "1", "DISABLE_AUTOUPDATER": "1",
        "DISABLE_BUG_COMMAND": "1",
        "API_TIMEOUT_MS": str(int(api_timeout_s) * 1000),  # local models can take minutes per reply
        # A stable prompt prefix lets llama.cpp reuse its cache between turns: the attribution block at the
        # start of the system prompt changes per request, and side calls (titles, command checks) evict it.
        "CLAUDE_CODE_ATTRIBUTION_HEADER": "0",
        "DISABLE_NON_ESSENTIAL_MODEL_CALLS": "1",
        "CLAUDE_CODE_MAX_RETRIES": "2",                   # each retry re-sends the whole prompt
        # npm: no audit/fund/update-check network calls and no progress bar, retry a flaky registry sooner
        "npm_config_audit": "false", "npm_config_fund": "false", "npm_config_update_notifier": "false",
        "npm_config_progress": "false", "npm_config_fetch_retries": "2", "npm_config_fetch_timeout": "60000",
        "npm_config_prefer_offline": "true",
    })
    env.update(context_env(context_tokens))
    return env
