# Tandem AI — Design Intelligence & Visual QA upgrade

Phase 1 (audit) and Phase 2 (architecture) of the master upgrade brief.
Nothing in the codebase has been changed yet.

## Phase 1 — Codebase audit

**Framework / shape.** Python 3 desktop app, CustomTkinter (`app_shell.py`, `titlebar.py`
`VIEWS = [AI Agent Mode, Diff View, Model Monitor, Editor, Terminal]`), plus an optional web UI
(`webbridge.py`, `webui/`). No backend service; everything runs in-process with worker threads.

**Agent coordination.** `agent_core.py` (~134 KB) is the engine: `generate_plan` → per-step
`_run_step` / `_run_attempt` → `_produce_file` (Coder) → `_review_checks` → `_run_verify_step`
→ `_route_fixes` → `fixer.Fixer` ladder. `orchestrator/` holds the newer multi-role graph
(pm, analyst, runner, scheduler, budget, contracts, validators), `trio/` the Planner/Coder/Reviewer
prompt trio. Role → provider/model resolution and retry/fallback live in `llm.call_role`;
providers in `providers.py` (Ollama, OpenAI-compatible, Anthropic). Every call is reported on the
`monitor.MonitorBus` with token counts, which is what Model Monitor and token tracking read.

**What the brief asks for that already exists** (so it must be extended, not built):

| Brief section | Already implemented in |
| --- | --- |
| 3A Design intelligence | `design_intel.py` (ui-ux-pro-max skill search), `design_brief.py` (palette, fonts, contrast repair, component values, content spec) |
| 3B Design system generator | `design_brief.root_css` / `theme_css` / `apply_tokens` / `token_names` — real tokens injected into every coding step |
| 3C Visual planning | `agent_core.generate_plan`, `validate_components`, `plan.py`, living plan + replan |
| 4 Visual QA (browser) | `verifier.py` — Playwright, local HTTP server, 4 viewports (375/768/1024/1440), real clicks, hamburger/menu flow, console errors, failed requests, horizontal overflow, hidden-forever elements |
| 4 objective measurement | `design_lint.py` (computed CSS + pixel contrast via CDP), `lint.py` (HTML/CSS/JS static), `step_check.py`, `buildcheck.py` |
| 4 vision review | `vision.critique` (rubric, returns scores + selector/property fixes) wired in `agent_core._critique` |
| 5 Asset intelligence | `images.py` — 6 providers, licence handling, candidate scoring, pixel contrast against text, local download, fallback SVG, alt text, `markup_block`; `lint.RANDOM_IMG` blocks invented URLs |
| 6 Component consistency | `design_lint`, `lint` dedupe/undefined checks, `autofix.dedupe_css`, `design_brief.COMPONENT_VALUES` |
| 7 Feedback loop | `_run_verify_step_inner` → `_reviewer_diagnose` → `_route_fixes` → `fixer` with bounded budgets (`MAX_CODER_EDITS`, `MAX_LADDER_REFRESH`) |
| 8 Structured feedback | `lint.Finding` + verifier `Row`/`Report` |
| 12 Diff viewer | `diff_view.py`, per-file accept/reject, `write_guard.py` |
| 14 Security | `permissions.py`, `write_guard.py`, `redact.py`, trusted folders, safety limits (`RunState`, `enforce_limits`) |
| 16 Tests | 70 files in `tests/`, incl. `test_verify_loop`, `test_verify_click`, `test_critique`, `test_images`, `test_design_lint` |

So the platform is already design-aware and visually validating. The upgrade is therefore
**seven concrete gaps**, not a new subsystem.

## Phase 2 — Proposed architecture (gaps only)

**G1 — Vision calls are off the books.** `vision.ask` calls `provider.chat` directly, bypassing
`llm.call_role`: no monitor-bus event, no token/cost accounting, no retry or fallback, no cooldown.
→ Route vision through a new `"vision"` role in `llm.py` so the Model Monitor and the token/cost
tracker see every screenshot call. *(Brief §11, rule 4.)*

**G2 — No change detection on screenshots.** `_critique` re-sends full-page PNGs at 375 and 1440
on every verify round, even when nothing visual changed, and never compresses them.
→ New `visual_cache.py`: SHA-256 per screenshot, keyed by (viewport, workspace); unchanged hash
reuses the previous critique result. Downscale to a max width and encode JPEG before sending.
Honours existing `critique_rounds` setting; add `vision_max_width`, `vision_jpeg_quality`.

**G3 — No model capability check.** `vision.configured()` only checks a provider+model are set, so
a text-only model gets images and fails mid-run. → Cache a one-time capability probe result and
skip with a clear reason instead of burning the call. *(Rule 4.)*

**G4 — No quality scorecard.** Vision scores are logged to the terminal and discarded; nothing
reports functional / visual / technical / accessibility separately. → New `quality.py` that
assembles four scores **only from evidence already collected** (verifier rows, lint findings,
build result, design_lint contrast/tap-target data, image results, vision rubric), each score
carrying the checks that produced it, written to `.tandem/quality.json` in the workspace. No
invented numbers, no single blended score.

