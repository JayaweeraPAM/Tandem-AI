# Recon map: Claude Code (desktop CLI agent, Windows/macOS/Linux)

Scope: the agent's tool and control layer: file tools, exact edits, code search, shell with permissions, task
list, sub-agents, project memory file, plan mode, hooks, slash commands / skills, headless mode. Not its chat
UI, not Anthropic's models, not any claude.ai cloud feature.
For: Tandem AI (local + cloud multi-model coding agent), to rebuild these capabilities clean-room.
Date: 2026-11-17

**Clean-room rule for this map.** Built only from Anthropic's public documentation. The user's local archive
(`anthropic.claude-code-2.1.322-win32-x64.rar`) and its `claude.exe` were NOT unpacked, run, decompiled or read.
Nothing here describes how Claude Code is implemented, only what its documented features do. Tandem AI's code
for any of this must be written fresh. Note Anthropic's terms restrict using its services to build competing
products: work from the public docs, do not use a Claude Code account or its outputs to produce Tandem AI's code
for these features.

## Sources

| # | source | URL | notes |
| --- | --- | --- | --- |
| 1 | docs: tools reference | https://code.claude.com/docs/en/tools-reference | full built-in tool list, permission per tool, Edit/Read/Grep/Bash behaviour |
| 2 | docs: settings | https://code.claude.com/docs/en/settings | settings files, scopes, precedence, list merging |
| 3 | docs: hooks | https://code.claude.com/docs/en/hooks | hook events, matchers, handler types, exit-code contract |
| 4 | docs: sub-agents | https://code.claude.com/docs/en/sub-agents | agent definition files, frontmatter, context isolation |
| 5 | docs: memory | https://code.claude.com/docs/en/memory | CLAUDE.md / AGENTS.md, scopes, auto memory |
| 6 | docs: headless | https://code.claude.com/docs/en/headless | `-p`, output formats, allowed tools, permission modes, resume |
| 7 | docs index | https://code.claude.com/docs/llms.txt | page list (not crawled) |

## Core loop

A developer states a goal; the agent reads the code, makes exact small edits, runs commands to check them, and
asks permission before anything risky, all inside one project folder.

## Screens (user-facing surfaces of a CLI agent)

| ID | screen | route / how to reach | purpose | key components | states seen |
| --- | --- | --- | --- | --- | --- |
| S01 | Session / transcript | run `claude` in a folder | the conversation with tool calls inline | prompt input, tool-call blocks, diffs | empty, working, waiting for permission, done, error |
| S02 | Permission prompt | a tool call that needs approval (Bash, Edit, Write, WebFetch) | approve once / always / deny | the command or diff, 3 choices | pending, approved, denied, "don't ask again" saved as a rule |
| S03 | Plan mode + plan approval | EnterPlanMode / ExitPlanMode | research read-only, then present a plan to approve | plan text, approve/reject | planning, awaiting approval, approved |
| S04 | Task list | TaskCreate/TaskList/TaskUpdate (TodoWrite legacy) | the agent's checklist for the current goal | tasks with status + dependencies | none, in progress, all done |
| S05 | Settings / config | `/config`, settings JSON files | personal and project options | key=value list | default, overridden by higher scope |
| S06 | Status | `/status` | which settings sources loaded | sources line | ok, managed policy present, broken file warning |
| S07 | Sub-agent run | Agent tool, `@agent-name`, `--agent` | delegate a task to an isolated agent | delegation message, final summary only | running, background, done |
| S08 | Hook feedback | a configured hook fires | block or annotate a tool call | reason text shown to the model / user | allowed, blocked (exit 2), warning |
| S09 | Headless output | `claude -p ... --output-format json|stream-json` | scripted / CI use | JSON result: result, session_id, cost, permission_denials | success, failure as result, exit code |
| S10 | Slash command / skill | `/name` | reusable prompt workflows | command list, expanded prompt | available, expanded, forked to a sub-agent |

## Flows

```
F01 Change code safely (the core loop)
    S01 goal -> Read file -> Edit (exact old_string -> new_string, must match once) -> Bash: run tests -> S01 result
    happy path: 1 prompt, 0 manual steps when edits are pre-approved
    edge: old_string not found / not unique (agent widens context or replace_all); file changed on disk since read
          (allowed only if the exact text still matches); test fails -> another edit

F02 Approve a risky action
    S01 -> S02 prompt (Bash "rm ..." / Write) -> Allow once | Always (saved as an allow rule in local settings) | Deny
    happy path: 1 click
    edge: deny rule wins over allow; ask rule from project scope outranks a local allow; unattended run denies

F03 Plan first, then build
    S01 -> EnterPlanMode (read-only) -> S03 plan -> approve -> execute with S04 task list
    edge: plan rejected -> revise; sub-agents spawned in plan mode stay read-only

F04 Delegate to a specialist
    S01 -> Agent tool (name from .claude/agents/*.md) -> S07 isolated context, own tool allowlist -> summary back
    edge: no matching agent -> general-purpose; depth limit removes Agent from the child

F05 Enforce a team policy with a hook
    tool call -> PreToolUse hook (matcher "Bash", if "Bash(rm *)") -> exit 2 -> S08 blocked, reason fed to the model
    edge: hook times out (does not block by default unless onFailure: block); exit 1 is NOT a block

F06 Project instructions that persist
    session start -> load CLAUDE.md / AGENTS.md (user, project, subfolder, path rules) -> every prompt carries them
    edge: instructions are guidance, not enforcement (enforce with hooks)

F07 Run it from a script / CI
    claude -p "<task>" --output-format json --allowedTools "Read,Edit,Bash(npm test *)" -> S09 JSON -> exit code
    edge: --resume <session_id> to continue; --bare skips local hooks/memory for reproducibility
```

