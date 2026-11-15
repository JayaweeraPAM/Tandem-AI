# Agent Graph UI spec (AI Agent Mode, "Team" engine)

Status: the **data model, event wiring and a basic read-only graph** are implemented (`agent_graph_view.py`, `team_run.py`). Everything marked **TODO** is for the UI-polish pass. Keep the dark theme and the left sidebar unchanged.

## 1. Where it lives
AI Agent Mode centre column. A small **Plan | Agents** toggle sits in the status bar (only when Settings > Orchestration > Engine = *Team*). *Plan* is today's step feed; *Agents* is the graph. The right-hand panel (Plan + Run configuration) is unchanged; in Team mode its Plan section shows the approved spec's must-have features and acceptance criteria.

## 2. Data the view consumes (all exist today)
- `GraphState.snapshot()` -> `{agents[], edges[], layers[][], ccrs[], merges[], contracts[]}`. Per agent: `id, role, kind (coder|structured|validator|review|supervisor), model_role (cloud|local|review), state, detail, progress 0..1, tokens, steps, branch, fix_rounds, escalated, mode (mock|real), phase (work|fix|rebind), queued (reason string or ""), owned_paths, validators, deps, task, reports[{validator,passed,mode}]`.
- States: `pending, ready, running, validating, blocked, failed, done, dropped`.
- Events (`orchestrator.events.subscribe(fn)`; also in `.tandem/events.jsonl`). Every event has `t, kind, agent` plus: `agent_state{state,detail}`, `queued{reason}` / `unqueued`, `model_call{role,provider,model,tokens_in,tokens_out,ms}`, `tool{name,target,ok}`, `validation_start{validator,mode}`, `validation{validator,passed,mode,failed[],summary}`, `handoff`, `merge{tag,files}`, `contract{ccr,status}`, `escalation{to}`, `failure{fail_kind,reason}`, `pm{text}`, `message`, `review`, `pipeline{stage}`, `done`.
- Budget: `rt.budget.snapshot()` -> `{steps, cloud_calls, tokens, token_budget, runtime_min, agents{id:{steps,calls,tokens,fix_rounds}}}`.
- Detail artefacts on disk: `.tandem/reports/NNN.<agent>.<validator>.json`, `.tandem/handoffs/<agent>.json`, `.tandem/final_report.md`, git branch `agent/<id>`.

## 3. Layout (implemented: 3.1-3.3; TODO: the rest)
3.1 **PM node** centred at the top. Shows pipeline stage (enhance / analyze / execute / final), budget meter and the last PM decision.
3.2 **Agent nodes** in rows by `layers` (dependency depth). Parallel agents share a row. Node card: role colour dot, id, state badge, model chip (`cloud` / `local`, "escalated" marker), branch name, progress bar, tokens, fix-round counter, and one detail line. When `queued` is set the card shows **"queued: waiting for local model"** in amber.
3.3 **Edges**: arrows from dependency to dependant. Hard = solid, soft = dashed. TODO: animate a dot along an edge when a handoff event fires; colour an edge red while its source is `failed`.
3.4 **Top bar** (TODO): *Spec* and *Graph* buttons (re-open the approval dialogs read-only, or Edit before the run starts), run mode chip (Review / Auto-run), budget meter (tokens used / budget, cloud calls, minutes), **Pause** (finish current step then wait) and **Stop** (kills every process tree, keeps branches).
3.5 **Node click -> detail drawer** (basic version implemented: state, task, owned paths, validators, last results). TODO tabs: *Stream* (model output from the Model Monitor filtered by agent), *Validation* (per-endpoint / per-check table from the report JSON), *Diff* (`git diff base...agent/<id>`, open in the existing Diff View), *Contract* (CCRs the agent filed and the PM's decision), *Message box* (writes to the agent's inbox via `GraphState.post_message(agent, text, "user")`).
3.6 **Approval dialogs**: spec dialog (implemented: editable JSON text + Approve / Cancel; TODO: a form with feature/criteria lists, assumptions called out) and graph dialog (implemented: agent list + edges + critique summary; TODO: add/remove agent, change model_role, drag edges).
3.7 **Final report view** (TODO): render `.tandem/final_report.md` when the run ends, with one-click rollback buttons per `checkpoint-NN-<agent>` tag (`Repo.rollback`).

## 4. Behaviour rules
- The view never calls a model and never mutates the graph except through `GraphState` methods (`post_message`, `reopen`) behind explicit buttons (TODO).
- Updates are coalesced: events go into a thread-safe queue, the UI thread drains it at ~4 Hz and redraws only changed nodes.
- Every string shown is already redacted by `events.emit`; the view must not read keys from anywhere.
- Narrow window (<1200 px): graph scrolls inside its canvas; the detail drawer replaces the right panel.
- Empty state: "Team mode: describe what you want built. The Enhancer will turn it into a spec for you to approve."

## 5. Colours (existing theme tokens)
pending `TEXT_TERT`, ready `TEXT_SEC`, running `BLUE`, validating `PURPLE`, blocked `ORANGE`, failed `RED`, done `GREEN`, dropped dim. Role dots: planner-type (cloud) agents purple, coder-type (local) blue, validator/review green.

## 6. Acceptance for the polish pass
1. Running the notes-app scenario with the scripted model shows PM + architect/backend/frontend/qa with state changes in real time and the "queued: waiting for local model" text while two local agents compete.
2. Clicking a node shows its validation table with the failing check names.
3. Stop mid-run leaves no python/chromium processes and the graph shows `stopped`.
4. No frame takes >50 ms on a 12-agent graph.