**G5 — Viewport set is width-only and fixed.** `verifier.VIEWPORTS` is four widths; the brief wants
375×812, 390×844, 768×1024, 1366×768, 1920×1080. → Make viewports (width, height) pairs,
configurable in Settings, defaulting to the brief's five. Touches `verifier.verify`, `screenshots`,
`design_lint.check` call sites.

**G6 — No visual regression.** Nothing compares before/after. → Store per-viewport screenshot
hashes plus a cheap perceptual difference ratio in `visual_cache`; flag only changes above a
threshold so render noise is not reported as a regression. *(Scenario E.)*

**G7 — New data is not visible in the UI.** → Add one view, `"Visual QA"`, to `titlebar.VIEWS`
(sixth entry) containing four stacked panes: current design specification, latest screenshots per
viewport with before/after toggle, detected issues by category/severity, and the quality
scorecard with its evidence. Existing five views untouched; the asset list renders inside the same
view rather than adding a seventh tab, to avoid overloading the rail.

**Not changing:** the planner/coder/reviewer orchestration, model routing, workspace write guards,
diff accept/reject, or any existing settings key. All new settings are additive with defaults that
reproduce today's behaviour.

**New tests:** `test_visual_cache.py` (hash reuse, threshold), `test_quality.py` (scores derive
only from supplied evidence, missing evidence → "not measured", never a fabricated pass),
`test_vision_role.py` (capability skip, monitor event emitted), `test_viewports.py`,
`test_visual_qa_ui.py` (view renders, existing views intact).

## Suggested build order

1. G1 + G3 (vision role, capability probe) — smallest, unblocks accounting.
2. G2 + G6 (`visual_cache.py`) — the token saving.
3. G5 (viewport pairs).
4. G4 (`quality.py`).
5. G7 (Visual QA view).
6. Full `tests/` run + a real browser run on Scenario A (coffee shop) and D (broken image).

---

# Implementation notes (built 2026-11-20)

All seven gaps are implemented. What landed, and the new configuration.

## New modules

| File | What it does |
| --- | --- |
| `visual_cache.py` | Screenshot hashing, downscale + JPEG encode before sending, perceptual difference with a noise floor, per-workspace state in `.tandem/visual.json` |
| `quality.py` | The four scores from collected evidence only; `.tandem/quality.json` |
| `visual_qa_view.py` | The desktop app's Visual QA view |
| `webui/js/visualqa.js` | The web UI's Visual QA view (+ `Api.visual_qa` in `webbridge.py`) |

## Changed behaviour

* **Vision calls are tracked.** `vision.ask` now opens a `call_start` / `call_end` pair on the
  Model Monitor bus under the role `vision`, with real or estimated token counts, so screenshot
  analysis shows up in token accounting like every other call. It is deliberately *not* added to
  `monitor.ROLES`, so the three agent columns in Model Monitor are unchanged.
* **A text-only model is asked once.** The first `bad_request` that mentions images marks the model
  as incapable for the run (`vision.supports_images()`); everything after that skips with
  `vision.NO_IMAGES`. A server error or timeout is *not* treated as a capability verdict. Saving a
  different Vision model in Settings clears the verdict.
* **Unchanged pages cost nothing.** `_critique` hashes each screenshot; if every viewport matches
  the stored round it reuses the stored critique and makes no call. Changed screenshots are
  downscaled to `vision_max_width` and JPEG-encoded first.
* **Viewports carry heights** and are configurable. Checks that were pinned to 375 / 1024 / 1440 px
  now key off roles (narrowest, widest, first desktop width), so they still run for any set.
* **A quality report is written** at the end of every verify step, pass or fail.

## New settings

```jsonc
"ui": {
  // Browser verification and screenshots. Heights matter: a desktop screenshot
  // proves nothing about what fits on a phone.
  "viewports": [[375, 812], [390, 844], [768, 1024], [1366, 768], [1920, 1080]]
},
"images": {
  "critique_rounds": 2,        // existing: how many critique passes a run may spend
  "vision_max_width": 1024,    // screenshots are downscaled to this before being sent
  "vision_jpeg_quality": 72    // and JPEG-encoded at this quality
}
```

Defaults reproduce the previous behaviour except for the viewport set, which is the brief's five
sizes rather than the old four widths.

## Files written into a workspace

All under the existing `.tandem/` state directory, which the agent's own file tools already skip:
`visual.json` (hashes and the last critique), `quality.json` (the scorecard),
`shots/<viewport>.png` and `shots/<viewport>.prev.png` (the before/after images the views show).

## Tests

`test_visual_cache.py`, `test_quality.py`, `test_vision_role.py`, `test_viewports.py`,
`test_visual_qa_ui.py` are new; `test_critique.py` and `test_webbridge.py` were extended (cache
reuse, compression, and the `visual_qa` payload).

## Not done

* The cached-critique path reuses the whole previous result. A page that changed at one viewport
  but not another still sends both screenshots, because the critique prompt scores them together.
* Quality scores weight every check equally. A failed contrast check counts the same as a failed
  tap-target check.
