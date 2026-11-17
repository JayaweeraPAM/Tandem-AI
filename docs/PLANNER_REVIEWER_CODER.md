# Planner / Reviewer / Coder (trio) design

Status: **Approved with changes (2026-11-17).** Baseline tag `pre-trio`. Phases run one at a time; each stops at its exit gate for a report.
Extends `docs/MULTI_AGENT_DESIGN.md` (orchestrator) and `docs/AGENT_GRAPH_UI_SPEC.md` (Agent Map).
Where this document conflicts with them, this document wins (see §2).

---

## 1. What exists today

| Area | Module(s) | What it does now |
|---|---|---|
| Pipeline | `orchestrator/enhancer.py`, `analyst.py`, `pm.py`, `runner.py` | Enhancer -> Analyst critique -> AgentGraph -> PM state machine -> integrate -> done-check. Planner failures use the error card (Retry / Stop), never a default plan. |
| Agents | `agent_runtime.py`, `spawn.py`, `templates/roles.json` | One agent = one role (backend, frontend, qa, ...). `coder` kind runs the tool loop on the local model. Sub-tasks to depth 2, max 8 agents. |
| Isolation | `worktrees.py` | git worktree + branch per agent, merge on validator pass, checkpoint tags, rollback. `owned_paths` enforced in the tool layer + git-status revert. |
| Contracts | `contracts.py` | `contracts/openapi.json`, `api_checks.json`, `ui_checks.json`, `runtime.json`; versioned by `contracts/VERSION` + git tag; `ContractChangeRequest` handled by the PM. |
| Scheduler | `scheduler.py` | `Scheduler.run(provider, priority, agent, fn)`. One `local` lane (cap 1) shared by all local providers; one lane per cloud provider (cap 3). Priority PM 0 / escalation 1 / fix 2 / normal 3. **Blocking threads; no aging; no runner/io pools; no cancellation of a running generation.** |
| Budgets | `budget.py` | Run-wide limits + per-agent `max_steps`, `max_model_calls`, `max_fix_rounds`; pause and ask on hit. |
| Events | `events.py`, `trace.py`, `monitor.py` (`bus.*`) | JSONL event log + in-process bus feeding Agent Map and Model Monitor. |
| Validators | `orchestrator/validators/` | `files`, `contracts`, `build`, `unit_tests`, `http_api` (live server + schema), `ui_smoke` (Playwright), `cli_golden`, `command`. Code only, real exit codes. |
| Solo file loop | `agent_core.py` `_run_file_mode`, `file_mode.py`, `reply_parse.py` | One file per model call ("only the complete file in one code block"), salvage, degenerate/base64/runaway cutoff, continuation after `length`, temperature ladder, Brain fallback. |
| Write safety | `write_guard.py` | Atomic writes, backups in `.tandem/backups`, refuses empty/truncated/placeholder/base64/shrink >30 % of a verified file. |
| Code checks | `step_check.py`, `lint.py` | Per-step acceptance checks; cross-file lint (CSS parser, undefined vars, JS selectors vs HTML, classList vs CSS, contrast, fonts). Route links like `/order` are no longer treated as files. |
| Browser verify | `verifier.py` | Engine-run headless Chromium at 375/768/1024/1440, pass/fail table, stack-trace -> lint mapping, fix routing. |
| Reviewer step (new) | `agent_core._review_checks` | After 2 failed fix rounds (or a no-change rewrite) a cloud Reviewer reads the file + failed checks: `accept` finishes the step, `fixes` drive one guided Coder rewrite; then the Planner replans. |
| UI | `agent_map.py`, `model_monitor.py`, `team_run.py` | Agent Map node per agent (state, model, tokens); Model Monitor with parse/guard/done_reason events. |

What does **not** exist: per-agent Planner/Reviewer/Coder roles, FileSpecs, DesignSpec, wireframes,
validator *agents* (validators are code only), actors/mailboxes, resource pools beyond model lanes,
private per-agent memory stores, pinned contract versions, Resources panel.

---

## 2. Conflicts with existing docs and how they are resolved

