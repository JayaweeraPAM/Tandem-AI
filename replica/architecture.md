# Architecture: Tandem AI agent tool layer (a clean-room rebuild of Claude Code's documented features)

Source of truth: `replica/recon.md` and `replica/features.csv`, built only from Anthropic's public docs
(code.claude.com). The user's `claude.exe` and the `.rar` archive are NOT opened, run, decompiled or read, and
nothing here copies Claude Code's code, prompts, name, terminal look or wording. "Exactly like this" means the
same *documented capabilities*, implemented fresh inside Tandem AI's own design.

Status at the time of writing: the must-have slice is built (`0a5307c`): `edit_file`, `glob`, `grep`,
TANDEM.md / AGENTS.md, command approval. This plan covers the rest.

## Stack

The skill's default (Next.js, Postgres, Stripe, Vercel) is for web-app clones. Tandem AI already has a stack and
the recon has no accounts, payments or server, so we keep it.

| layer | choice | why |
| --- | --- | --- |
| app | Python 3.12 desktop app, `agent.py` entry | existing; engine, providers and checks already live here |
| UI | pywebview + Edge WebView2 (`webui/`), Tk as `--classic` | existing; Settings, Diff, Monitor, Terminal views to extend |
| models | existing provider layer (`providers.py`, `llm.py`): Ollama, OpenRouter, NIM, Groq, OpenCode... | multi-provider is the point of Tandem AI; no Anthropic dependency |
| storage | plain files: `%APPDATA%\TandemAI\` (user) and `<project>\.tandem\` (project) | no database needed; human-editable, diff-able, git-friendly |
| secrets | OS keychain (`secrets_store.py`) | existing; never in files or logs |
| processes | `orchestrator/procs.py` (killable process trees) | existing; hooks reuse it with timeouts |
| browser | Playwright Chromium (`verifier.py`, `interact.py`) | existing |
| CLI | `argparse` in `agent.py` for headless mode | no new dependency |
| tests | plain-Python test scripts in `tests/` | existing convention |

## Schema (file formats instead of tables)

No database: every record is a small file the user can read and edit. Scopes and precedence, highest first:
**session flags > project local > project shared > user**. Lists merge across scopes; deny always wins.

```
%APPDATA%\TandemAI\settings.json          user settings (exists)   permissions{mode,allow[],deny[]}, hooks{...}
%APPDATA%\TandemAI\TANDEM.md              personal instructions (done)
%APPDATA%\TandemAI\agents\*.md            personal custom agents
<project>\TANDEM.md | AGENTS.md            project instructions (done)
<project>\.tandem\settings.json            project shared settings: permissions, hooks (commit it)
<project>\.tandem\settings.local.json      project personal overrides (gitignored); "Always allow" lands here
<project>\.tandem\agents\*.md              project custom agents
<project>\.tandem\sessions\<id>.jsonl      run transcript (today: %APPDATA%\TandemAI\logs; add a project copy)
```

(Today "Always allow" writes `.tandem/permissions.json`; milestone 2 migrates it into `settings.local.json`.)

**PermissionRule** (string, in `allow` / `ask` / `deny` lists)
```
Tool(specifier)            e.g. Bash(npm run test *), Edit(src/**), Read(./.env), WebFetch(domain:docs.python.org)
Bash(x *)  = prefix x + anything;  Bash(x) = exact;  Edit/Read globs on workspace-relative paths
evaluation: deny (any scope) > ask (any scope) > allow (any scope) > mode default (ask | allow_all | deny_unlisted)
a compound shell command (&& || ; | redirects $()) never matches an allow rule
```

**HookConfig** (in any settings file)
```json
{"hooks": {"PreToolUse": [{"matcher": "run_command|edit_file", "if": "Bash(rm *)",
            "hooks": [{"type": "command", "command": "python .tandem/hooks/guard.py", "timeout": 30}]}]}}
```
events: SessionStart, UserPromptSubmit, PreToolUse, PostToolUse, StepDone, Stop
input (stdin JSON): {session_id, cwd, event, tool, tool_input, step_id}
contract: exit 0 = continue (stdout JSON may add {"context": "..."}), exit 2 = block (stderr = reason shown to the
model), anything else = warning only; timeout = warning, never a hang; onFailure:"block" opts in to fail-closed.

**AgentDef** (`*.md`, YAML-ish front matter + body as the agent's instructions)
```
---
name: security-reviewer            # unique; identity is the name, not the file name
description: Reviews diffs for injection, secrets and unsafe commands. Use after code changes.
tools: read_file, grep, glob       # allowlist; default = the caller's tools minus spawning
model: reviewer                    # planner | coder | reviewer (a Tandem role) or provider:model
max_turns: 12
---
You are a security reviewer...
```
Scope priority: project > user > built-in (planner, coder, reviewer). Same name in a higher scope wins.

**Session** (`.jsonl`, one event per line; reuses `monitor.py` events) + `session_id` for `--resume`.

## API (internal interfaces)

| interface | does | who calls | input | output | flow |
| --- | --- | --- | --- | --- | --- |
| `permissions.decide(ws, tool, input)` | deny > ask > allow over all scopes | `tools.execute_tool` for every tool | tool name + input | allow / ask / deny + reason | F02 |
| `permissions.save_rule(ws, scope, kind, rule)` | persist "Always allow" / user edits | ask dialog, Settings | rule string | ok | F02 |
| `hooks.run(event, payload)` | run matching handlers with timeout, collect block/context | engine at each event | event + payload | {blocked, reason, context[]} | F05 |
| `agents.load(ws)` / `agents.get(name)` | discover and merge agent files | Planner prompt, `delegate` tool | workspace | AgentDef list | F04 |
| tool `delegate` | run a named agent in a fresh context with its own tools; only its summary returns | Planner / Coder | {agent, task} | summary text | F04 |
| plan mode | Planner may call read_file / glob / grep (no writes, no commands) before planning | `generate_plan` | goal | plan | F03 |
| bridge `permissions_get/set`, `hooks_get/set`, `agents_list`, `agent_save` | Settings sheet | web UI | — | JSON | S05 |
| CLI `agent.py -p "<goal>" [--json] [--mode auto] [--allow "Bash(npm *)"] [--resume ID] [--max-steps N]` | headless run, exit code 0/1 | scripts, CI | goal + flags | text or JSON {result, ok, session_id, steps, files, tokens, denials} | F07 |

No external services. No Anthropic endpoints, private or public, are called by any of this.

## The parts that bite

- **Rule matching:** prefix vs exact (`git diff *` must not match `git diff-index`), Windows paths and case,
  quoting (`npm run "build"`), compound commands. Covered by table tests before any UI.
- **Hooks must never hang or crash a run:** hard timeout via `procs.run`, kill the process tree, treat
  non-0/2 exits as warnings, cap stdout/stderr size, run with the project folder as cwd, never through a shell
  string the model controls.
- **Hooks are code from the repo:** a project's `.tandem/settings.json` hooks only run after the user trusts the
  folder once (a trust prompt per project, remembered), like command approval.
- **Unattended runs:** in Auto-run with nobody watching, "ask" must not block forever: a 5-minute wait, then deny
  and tell the model; headless `-p` defaults to deny_unlisted unless `--mode` says otherwise.
- **Sub-agent cost on a local GPU:** delegate runs reuse the loaded model where possible and are capped by
  `max_turns` and the existing budget; two local models at once would not fit 8 GB.
- **Context size:** agent descriptions in the Planner prompt are capped (one line each, 1,500 chars total).
- **Idempotency of edits:** `edit_file` is exact-match, so a retried call fails cleanly instead of applying twice.
- **Small models and tool use:** 7-20B models misuse tools; every refusal returns the exact fix (already true
  for edit_file), and the fixer path stays as the safety net.

## Build order

1. **Vertical slice (done, `0a5307c`):** edit_file + glob + grep + TANDEM.md + command approval (S01, S02; F01, F02, F06).
2. **Permissions v2 (should):** `permissions.py` with Tool(specifier) rules for every tool, three scopes with
   merge/precedence, migrate `.tandem/permissions.json`; Settings > Permissions list with add/remove; the 5-minute
   unattended timeout. Tests: rule table + scope precedence. (S02, S05; F02)
3. **Hooks (should):** `hooks.py`, events SessionStart / UserPromptSubmit / PreToolUse / PostToolUse / StepDone /
   Stop, command handler only, exit-code contract, timeouts, folder trust prompt; Settings > Hooks read-only list
   + "open file". Tests: block, context, timeout, crash, untrusted folder. (S08; F05)
4. **Custom agents + delegate (should):** loader, `delegate` tool, Planner sees the roster, Settings > Agents
   with a "New agent" template; Monitor shows a delegate column. Tests: discovery, precedence, tool allowlist,
   summary-only return. (S07; F04)
5. **Read-only plan mode (should):** Planner may read/grep/glob up to N calls before writing the plan (existing
   projects benefit most). (S03; F03)
6. **Headless mode (could):** `agent.py -p` with JSON output, exit codes, `--resume`; reuses WebDelegate without a
   window. Tests: a stand-in engine run end to end. (S09; F07)
7. **User skills / slash commands (could):** `.tandem/skills/<name>/SKILL.md` invoked as `/name` in the composer.
8. **Fixes from replica-entrepreneur:** not run (this is an internal capability rebuild, not a product to sell).
