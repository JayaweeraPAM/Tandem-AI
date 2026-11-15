# Tandem AI: multi-agent orchestration design

Status: implemented in `orchestrator/` (see "What is implemented" at the end).
Principle: explicit state machines and JSON files on disk. Nothing clever.

## 1. Pipeline

```
raw request
  -> Enhancer (cloud, JSON)            -> EnhancedSpec        [user approves / edits]
  -> Analyst critique (cloud, JSON)    -> spec patches
  -> Analyst graph (cloud, JSON)       -> AgentGraph          [user approves / edits]
  -> Execute (PM state machine; agents in worktrees; validators; handoffs; merges)
  -> Integrate (QA validators on merged main)
  -> Final validation (PM done-check against acceptance criteria)
  -> Done (final report in .tandem/final_report.md)
```

A failed Enhancer / Analyst / Architect call never falls back to a default: the existing
planner-failure flow is reused (error card, Retry / Stop).

## 2. Files on disk

```
<build>/                      git repo, branch main
  contracts/                  owned by the Architect; versioned (contracts/VERSION, git tags)
    openapi.json              API contract
    api_checks.json           ordered HTTP checks that prove the API (the machine-checkable contract)
    ui_checks.json            Playwright flows + required test ids (the UI contract)
    runtime.json              how to install / start / health-check each service, ports, env vars
  PROJECT_NOTES.md            shared notes (decisions, gotchas); appended by the PM
  .tandem/                    orchestration state (git-ignored)
    spec.json  graph.json  state.json  events.jsonl
    handoffs/<agent>.json     reports/<agent>.<n>.json     final_report.md
    wt/<agent>/               that agent's git worktree (branch agent/<agent>)
```

`state.json` is rewritten after every state transition, so a crashed run resumes from disk
(`runner.resume`): `running` / `validating` agents go back to `ready`, done agents stay done.

## 3. Schemas

All are plain JSON, validated in `orchestrator/schemas.py`. Model output that fails validation
gets exactly one retry that quotes the validation error; a second failure is a hard error.

**EnhancedSpec**
```json
{"goal": "...", "users": ["..."], "project_type": "web_app",
 "features": {"must": ["..."], "should": ["..."], "could": ["..."]},
 "non_functional": ["..."],
 "stack": {"backend": "...", "frontend": "...", "database": "...", "notes": "..."},
 "acceptance_criteria": [{"id": "AC1", "text": "...", "check": "api|ui|command|manual", "how": "..."}],
 "assumptions": ["..."],
 "open_questions": [{"question": "...", "blocking": false, "default": "..."}]}
```
At most 3 blocking questions. Non-blocking questions must carry a `default`, which is recorded as
an assumption.

**AgentGraph**
```json
{"project_type": "web_app",
 "agents": [{"id": "backend", "role": "backend", "model_role": "local",
             "responsibilities": ["..."], "inputs": ["contracts/openapi.json"],
             "outputs": ["backend/"], "owned_paths": ["backend/"],
             "tools_allowed": ["write_file", "read_file", "run_command", "step_done"],
             "validators": ["files", "http_api"],
             "budget": {"max_steps": 40, "max_model_calls": 60, "max_fix_rounds": 4}}],
 "edges": [{"from": "architect", "to": "backend", "kind": "hard", "handoff_artifact": "contracts/"}],
 "contracts": ["contracts/openapi.json", "contracts/api_checks.json"],
 "parallel_groups": [["backend", "frontend"]],
 "reasons": ["why agents were added or removed from the template"]}
```
Rules enforced: unique ids; roles and validators must exist in the library; edges reference real
agents; the graph is acyclic; `owned_paths` of different agents never overlap; only the Architect
owns `contracts/`; exactly one Architect when contracts are listed.

Edge `kind`: `hard` = the target cannot start until the source is done and merged. `soft` = the
target may start as soon as the contracts exist (it works against a contract mock), then is
**rebound** to the real thing when the source hands off.

**Contract**: a file under `contracts/`. `contracts/VERSION` holds an integer; every accepted change
bumps it and tags `contract-v<N>`. Agents other than the Architect cannot write there (enforced in
the tool layer). To change one they call the tool
`{"tool":"contract_change","contract":"openapi.json","reason":"...","proposal":"..."}` which files a
**ContractChangeRequest** with the PM:
```json
{"id": "ccr-1", "from": "frontend", "contract": "contracts/openapi.json", "reason": "...",
 "proposal": "...", "status": "open|approved|rejected", "decision_note": "..."}
```