| # | Existing text | This design | Resolution |
|---|---|---|---|
| C1 | MULTI_AGENT §4: one agent = one role; `coder` kind drives a tool loop | Sub-agent = Planner + Reviewer + Coder; Coder never uses tools, only returns one file | Trio wins. The tool loop survives only as a fallback for non-file work (shell commands) run by the engine on the Reviewer's request. |
| C2 | §1: Enhancer + Analyst + PM | Project Lead | Project Lead = Enhancer + Analyst + PM merged into one role/prompt (`project_lead.md`); the three modules stay as stages of it. |
| C3 | §7: validators are code; QA agent is "cloud only on failure" | Validators are trio sub-agents; execution is still code | Both: Validator sub-agents *plan and write* tests; the existing `orchestrator/validators/*` become the engine **runners** that execute them. Only executed evidence passes anything. |
| C4 | §7: after 2 fix rounds escalate to cloud model, then PM | After 2 rounds: Reviewer patches / splits spec / asks its Planner; Project Lead only for cross-agent issues | Trio wins. Cloud escalation of the Coder becomes "Reviewer patches it itself". |
| C5 | §9: PM is one thread ticking; agents each on a thread with blocking `Scheduler.run` | Async actors, mailboxes, resource pools, no hold-and-wait | Trio wins. Scheduler is rewritten as pools (§9); PM tick becomes the Project Lead actor. |
| C6 | §10: context pack includes contract digest, PROJECT_NOTES tail, last 6 turns | Coder sees only one FileSpec + code-built context_pack | Trio wins for the Coder. Planner/Reviewer keep a §10-style pack built from their *own* memory only. |
| C7 | §2: shared `PROJECT_NOTES.md` appended by PM | No shared mutable state | PROJECT_NOTES becomes a published, versioned snapshot written only by the Project Lead. |
| C8 | Contracts versioned but agents read `contracts/` live | Readers pin a version | Trio wins: `contracts/v<N>/` immutable dirs + `contracts/CURRENT` pointer. |
| C9 | AGENT_GRAPH_UI_SPEC: node = agent with one model | Node = sub-agent with three role dots, lanes line, tabs | Extended (§12). Existing layout 3.1–3.3 stays. |
| C10 | Solo loop: Planner replans after an acceptance failure | Planner only for structural problems | Trio wins. Format/protocol failures never leave the Coder/Reviewer pair (already true in file mode). |

---

## 3. Hierarchy and the one-way chain

```
                    Project Lead (cloud, rare)
          brief/contracts │            ▲ handoffs, reports, replan requests
     ┌────────────────────┼────────────┴───────────────┐
     ▼                    ▼                             ▼
 Sub-agent A          Sub-agent B                Validator V
 Planner ─► Reviewer ─► Coder (local)    Planner ─► Reviewer ─► Coder
    ▲          │  ▲       │                 ▲          │           │
    └─evidence─┘  └─file──┘                 └──────────┴──engine runners (code)
```

- **Project Lead**: enhance request, decide tier + team, write contracts and briefs, final acceptance. No Coder; never addresses any Coder.
- **Sub-agent** = Planner + Reviewer + Coder, with private memory, worktree/branch, `owned_paths`, budget, status. Types `builder` | `validator`.
  - **Planner**: brief -> internal plan (units, ordered file list, risks); UI owners also draw wireframes + regions JSON. Called at start and on structural replans only.
  - **Reviewer**: Spec Director + Code Reviewer. Wireframes -> DesignSpec -> FileSpecs; sends exactly ONE FileSpec at a time; reviews; decides next. The only role that talks to its Coder.
  - **Coder**: local model. One FileSpec in, one complete file out.
- **Coder isolation (enforced in code):** `coder_prompt.build(filespec, fix_list=None, current=None)` takes *only* those arguments. It has no access to goal, plan, wireframes, Planner text. Test: build a prompt from a FileSpec whose sibling objects contain sentinel strings; assert none appear.
- Results flow up only: Coder -> Reviewer -> Planner -> Project Lead. The Reviewer forwards *summaries + evidence*, never raw Coder output, to the Planner.

### Models
Settings role defaults: `project_lead` and `planner` share the big cloud model; `reviewer` separate; `coder` local; optional `vision`. Per-sub-agent override table `{agent_id: {role: model}}`. Effective model per role shown on every Agent Map node.

### Tier collapse (config, `templates/tiers.json`)
| tier | team | roles |
|---|---|---|
| Simple | 1 sub-agent | Planner+Reviewer merged into one cloud call per stage; review only on check failure |
| Normal | as Project Lead decides | separate Planner/Reviewer only for UI- and API-owning agents; others merged |
| Premium | up to `max_sub_agents` (8) | full trios everywhere; Reviewer reviews every file |

