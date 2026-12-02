/* Agent view: empty state, execution timeline (goal, plan, steps, results, status), plan review,
   ask dialogs, and the composer (glass pill, option chips, Run that morphs into Stop). */
(function () {
  "use strict";
  const $ = (s, el = document) => el.querySelector(s);
  const ROLE_ICON = { planner: "list-checks", coder: "code-xml", reviewer: "shield-check" };
  const STARTERS = [
    ["layout-template", "Landing page", "A one-page site for a coffee roastery with a menu and opening hours", "Web Design"],
    ["bug", "Fix a bug", "Find and fix why the form submits twice", "Fix bug"],
    ["refresh-cw", "Refactor", "Split app.py into modules with tests", "Refactor"],
    ["terminal", "CLI tool", "A Python CLI that renames photos by EXIF date", "Write code"],
  ];
  const S = { goalType: "Write code", init: null, stepEls: {}, curStep: null };

  function shell() {
    $('.view[data-view="agent"]').innerHTML = `
      <div class="agent-scroll" id="agentScroll">
        <div class="agent-empty" id="agentEmpty">
          <img class="hero-logo" src="assets/logo.png" alt="" width="48" height="48">
          <div class="t-large-title" style="font:var(--t-large-title)">What should we build?</div>
          <div class="flow">${["planner", "coder", "reviewer"].map((r, i) =>
            `${i ? UI.icon("chevron-right", "sm") : ""}<span class="flow-step"><span class="dot ${r}"></span>${r[0].toUpperCase() + r.slice(1)}</span>`).join("")}</div>
          <div class="starters">${STARTERS.map(([ic, t, g, gt]) =>
            `<button class="card starter" data-goal="${UI.esc(g)}" data-type="${gt}">${UI.icon(ic)}<span class="t-body-strong" style="font:var(--t-body-strong)">${t}</span>
             <span class="t-callout text-2">${UI.esc(g)}</span></button>`).join("")}</div>
        </div>
        <div class="timeline" id="timeline"></div>
      </div>
      <div class="composer-wrap">
        <div class="composer mat-thick" id="composer">
          <textarea id="goal" rows="1" placeholder="Describe what to build or change…" aria-label="Goal"></textarea>
          <div class="composer-bar">
            <button class="chip" id="cMode"></button><button class="chip" id="cTier"></button>
            <button class="chip" id="cRun"></button><button class="chip" id="cEngine"></button>
            <button class="chip" id="cCtx">${UI.icon("plus", "sm")}<span>Context</span></button>
            <span class="composer-hint t-caption text-3">↵ Run · ⇧↵ New line</span>
            <button class="round-btn run-btn" id="runBtn" aria-label="Run">${UI.icon("arrow-up")}</button>
          </div>
        </div>
      </div>`;
    document.querySelectorAll(".starter").forEach((b) => b.addEventListener("click", () => {
      $("#goal").value = b.dataset.goal; setGoalType(b.dataset.type); autosize(); $("#goal").focus();
    }));
    const ta = $("#goal");
    ta.addEventListener("input", autosize);
    ta.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); runOrStop(); } });
    $("#runBtn").addEventListener("click", runOrStop);
    $("#cCtx").addEventListener("click", () => {
      const pop = UI.menu([], $("#cCtx"));
      pop.classList.add("info-pop", "ctx-pop");
      pop.innerHTML = `<div class="info-body"><div class="t-body-strong" style="font:var(--t-body-strong)">Context for the Planner</div>
        <textarea class="field ctx-text" rows="5" placeholder="Constraints, file names, style notes, links…">${UI.esc(S.hints || "")}</textarea>
        <div class="tl-actions"><button class="btn" data-a="clear">Clear</button><button class="btn primary" data-a="done">Done</button></div></div>`;
      const ta = pop.querySelector("textarea");
      const done = (v) => { S.hints = v.trim(); $("#cCtx").classList.toggle("on", !!S.hints);
        $("#cCtx").innerHTML = UI.icon(S.hints ? "check" : "plus", "sm") + "<span>Context</span>"; UI.closePopover(); };
      pop.querySelector('[data-a="done"]').onclick = () => done(ta.value);
      pop.querySelector('[data-a="clear"]').onclick = () => done("");
      ta.addEventListener("keydown", (e) => { if (e.key === "Enter" && e.ctrlKey) done(ta.value); });
      setTimeout(() => ta.focus(), 30);
    });
  }

  function autosize() { const t = $("#goal"); t.style.height = "auto"; t.style.height = Math.min(t.scrollHeight, 180) + "px"; }

  function chip(el, label, options, value, onChange) {
    const paint = (v) => { el.innerHTML = `<span class="text-3">${label}</span><span>${UI.esc((options.find((o) => o.value === v) || {}).label || v)}</span>${UI.icon("chevron-down", "sm")}`; };
    paint(value);
    el.onclick = () => UI.menu(options.map((o) => ({ ...o, checked: o.value === value })), el, { checkable: true, onSelect: (v) => { value = v; paint(v); onChange(v); } });
  }
  const opts = (obj) => Object.entries(obj || {}).map(([value, label]) => ({ value, label }));
  function setGoalType(v) { S.goalType = v; chip($("#cMode"), "Mode", (S.init.goal_types || []).map((g) => ({ value: g, label: g })), v, (x) => (S.goalType = x)); }

  async function runOrStop() {
    if (App.state.running) { await Bridge.call("stop"); UI.toast("Stopping after the current step…"); return; }
    const goal = $("#goal").value.trim();
    if (!goal) { $("#goal").focus(); return; }
    const r = await Bridge.call("run", goal, S.goalType, S.hints || "");
    if (r && r.ok === false) { UI.toast(r.error || "Could not start", "err"); return; }
    $("#goal").value = ""; autosize();
  }

  /* ── live activity: spinning logo + what the engine is doing now, while a run is active ──────────────── */
  const PHASES = {
    starting: ["Starting", "rocket"], thinking: ["Thinking", "brain"], writing: ["Writing", "message-square-text"],
    coding: ["Coding", "code-xml"], reading: ["Reading files", "file-search"], running: ["Running a command", "square-terminal"],
    validating: ["Validating", "shield-check"], fixing: ["Fixing what Tandem found", "wrench"], planning: ["Planning", "list-checks"], working: ["Working", "sparkles"],
  };
  const A = { el: null, t0: 0, timer: 0 };
  function activity(phase, detail) {
    const [label, icon] = PHASES[phase] || [phase, "sparkles"];
    if (!A.el || !A.el.isConnected) {
      A.el = document.createElement("div");
      A.el.className = "tl-item tl-activity";
      A.el.innerHTML = `<div class="act-card mat-thin" role="status" aria-live="polite">
          <span class="act-logo"><span class="act-ring"></span><img src="assets/logo.png" alt="" width="28" height="28"></span>
          <div class="act-body"><div class="act-phase"><span class="act-ic"></span><span class="act-label t-body-strong"></span><span class="act-dots"><i></i><i></i><i></i></span></div>
            <div class="act-detail t-caption text-3"></div></div>
          <span class="act-time t-caption text-3 mono"></span></div>`;
      $("#agentEmpty").hidden = true;
      $("#timeline").appendChild(A.el);
      A.t0 = Date.now();
      clearInterval(A.timer);
      A.timer = setInterval(() => { if (A.el) { const s = Math.floor((Date.now() - A.t0) / 1000);
        A.el.querySelector(".act-time").textContent = `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`; } }, 1000);
    }
    A.el.dataset.phase = phase;
    A.el.querySelector(".act-ic").innerHTML = UI.icon(icon, "sm");
    A.el.querySelector(".act-label").textContent = label;
    A.el.querySelector(".act-detail").textContent = detail || "";
  }
  function activityEnd() { clearInterval(A.timer); if (A.el) A.el.remove(); A.el = null; }
  App.on("activity", (e) => { if (App.state.running) activity(e.phase, e.detail); });
  // the built-in agent reports through its existing status line: Planning / Running <step> / Complete
  App.on("status", (e) => {
    if (!App.state.running) return;
    const s = (e.status || "").toLowerCase();
    if (/complete|failed|stopped|done/.test(s)) return;
    activity(/plan/.test(s) ? "planning" : /run/.test(s) ? "coding" : /valid/.test(s) ? "validating" : /claude/.test(s) ? "starting" : "working", e.meta || "");
  });

  /* the model's words as they stream in: one bubble per turn, a caret while it is still writing */
  const ST = {};
  App.on("engine_stream", (e) => {
    let b = ST[e.turn];
    if (!b || !b.isConnected) {
      const el = add(`<div class="tl-note t-callout text-2 tl-stream">${UI.icon("message-square", "sm")}<div class="stream-text"></div></div>`);
      b = ST[e.turn] = el.querySelector(".stream-text");
      b.parentElement.classList.add("live");
    }
    b.textContent += e.text || "";
    const sc = $("#agentScroll");
    if (sc.scrollHeight - sc.scrollTop - sc.clientHeight < 240) sc.scrollTop = sc.scrollHeight;
  });
  App.on("engine_stream_end", (e) => { const b = ST[e.turn]; if (b) b.parentElement.classList.remove("live"); delete ST[e.turn]; });

  /* ── timeline ───────────────────────────────────────────────────────────── */
  function add(html, cls = "") {
    $("#agentEmpty").hidden = true;
    $('.view[data-view="agent"]').classList.add("busy");
    const el = document.createElement("div");
    el.className = "tl-item " + cls;
    el.innerHTML = html;
    $("#timeline").appendChild(el);
    if (A.el && A.el.isConnected) $("#timeline").appendChild(A.el);     // the live activity card stays last
    const sc = $("#agentScroll");
    if (sc.scrollHeight - sc.scrollTop - sc.clientHeight < 200) requestAnimationFrame(() => (sc.scrollTop = sc.scrollHeight));
    return el;
  }

  function planCard(e) {
    const p = e.plan || {};
    const el = add(`<div class="card tl-plan">
        <div class="tl-head">${UI.icon(ROLE_ICON.planner, "sm")}<span class="t-body-strong" style="font:var(--t-body-strong)">Plan</span>
          <span class="badge">${(p.steps || []).length} steps</span>${p.complexity ? `<span class="badge">${UI.esc(p.complexity)}</span>` : ""}</div>
        ${p.reasoning ? `<div class="t-callout text-2">${UI.esc(p.reasoning)}</div>` : ""}
        <ol class="plan-steps">${(p.steps || []).map((s) => `<li><span class="t-body-strong" style="font:var(--t-body-strong)">${UI.esc(s.title)}</span>
          ${s.files.length ? `<span class="t-caption text-3">${s.files.map(UI.esc).join(", ")}</span>` : ""}</li>`).join("")}</ol>
        ${e.review ? `<div class="tl-actions"><button class="btn" data-a="reject">Reject</button><button class="btn primary" data-a="approve">Approve and run</button></div>` : ""}
      </div>`);
    el.querySelectorAll("[data-a]").forEach((b) => b.addEventListener("click", async () => {
      el.querySelector(".tl-actions").innerHTML = `<span class="t-callout text-3">${b.dataset.a === "approve" ? "Approved" : "Rejected"}</span>`;
      await Bridge.call(b.dataset.a === "approve" ? "approve_plan" : "reject_plan");
    }));
  }

  function step(e) {
    if (S.curStep) S.curStep.classList.remove("live");
    const label = e.total ? `Step ${e.index} of ${e.total}` : `Step ${e.index}`;
    const el = add(`<div class="tl-step live">
        <span class="tl-rail"><span class="spinner"></span></span>
        <div class="tl-body"><div class="tl-head"><span class="t-body-strong" style="font:var(--t-body-strong)">${UI.esc(e.preamble || e.tool || "Working")}</span>
          <span class="t-caption text-3">${label}${e.attempt > 1 ? ` · attempt ${e.attempt}` : ""}</span></div>
          ${e.path ? `<div class="t-callout text-2 mono">${UI.esc(e.tool)} · ${UI.esc(e.path)}</div>` : ""}
          ${e.detail ? `<details><summary class="t-caption text-3">Details</summary><pre>${UI.esc(e.detail)}</pre></details>` : ""}
          <div class="tl-result"></div></div></div>`);
    S.curStep = el.querySelector(".tl-step");
  }
  function stepResult(e) {
    const s = S.curStep; if (!s) return;
    s.classList.remove("live"); s.classList.add(e.ok ? "ok" : "fail");
    s.querySelector(".tl-rail").innerHTML = UI.icon(e.ok ? "check" : "x", "sm");
    if (!e.ok || e.text.length < 160) s.querySelector(".tl-result").innerHTML = `<div class="t-callout ${e.ok ? "text-2" : "err-text"}">${UI.esc(e.text)}</div>`;
    S.curStep = null;
  }

  function ask(e) {
    const el = add(`<div class="card tl-ask"><div class="tl-head">${UI.icon("message-circle-question", "sm")}<span class="t-body-strong" style="font:var(--t-body-strong)">${UI.esc(e.title)}</span></div>
      <div class="t-callout text-2" style="white-space:pre-wrap">${UI.esc(e.message)}</div>
      <div class="tl-actions">${(e.buttons || []).map((b, i) => `<button class="btn ${i === 0 ? "primary" : ""}" data-b="${UI.esc(b)}">${UI.esc(b)}</button>`).join("")}</div></div>`);
    el.dataset.qid = e.id;
    el.querySelectorAll("[data-b]").forEach((b) => b.addEventListener("click", () => {
      el.querySelector(".tl-actions").innerHTML = `<span class="t-callout text-3">${UI.esc(b.dataset.b)}</span>`;
      Bridge.call("answer", e.id, b.dataset.b);
    }));
    if (App.state.view && App.state.view !== "agent") UI.toast(`The agent is waiting for you: ${e.title}`);
  }
  App.on("ask_expired", (e) => {
    const el = document.querySelector(`.tl-item[data-qid="${CSS.escape(String(e.id))}"] .tl-actions`);
    if (el) el.innerHTML = `<span class="t-callout text-3">No answer in time: ${UI.esc(e.choice)}</span>`;
  });

  /* ── wiring ─────────────────────────────────────────────────────────────── */
  App.on("init", (e) => {
    S.init = e.state; shell();
    setGoalType((e.state.goal_types || ["Write code"])[0]);
    chip($("#cTier"), "Tier", opts(e.state.tiers), e.state.tier, (v) => Bridge.call("set_option", "tier", v));
    chip($("#cRun"), "Run", opts(e.state.run_modes), e.state.run_mode, (v) => Bridge.call("set_option", "run_mode", v));
    chip($("#cEngine"), "Engine", opts(e.state.engines), e.state.engine, (v) => Bridge.call("set_option", "engine", v));
  });
  App.on("goal", (e) => { $("#timeline").innerHTML = ""; add(`<div class="tl-goal"><span class="t-caption text-3">${UI.esc(e.goal_type)}</span><div>${UI.esc(e.text)}</div></div>`); });
  App.on("plan", (e) => { if (e.plan && e.plan.steps) planCard(e); });
  App.on("step", step);
  App.on("step_result", stepResult);
  App.on("ask", ask);
  App.on("planner_failed", (e) => add(`<div class="card tl-error">${UI.icon("circle-alert", "sm")}<div><div class="t-body-strong" style="font:var(--t-body-strong)">Planner failed</div>
    <div class="t-callout text-2">${UI.esc(e.reason)}</div><div class="t-caption text-3">No fallback plan was run. Check the Planner model and try again.</div></div></div>`));
  App.on("llm_error", (e) => add(`<div class="card tl-error">${UI.icon("circle-alert", "sm")}<div class="t-callout text-2">${UI.esc((e.card && e.card.role ? e.card.role + ": " : "") + e.error)}</div></div>`));
  /* Claude Code engine: its narration between steps, and the verdict Tandem's own validation reached */
  App.on("engine_note", (e) => add(`<div class="tl-note t-callout text-2">${UI.icon("message-square", "sm")}<div style="white-space:pre-wrap">${UI.esc(e.text)}</div></div>`));
  App.on("engine_spec", (e) => {
    const pal = e.palette || {}, f = e.fonts;
    add(`<div class="card tl-plan tl-spec">
      <div class="tl-head">${UI.icon(ROLE_ICON.planner, "sm")}<span class="t-body-strong" style="font:var(--t-body-strong)">Build spec from the Planner</span>
        <span class="badge">${e.plan_steps || 0} steps</span><span class="badge">${(e.files || []).length} files</span>${e.images ? `<span class="badge">${e.images} images</span>` : ""}</div>
      ${e.wireframe ? `<pre class="spec-wire">${UI.esc(e.wireframe)}</pre>` : ""}
      ${f ? `<div class="t-callout text-2">Fonts: <b>${UI.esc(f.display)}</b> + <b>${UI.esc(f.body)}</b></div>` : ""}
      ${Object.keys(pal).length ? `<div class="spec-swatches">${Object.entries(pal).map(([k, v]) => `<span class="sw" title="--${UI.esc(k)}: ${UI.esc(v)}"><i style="background:${/^#[0-9a-f]{3,8}$/i.test(v) ? v : "transparent"}"></i>${UI.esc(k)}</span>`).join("")}</div>` : ""}
      ${(e.files || []).length ? `<div class="t-caption text-3 mono">${e.files.map(UI.esc).join(" · ")}</div>` : ""}
      <details><summary class="t-caption text-3">Full spec (sent to Claude Code${e.path ? ", saved as .tandem/spec.md" : ""})</summary><pre>${UI.esc(e.markdown || "")}</pre></details>
    </div>`);
  });
  App.on("engine_result", (e) => {
    const ok = e.verdict === "completed", bad = e.verdict === "failed" || e.verdict === "cancelled";
    const f = e.files || {}, n = (k) => (f[k] || []).length;
    const tests = (e.tests || []).length ? e.tests.map((t) => `${UI.esc(t.label)}: ${t.ok ? "passed" : "FAILED"}`).join(" · ") : "the project declares no tests";
    add(`<div class="card ${bad ? "tl-error" : ""}">${UI.icon(ok ? "circle-check" : bad ? "circle-x" : "circle-alert", "sm")}<div>
      <div class="t-body-strong" style="font:var(--t-body-strong)">Claude Code task ${UI.esc(String(e.verdict).replace(/_/g, " "))}</div>
      <div class="t-callout text-2">${n("created")} created · ${n("modified")} modified · ${n("deleted")} deleted · tests: ${tests}</div>
      ${(e.reasons || []).concat(e.issues || []).length ? `<ul class="t-callout ${ok ? "text-2" : "err-text"}">${(e.reasons || []).concat(e.issues || []).map((x) => `<li>${UI.esc(x)}</li>`).join("")}</ul>` : ""}
      ${e.summary ? `<details><summary class="t-caption text-3">Claude Code's summary</summary><pre>${UI.esc(e.summary)}</pre></details>` : ""}
    </div></div>`);
  });
  App.on("plan_change", (e) => add(`<div class="tl-note t-callout text-2">${UI.icon("git-branch", "sm")}${UI.esc(e.text)}</div>`));
  App.on("running", (e) => {
    const b = $("#runBtn"); if (!b) return;
    b.innerHTML = UI.icon(e.running ? "square" : "arrow-up"); b.classList.toggle("stop", !!e.running);
    b.setAttribute("aria-label", e.running ? "Stop" : "Run");
    if (!e.running && S.curStep) { S.curStep.classList.remove("live"); S.curStep = null; }
    if (e.running) activity("starting", "");
    else { activityEnd(); Object.keys(ST).forEach((k) => { ST[k].parentElement.classList.remove("live"); delete ST[k]; }); }
  });
})();