**Handoff**
```json
{"from": "backend", "to": ["frontend", "qa"], "artifacts": ["backend/server.py"],
 "summary": "<= 200 words", "validated": [{"validator": "http_api", "passed": true, "how": "12/12 checks on a live server"}],
 "known_issues": ["..."], "next_expectations": ["..."], "facts": {"start": "...", "health": "/health"}}
```
Built by the runtime from real data (files changed on the branch, validation reports, the agent's
own `step_done` message), not written free-hand by the model.

**ValidationReport**
```json
{"validator": "http_api", "agent": "backend", "passed": false, "mode": "real|mock",
 "commands": [{"cmd": "python backend/server.py", "exit_code": null, "role": "server"}],
 "checks": [{"name": "create note", "method": "POST", "path": "/notes", "expected": 201,
             "actual": 500, "ok": false, "detail": "..."}],
 "evidence": "trimmed output (<= 2500 chars)", "suggested_fixes": ["..."], "duration_ms": 0}
```

## 4. Agent roles (template library)

`prompts/<role>.md` is the system prompt; `templates/roles.json` holds the rest.

| role | kind | model | writes | default validators |
|---|---|---|---|---|
| pm | supervisor | cloud | PROJECT_NOTES.md | - |
| architect | structured | cloud | contracts/ | contracts |
| backend | coder | local | backend/ | files, http_api, unit_tests |
| frontend | coder | local | frontend/ | files, build, ui_smoke |
| database | coder | local | db/ | files, command |
| qa | validator | cloud (only on failure) | tests/ | http_api, ui_smoke (on merged main) |
| devops | coder | local | scripts/, CI files | files, build |
| reviewer | review | cloud | - (findings only) | - |
| docs | coder | local | README.md, docs/ | files |
| cli | coder | local | src/ | files, cli_golden |
| desktop | coder | local | app/ | files, build |
| ml | coder | local | pipeline/ | files, cli_golden (metric thresholds) |

Kinds: **structured** = one JSON call that returns files (small, cloud). **coder** = the tool loop
(file-heavy, local). **validator** = runs validators only; no model call unless something fails.
**review** = one cloud call over a trimmed diff summary, returns findings.

Enforcement lives in the tool layer (`agent_runtime.AgentContext` + `tools.py`):
- `write_file` outside `owned_paths` is refused.
- Tools not in `tools_allowed` are refused.
- After the agent finishes, `git status` on its worktree is checked: any changed path outside
  `owned_paths` (for example from a shell command) is reverted and reported as a failed validation.

## 5. Project-type templates

`templates/<type>.json`: `web_app`, `api_service`, `cli_tool`, `desktop_app`, `ml_pipeline`,
`mobile_web`. Each lists default agents (role, owned paths, validators, edges, parallel groups)
and a quality checklist. The Analyst receives the selected template and returns an adapted
AgentGraph; every added or removed agent needs an entry in `reasons`.

## 6. Isolation

- `git init` the build folder, commit a baseline on `main`.
- Each agent: `git worktree add .tandem/wt/<id> -b agent/<id> main` at the moment it starts, so it
  contains everything already merged.
- When an agent's validators pass: commit, `git merge --no-ff agent/<id>` into `main`, tag
  `checkpoint-<n>-<id>`. Because an agent only starts once its hard dependencies are merged,
  merge-on-completion is automatically dependency order.
- Merge conflict: `git merge --abort`, the PM (cloud) gets the conflicting file list and assigns
  the fix to the owning agent (who merges `main` into its branch and resolves).
- Rollback: `worktrees.rollback(tag)` = `git reset --hard <tag>` on main.

## 7. Validation protocol

An agent is not done until every validator passes with evidence. Validators are Python code in
`orchestrator/validators/`, run by the **Validator runner**; they start real processes and report
real exit codes. The model never reports its own validation.

| id | what it does |
|---|---|
| `files` | owned files exist, are not empty, contain no placeholder text; required outputs exist |
| `contracts` | openapi.json parses; every operation is covered by `api_checks.json`; runtime.json is complete; ui_checks.json is well formed |
| `build` | runs install / typecheck / lint / build commands from `runtime.json` |
| `unit_tests` | runs the test command from `runtime.json` |
| `http_api` | installs deps, starts the server on a free port, waits for the health endpoint, runs every check in `api_checks.json` (status code + response-schema validation against the OpenAPI document + saved variables such as tokens), adds generated checks (every secured route must reject a request with no credentials; no contract route may answer 404/405), verifies every OpenAPI operation was exercised, stops the server tree. Report has a per-endpoint table. |
| `ui_smoke` | starts the real backend (or a mock server generated from the contract when the backend has not handed off yet), opens the page in Playwright, fails on console errors or page errors, runs the flows in `ui_checks.json`, takes desktop + mobile screenshots, and checks that every API request the page made matches an OpenAPI operation (contract conformance from the frontend side). |
| `cli_golden` | runs commands with fixtures; compares exit codes, stdout against golden text / regex / numeric thresholds |
| `command` | generic: commands that must exit 0 |