---

## 4. Project Lead stage

Output `ProjectPlan`: enhanced spec (features, stack, acceptance criteria, assumptions, ≤3 blocking questions), `mode: single|multi`, tier, team (`SubAgentDef[]`: id, type, goal, owned_paths, dependencies, contracts provided/consumed, tier bar, budget) chosen from project type (templates are hints, not fixed lists). Multi-agent: **contracts first** (OpenAPI, DB schema, env/ports, shared types, component props) as `contracts/v1/`. Changes only via `ContractChangeRequest`.
Approval gate: plan, team, wireframes (editable). Auto-run skips the stop, still persists. Everything under `.tandem/`.

---

## 5. ASCII wireframes (UI-owning Planner)

Per page × state (default, empty, loading, error, menu/modal open) × breakpoint (desktop ~100 cols, tablet ~70, mobile ~40): box-drawing canvas, every region labelled `[ID]`, size notes (`w:25%`, `h:auto`), explicit order/alignment, `(btn: Label)` interactive marks, legend, intent notes.
Each block ships with **regions JSON** (`id, parent, layout: row|col|grid(n), order, size, align, responsive_behavior, interactive, content_notes`). JSON is the machine truth. **No code ever parses ASCII.**

---

## 6. Reviewer: spec first, then one file at a time

1. **DesignSpec** (UI): tokens (hex + role, light/dark), type scale + font stacks, 8 px spacing scale, radii, shadows, z-index, motion; grid/container widths; breakpoints; per-component exact paddings/gaps/fonts/borders/states; 44 px targets; a11y. Contrast is **computed in code** (`lint.contrast`); failing pairs are sent back to the Reviewer to fix before any FileSpec goes out.
2. **LayoutAssertions** from regions JSON: order, containment, columns per breakpoint, width ratios ± tolerance (per-region override, default ±5 %), visibility. Markup FileSpecs require `data-region="<id>"`.
3. **FileSpec** `{path, purpose, depends_on, must_contain, exact_values, behavior, forbidden, context_pack, acceptance_checks}`. `context_pack` is built by code (class/id inventory of verified files, token names, routes) — the existing `file_mode` context builder generalised.
4. **Loop** (per sub-agent, strictly one file in flight):
   1. Coder gets ONE FileSpec (file mode prompt).
   2. Engine: write guard + backup, syntax, cross-file lint, token-only styling, `must_contain`, no placeholders.
   3. Checks pass -> Reviewer gets FileSpec + file + check report -> `approve` | numbered `fixes` with file:line. Trivial files may skip LLM review when all checks pass (per-tier switch; Premium always reviews).
   4. `fix` -> Coder gets same FileSpec + fix list + current file -> full corrected file. Max **2** rounds, then Reviewer: patch itself (small) / split the FileSpec / `ReplanRequest` to its Planner (structural only; never format/protocol).
   5. Approved -> `verified` + **LOCKED** (write guard refuses writes to locked paths unless an open `ChangeRequest` names them).
   6. Next FileSpec. After the last file: verifier gates (§8).

This replaces today's `_run_file_mode` fix loop; the new `_review_checks` becomes step 3's Reviewer call.

---

## 7. Validators are sub-agents

- **Validator Planner**: from contracts, acceptance criteria, regions/assertions, DesignSpec (not builder code) -> `TestPlan` (scenarios, expected, edge + abuse: auth failure, cross-user access, bad input; layout/behaviour per breakpoint).
- **Validator Coder**: test files one at a time (API tests, Playwright specs, fixtures, seeds) in its own `owned_paths` (`tests/<validator_id>/`).
- **Validator Reviewer**: coverage vs plan, real assertions, every route, negatives, no always-pass; **vacuous-test guard** (run against a stub/broken target where cheap; must fail). Interprets results.
- **Execution = code**: existing `http_api`, `ui_smoke`, `unit_tests`, `build`, plus new `layout`, `style`, `axe` runners. Raw evidence only.
- **Independence**: reads contracts, published summaries/handoffs, running system. Not builders' memory or tests. May read built source only while diagnosing a failure (logged).
- Outputs `ValidationReport` + `Ticket`s (exact evidence, owner). Owner's Reviewer -> FileSpec/ChangeRequest -> validator re-runs.