## Components

| component | variants | states | used on |
| --- | --- | --- | --- |
| Tool call block | read, edit (diff), shell, web, agent | pending, running, ok, error, denied | S01, S07 |
| Permission prompt | shell command, file edit, web fetch | pending, allowed, always-allowed, denied | S02 |
| Diff preview | inline unified diff | proposed, applied, rejected | S01, S02 |
| Task item | pending, in_progress, completed; with depends_on | | S04 |
| Plan card | plan text + approve/reject | awaiting, approved, rejected | S03 |
| Rule list | allow / ask / deny entries with tool(specifier) syntax | merged across scopes | S05 |
| Hook result | blocked, context added, warning | | S08 |
| JSON result | result, session_id, usage/cost, permission_denials, structured_output | | S09 |

## Inferred data model

```
PermissionRule   tool, specifier ("npm run test *", "./.env"), kind (allow | ask | deny), scope
                 (user | project | local | managed | session)
                 evidence: settings, headless (--allowedTools syntax, prefix match with " *")   confidence: high
Settings         layered: managed > command line > project local > shared project > user; lists merge
                 evidence: settings page                                                         confidence: high
HookConfig       event (PreToolUse, PostToolUse, UserPromptSubmit, SessionStart, Stop, ...), matcher (tool name /
                 list / regex), if (rule expression), handler type (command | http | prompt | agent), timeout,
                 onFailure; input JSON {session_id, cwd, tool_name, tool_input}; exit 0 ok, 2 block
                 evidence: hooks page                                                            confidence: high
AgentDef         name, description, tools, disallowedTools, model, permissionMode, maxTurns, skills, memory,
                 isolation (worktree), body = system prompt; file .claude/agents/<x>.md
                 evidence: sub-agents page                                                       confidence: high
MemoryFile       path (user / project / subfolder / path-scoped rule), text, loaded every session
                 evidence: memory page                                                           confidence: high
Task             id, subject, status (pending | in_progress | completed), depends_on, details
                 evidence: tools reference (TaskCreate/Get/List/Update)                          confidence: medium
ToolCall         tool, input, result, ok, duration; Edit input {path, old_string, new_string, replace_all}
                 evidence: tools reference (Edit behaviour)                                      confidence: high
Session          id, transcript (.jsonl), cost, resume by id
                 evidence: headless page                                                         confidence: high
```

Relationships: Settings 1-n PermissionRule, Settings 1-n HookConfig, Session 1-n ToolCall, Session 1-n Task,
AgentDef 1-n Session (as sub-agent runs), MemoryFile n-1 project.

## Mapping to Tandem AI today

| Claude Code (public behaviour) | Tandem AI now | gap |
| --- | --- | --- |
| Read / Write | `read_file` / `write_file` with write guard, backups | none |
| Edit (exact, unique match, replace_all) | SEARCH/REPLACE edit blocks only inside the fixer | no general `edit_file` tool for every step |
| Glob / Grep | none | missing |
| Bash with allow/ask/deny rules | `run_command`, Terminal; no rule system | no permission rules, no approval prompt per command |
| Task list | plan checklist (Planner-owned) | ok |
| Plan mode + approval | "Review plan then run" | ok |
| Sub-agents with definition files | fixed Planner / Coder / Reviewer + Team engine | no user-defined agents |
| CLAUDE.md / AGENTS.md | folder memory (sessions, facts) | no user-written instructions file |
| Hooks | none | missing |
| Slash commands / skills | design skills (UI/UX Pro Max) built in | no user skills |
| Headless `-p` + JSON | none (GUI only) | missing |
| Settings scopes + precedence | one settings.json | single scope only |

## Feature matrix

See `features.csv`. Must: 6, should: 6, could: 5, skip: 7.

## Out of scope (cannot or should not be cloned)

- Anthropic's models, its system prompt (not published) and the auto-mode safety classifier.
- Anything on claude.ai infrastructure: Artifacts, cloud sessions, Remote Control, push notifications,
  RemoteTrigger / cloud scheduled tasks, server-managed settings from the claude.ai console.
- The plugin marketplace network and its third-party plugins.
- Claude Code's code, prompts, binary or internals (the user's local copy stays unopened).
- Using a Claude Code account to generate Tandem AI's implementation of these features (Anthropic terms).

## Size

Surfaces 10, flows 7, entities 8. Hard parts: a correct permission-rule matcher (prefix vs exact, deny > ask >
allow across scopes) and a safe command approval UX; hooks as a stable public contract (stdin JSON, exit 2 =
block, timeouts) that cannot hang a run; making the local 7-20B Coder actually use `edit_file` with exact,
unique matches instead of rewriting files. Size: M (a few weeks), with the first slice (edit_file + glob + grep +
TANDEM.md) about S.