Failure routing: evidence (trimmed) goes back to the owning agent as its next input.
After **2** failed fix rounds on the local model the agent's next round runs on the cloud model
(reusing the fallback/escalation idea); after that the PM (cloud) decides: retry with guidance,
route the fix to another agent, approve a contract change, or stop.

## 8. Handoff flow (web app)

```
architect  -> contracts v1 (openapi, api_checks, ui_checks, runtime)        validated: contracts
backend    -> implements; http_api passes on a live server                   handoff: start cmd, health, routes
frontend   -> (soft edge) starts in parallel against the contract mock; when the backend hands off:
              merge main into its worktree, re-validate ui_smoke against the REAL backend
              mismatch -> PM decides: backend wrong (route_fix backend) or frontend wrong (fix round)
qa         -> runs http_api + ui_smoke on merged main (integration)
reviewer   -> findings; high severity -> PM route_fix
pm         -> done-check against acceptance criteria, final report
```

## 9. PM logic

State per agent: `pending -> ready -> running -> validating -> done`, with `blocked` (waiting for a
handoff, a contract decision, or the user) and `failed`. `queued` is a display sub-state of
`running` ("waiting for local model").

The PM loop (one thread) every tick: promote `pending` agents whose hard deps are done to `ready`;
start `ready` agents (each on its own thread); handle finished agents (merge, handoff, rebind
soft dependants); handle failures (escalation chain); process ContractChangeRequests; enforce
budgets; detect deadlock (nothing running, nothing ready, not all done) and loops (same failure
signature 3 times); persist state.

Replan operations (returned by the PM model as JSON, validated, applied by code):
`retry_agent`, `route_fix`, `add_agent`, `drop_agent`, `reassign_model`, `add_edge`,
`approve_contract_change`, `reject_contract_change`, `stop`.

Done-check: every agent done, QA validators green on main, then one cloud call maps acceptance
criteria to evidence and writes the summary. Criteria marked `manual` are listed as unverified.

## 10. Context management

Each model call gets a **context pack**, never the history of other agents:
role prompt, the agent's task and responsibilities, a compact contract digest (route table; the
full file is readable with `read_file`), handoffs from its dependencies, its owned file tree,
the tail of PROJECT_NOTES.md, its own rolling summary (files written, last validation evidence),
messages from the user or PM, and its last 6 turns. Hard cap per section so a local model with a
small `num_ctx` stays within budget.

## 11. Scheduler and budgets (8 GB VRAM)

`scheduler.py`: every model call goes through `Scheduler.run(provider, priority, agent, fn)`.
Per-provider concurrency: local providers 1 (one model loaded at a time), cloud 3; both
configurable. Priority queue: PM 0, escalation 1, fix round 2, normal 3. While waiting the agent
shows "queued: waiting for local model".
Real concurrency therefore comes from cloud agents, validators and shell commands running while
another agent generates, and read-only analysis.

`budget.py`: the existing safety limits apply to the whole run (steps, cloud calls counted as
planner calls, runtime, consecutive failures) plus a token budget; each agent also has its own
`max_steps`, `max_model_calls`, `max_fix_rounds`. Hitting a limit pauses and asks Continue / Stop.

## 12. Failure modes

| failure | detected by | handling |
|---|---|---|
| empty or placeholder files | `files` validator | fix round with the file list |
| hallucinated routes / missing routes | `http_api` coverage + 404/405 probe | fix round with the endpoint table |
| contract drift | response-schema validation; UI request conformance | fix round, or ContractChangeRequest to the PM |
| port conflict | free port picked per run; server fails health check | retry once on a new port, then report |
| orphaned processes | process registry (process groups / `taskkill /T`) | killed at validator end, on Stop, at exit |
| infinite fix loops | per-agent `max_fix_rounds`; same failure signature 3x | escalate, then PM, then stop and ask |
| two agents editing one file | disjoint `owned_paths` at graph validation; tool-layer refusal; git status check | refused / reverted |
| merge conflict | `git merge` exit code | abort merge, PM assigns owner |
| cloud 402 / 429 | provider layer (`payment` not retried; backoff on 429) | fallback provider if set; else error card, pause |
| local OOM / model crash | provider error (connection / server) | retry via backoff; then escalate that round to cloud |
| malformed JSON from a model | schema validation | one retry quoting the error; then hard error (never a default) |
| deadlock | PM tick | PM replan call; if unresolved, stop and ask |

## What is implemented

Everything above except: Docs/DevOps/Database/Desktop/ML agents use the generic coder loop with
`files` / `command` / `cli_golden` validators (no specialised validators beyond that); the
reviewer's findings are advisory unless marked `high`; cost is tracked in tokens, not money.