---

## 8. Verification gates (evidence over opinion)

| gate | how | evidence |
|---|---|---|
| layout | Playwright measures every `[data-region]` per breakpoint vs LayoutAssertions | pass/fail table, measured px, screenshots |
| style | computed styles vs tokens; contrast; focus-visible; targets ≥44 px; reduced-motion | table |
| behavior | scripted interactions; backend start/health; every contract route + schema; unit tests | existing `http_api`/`ui_smoke` reports |
| vision (optional) | screenshots + wireframe + DesignSpec to a Vision model | critique; **if no Vision model: "skipped: no vision model"**, never faked |

Failures go to the owning Reviewer verbatim (`[CARD-GRID] expected 3 columns at 1280px, measured 1`). Project Lead's final report lists passed / skipped (why) / failed from evidence tables. `verifier.py` is extended, not replaced.

---

## 9. Concurrency: actors + resource pools (non-blocking)

### 9.1 Actors
Each sub-agent (and the Project Lead) is an `asyncio` task with a mailbox (`asyncio.Queue`) and a persisted state machine. Lanes `planner`, `reviewer`, `coder` each may hold one pending job. Model/HTTP calls run via `asyncio.to_thread` / async provider streams inside a pool slot. The Tk UI keeps its `queue.SimpleQueue` bridge.

### 9.2 Pools
| pool | default capacity | holds |
|---|---|---|
| `local_gpu` | 1 (`OLLAMA_NUM_PARALLEL`-aware) | Coder generations; any role the user put on the local model |
| `cloud:<provider>` | 3 concurrent; token bucket rpm/tpm per provider | Planner, Reviewer, Project Lead, Vision |
| `runner` | `min(cpu_count-1, 4)`, refuses new jobs if free RAM < 1.5 GB | servers, builds, tests, browsers |
| `io` | 8 | file, git, SQLite writer queue |

Rules: a job acquires **exactly one** slot and releases it before requesting another (instrumented: `Pool.acquire` asserts the caller task holds no other slot; violation = test failure / logged error in production). Saturation of one pool never blocks another. No global lock; cross-agent communication only via bus messages (`Handoff`, `Ticket`, `ContractChange`, `Status`).

### 9.3 `local_gpu` scheduling
Priority score = `base[class] + aging_per_s × wait_s`; classes: critical-path blocker 30, validator re-run after fix 20, normal build 10. Shorter FileSpecs may jump ahead only within `shortjob_window` positions. UI shows position + ETA (rolling mean of recent generation time × position). `keep_alive` held for the run; no model swap. Stop/replan cancels queued jobs immediately and aborts the running stream (provider stream close). Three timeouts per Coder job: total (300 s), **first token** (30 s) and **idle stream** (20 s without a chunk). Any one fails the job fast, closes the stream, releases the slot, then the normal retry/escalate policy applies. Circuit breaker per provider/model (N failures in window -> open for cooldown).

### 9.4 Keep every role busy
- **Pipelining:** while Coder writes file N, Reviewer pre-drafts FileSpec N+1 (prose, values, checks) on a cloud slot. After N is approved, code fills `context_pack` and compares the inventory hash the pre-draft assumed; on mismatch only affected fields are regenerated; wasted tokens counted. Pre-draft depth = `predraft_window` (1).
- **Cross-agent:** other agents' Planners/Reviewers, validator runners and the Project Lead progress on their own pools meanwhile.
- **Dependency waits:** an agent blocked on a handoff does independent units first (mock-backed scaffold, tokens, test plans, docs); `waiting` (zero model calls) only when none remain.

### 9.5 Failure isolation
Backoff sleeps happen with no slot held. 429/402 -> that provider pool enters cooldown + error card; other providers continue. Crashed actor restarts from persisted state (stage, file queue, pending job ids); jobs carry ids and are idempotent. Global budgets are atomic counters checked without locks held across calls.

---

## 10. Memory isolation

- Per sub-agent store `.tandem/agents/<id>/memory.jsonl` (append-only: brief, plan, decisions, file queue/status, rolling summary, issues, handoffs) + owner-run compaction to `memory.snapshot.json`. Single writer = the owning actor. Any other actor's read is refused and logged (enforced by a `MemoryStore` handle bound to the owner id).
- Published (only cross-agent reads): `.tandem/published/<kind>/<id>/v<N>.json` — contracts, handoffs, validation reports, public status. Write temp, `os.replace`; readers pin `vN`.
- Contracts: `contracts/v<N>/` + `CURRENT`. Agents keep their pin. Breaking change -> `ContractChange` message; agent finishes in-flight file, then rebases (re-pins, Reviewer reissues affected FileSpecs). Non-breaking -> applied at next FileSpec boundary. No contract lock.
- SQLite (events/metrics): WAL, short transactions, one writer queue per DB on the `io` pool, never held across a model call. Context-pack reads are plain file reads.

---

## 11. Schemas and prompts

Validated JSON (pydantic-style dataclasses in `orchestrator/schemas.py`; one retry quoting the validation error, then hard error; never act on unvalidated output):
`ProjectPlan, SubAgentDef, WireframeSet, LayoutAssertions, DesignSpec, FileSpec, CoderResult, FileReview, ChangeRequest, ContractChangeRequest, Handoff, Ticket, TestPlan, ScenarioResult, ValidationReport`, plus `ReplanRequest`, `PoolJob`.

Prompt files in `prompts/` with Reload (Settings): `project_lead.md`, `planner.md` (worked desktop + mobile ASCII + regions JSON example), `reviewer_spec.md` (wireframe -> DesignSpec -> FileSpecs with exact CSS examples), `reviewer_code.md`, `coder.md` (tiny, imperative, 7B-friendly; today's `coder_assist` file-mode text), `validator_planner.md`, `validator_reviewer.md`; per-project-type templates in `templates/`. Few-shot example per schema in `prompts/examples/`.

---

## 12. UI (extends AGENT_GRAPH_UI_SPEC.md)

- **Node** = sub-agent: three role dots (P/R/C) with model name + state, type badge (Builder / Validator `12/15 scenarios`), current file or scenario, file queue chips (pending / written / reviewing / verified / locked), tokens per role, lanes line `Planner: planning (cloud) | Reviewer: reviewing file 3 | Coder: queued #2 (est. 40s)`, waiting reason.
- **Node tabs:** Plan · Spec (wireframes + DesignSpec swatches, or TestPlan) · Files · Transcript (3 columns P/R/C) · Evidence · Memory (read-only view of that agent's snapshot).
- **Wireframes viewer:** monospace per page × breakpoint, editable before approval.
- **Resources panel** (Model Monitor tab, below System performance): `local_gpu: busy by Backend / queue: Frontend, Validator`, cloud in-flight vs limit + cooldowns, runner slots, per-agent queue wait.
- **Model Monitor:** one-way flow markers per sub-agent (P->R, R->C, C->R, R->P, ->Lead).
- **Settings:** role model pickers, per-sub-agent override table, tier collapse rules, "LLM review every file" per tier, pool capacities/timeouts/weights (§15). Warning when Planner/Reviewer share the local model ("cloud roles recommended for parallelism").

---

## 13. Tests (mock models with injected latency)

1. Coder prompt never contains Planner/goal/wireframe sentinels.
2. One file in flight per agent; LOCKED files refuse writes without a ChangeRequest.
3. Regions JSON -> assertions pass on a correct page, fail with measured values on a broken one.
4. Validator independence (memory read refused) + vacuous-test guard catches an always-pass test.
5. Agent A holds `local_gpu` 60 s (simulated clock); Agent B's Planner and Reviewer start < 200 ms, validator runner executes concurrently.
6. Fairness, aging (no starvation), critical-path priority, cancellation of queued + running jobs.
7. Instrumented no-hold-and-wait.
8. 5 concurrent writers: no corruption, cross-reads blocked and logged.
9. Contract rebase: pinned version survives a bump; breaking change rebases after the in-flight file.
10. Pre-draft reused on matching inventory hash, invalidated (partially) on mismatch; wasted tokens counted.
11. Provider 429 / hang pauses only its agents; crashed actor resumes from disk.
12. Simple vs Premium measured in cloud calls.
13. Shared-local-model warning shown and contention visible.
14. E2E (mock + one real run each): (a) Kiln Coffee landing page, single sub-agent; (b) Notely (Backend, Database, Frontend, API Validator, UI Validator). Report tokens per role, pool utilization, queue wait, idle time, wasted pre-draft tokens, cloud calls per role.

---

## 14. Migration plan (each phase shippable, solo mode keeps working)

| phase | work | reuses |
|---|---|---|
| M0 | Schemas + prompt files + `coder_prompt.build` isolation test | `file_mode`, `coder_assist` |
| M1 | **Solo trio**: the existing solo engine becomes one sub-agent. Planner = today's planner; Reviewer issues FileSpecs and reviews; Coder = file mode. Replace `_run_file_mode` fix loop; LOCKED files in `write_guard`. | `_run_file_mode`, `_review_checks`, `step_check`, `lint` |
| M2 | DesignSpec + wireframes/regions + `data-region` + layout/style gates | `verifier.py`, `lint.contrast` |
| M3 | Pools + async actors replacing `Scheduler.run`; cancellation, aging, breakers, Resources panel | `scheduler.py` priorities, `events.py` |
| M4 | Private memory + published snapshots + pinned contracts | `contracts.py`, `handoff.py` |
| M5 | Project Lead (merge Enhancer/Analyst/PM prompts), teams of trios, tier collapse | `pm.py`, `analyst.py`, `spawn.py` |
| M6 | Validator trios on top of existing validators-as-runners; tickets; vacuous guard | `orchestrator/validators/*` |
| M7 | Pipelining (pre-draft N+1), UI tabs/viewers, metrics, E2E runs (Kiln, Notely) with measured numbers | `agent_map.py`, `model_monitor.py` |

Settings switch `engine = solo | team_v1 | trio`, **default `solo` until the M7 gate passes**. The engine is also selectable per run (composer dropdown / `run(engine=...)`) so the same goal can be A/B compared; every run records its engine in the metrics.

### 14.1 Baseline and metrics (M0)

`tools/bench.py` runs a goal headlessly N times and writes JSON. Baseline: current **solo** engine, Kiln Coffee goal, Simple tier, 3 runs -> `docs/baseline_solo.json`. Metrics per run:
`cloud_calls{role}`, `cloud_tokens{role}`, `coder_calls`, `coder_tokens`, `wall_s`, `files_written`, `files_rewritten` (a verified file written again), `verifier_defects` (failing rows found by the browser verifier/lint over the run), `final_pass` (final verifier gate). Every later phase reports the same metrics plus the delta vs the baseline mean.

### 14.2 Exit gates (a phase starts only when the previous gate passes and the report is delivered)

Rollback for every phase: `git reset --hard <previous phase tag>` (tags `pre-trio`, `trio-m0` ... `trio-m7`); the `solo` engine is untouched until M7, so rollback never loses the working product.

| phase | gate (all must pass) | why these numbers |
|---|---|---|
| M0 | schemas validate their few-shot examples (15/15); Coder prompt sentinel test passes (0 leaks); baseline JSON has 3 runs with every metric; full existing test suite green | M0 adds no behaviour; it only proves the contracts and the measuring stick |
| M1 | trio(Simple) on Kiln, 3 runs: `final_pass` ≥ baseline pass count; cloud calls ≤ 1.5× baseline mean; cloud tokens ≤ 1.5× baseline; **verified files overwritten without a ChangeRequest = 0**; fix rounds per file ≤ 2; **Stop cancels a real Ollama generation in ≤ 2 s** (measured, median of 5); first-token / idle timeouts fire in tests within +1 s of their setting; solo tests unchanged | Simple tier adds a review call per file, so some cloud overhead is expected; 1.5× caps it. 2 s cancel = one stream read timeout + process cleanup; beyond that the user sees Stop "not working" |
| M2 | regions->assertions: correct fixture page 100 % pass, broken fixture fails with measured px; contrast pairs < 4.5 never reach a FileSpec; Kiln trio 3 runs: `verifier_defects` at final ≤ baseline, `final_pass` 3/3; cloud tokens ≤ 1.8× baseline | DesignSpec + wireframes cost tokens up front; the payoff must show as fewer final defects |
| M3 | scheduler simulator (3–5 agents, mixed lengths): no starvation, lowest-priority max wait ≤ 3× its mean job length × agents, critical-path agent served first in 100 % of contested picks; 60 s local hold -> other agent's cloud jobs start < 200 ms; no-hold-and-wait instrumentation 0 violations over the test suite; solo engine unaffected | bounded wait is what "no starvation" means in numbers; 200 ms is "immediate" for a UI |
| M4 | 5 concurrent writers × 1000 entries: 0 corrupt lines, 0 successful cross-reads; pinned contract survives a bump; breaking change rebases after the in-flight file in 3/3 runs | isolation has to be exact, so the targets are zero |
| M5 | Notely plan produced with 5 sub-agents in ≤ 3 Lead calls; Simple vs Premium cloud calls differ as configured (Simple ≤ 0.5× Premium); Kiln still meets the M2 gate | Lead must stay "called rarely" |
| M6 | vacuous-test guard catches 3/3 seeded always-pass tests; every contract route covered in the API TestPlan; validator reads of builder memory = 0 | validators are worthless if they can pass vacuously |
| M7 | Notely E2E: all validators green, pool utilization and idle time reported; pre-draft reuse rate reported; Kiln trio meets every earlier gate; A/B table solo vs trio over 3 runs each. Only then may the default switch from `solo` | the default changes only on evidence |

### 14.3 Scheduler simulator (required before M3 ships)

`tests/test_sched_sim.py`: discrete-event simulation of `local_gpu` with 3, 4 and 5 agents, job lengths drawn from {10, 30, 90} s, classes mixed. Reports per-class mean / p95 / max wait. Defaults (30/20/10, aging 0.2/s) are kept only if the M3 gate numbers hold; otherwise the simulator's best setting is proposed with numbers.

### 14.4 Real-model checks

Stop/cancel latency against a real Ollama generation is measured at M1 (`tools/cancel_probe.py`: start a long generation, Stop after 5 s, time until the stream is closed and Ollama reports no active generation). If it cannot be measured on the build machine, the gate is handed to the user with the script.

---

## 15. New defaults (all configurable in Settings)

| setting | default |
|---|---|
| `pools.local_gpu.capacity` | 1 |
| `pools.cloud.<provider>.concurrency` | 3 |
| `pools.cloud.<provider>.rpm` / `tpm` | provider-specific; 60 rpm / 200k tpm fallback |
| `pools.runner.capacity` | `min(cpu-1, 4)`; min free RAM 1.5 GB |
| `pools.io.capacity` | 8 |
| `sched.weight.critical_path` / `validator_rerun` / `normal` | 30 / 20 / 10 |
| `sched.aging_per_s` | 0.2 |
| `sched.shortjob_window` | 2 positions |
| `timeouts.coder_job_s` | 300 (total) |
| `timeouts.coder_first_token_s` | 30 |
| `timeouts.coder_idle_stream_s` | 20 |
| `timeouts.cloud_job_s` | 120 |
| `timeouts.runner_job_s` | 180 |
| `breaker.failures` / `window_s` / `cooldown_s` | 3 / 120 / 60 |
| `cooldown.429_s` | `Retry-After` or 30 |
| `predraft_window` | 1 file |
| `review.max_fix_rounds` | 2 |
| `review.llm_every_file` | Simple off / Normal off for trivial / Premium on |
| `review.trivial_max_lines` | 40 |
| `reviewer.patch_max_lines` | 30 |
| `layout.width_tolerance` | ±5 % default; overridable per region (`LayoutAssertions.regions[id].tolerance`) |
| `layout.position_tolerance_px` | 4 |
| `style.min_contrast` / `min_target_px` | 4.5 / 44 |
| `team.max_sub_agents` | 8 |
| `lead.max_blocking_questions` | 3 |
| `memory.compact_every` | 50 entries |
| `schema.retries` | 1 |

---

## 16. Marked gaps / open questions

- **G1** Vision review needs a configured vision model; none is assumed. Skipped and reported otherwise.
- **G2** Real concurrency on `local_gpu` > 1 depends on Ollama `OLLAMA_NUM_PARALLEL` and VRAM; untested on 8 GB.
- **G3** Aborting a running Ollama generation relies on closing the HTTP stream; some providers keep computing server-side.
- **G4** Moving from threads to asyncio touches every provider call; M3 is the riskiest phase and keeps a thread-pool shim.
- **G5** Vacuous-test guard only where a stub target is cheap (HTTP contract mock, static page); not for DB/ML.
- **G6** Tk UI stays single-threaded; actor events reach it through the existing queue drain (no change to the UI model).
- **G7** Wireframe editing is text-only (no drag editor).
- **G8** Measured utilization numbers will exist only after M7 E2E runs; none are claimed here.
- **G9** AGENT_GRAPH_UI_SPEC polish items (graph view) remain open and are folded into M7.
