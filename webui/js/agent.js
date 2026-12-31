/* Agent view: empty state, execution timeline (goal, plan, steps, results, status), plan review,
   ask dialogs, and the composer (glass pill, option chips, Run that morphs into Stop). */
(function () {
  "use strict";
  const $ = (s, el = document) => el.querySelector(s);
  const ROLE_ICON = { planner: "list-checks", coder: "code-xml", reviewer: "shield-check" };
  const STARTERS = [
    ["layout-template", "Landing page", "A one-page site for a coffee roastery with a menu and opening hours", "Web Design"],
    ["database", "Full-stack app", "A task manager with sign-in, projects and due dates: React, Express and MongoDB, ready for Render", "Full-stack app"],
    ["bug", "Fix a bug", "Find and fix why the form submits twice", "Fix bug"],
    ["refresh-cw", "Refactor", "Split app.py into modules with tests", "Refactor"],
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
    S.follow = UI.autoscroll($("#agentScroll"), $("#agentFollow"), "agent");
    const dock = $(".composer-wrap");                      // the timeline ends above whatever floats there
    new ResizeObserver(() => { $("#agentScroll").style.setProperty("--dock", dock.offsetHeight + "px"); S.follow.poke(); }).observe(dock);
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
    const paint = (v) => { el.innerHTML = `<span class="pill-k">${label}</span><span class="pill-v">${UI.esc((options.find((o) => o.value === v) || {}).label || v)}</span>${UI.icon("chevron-down", "sm")}`;
      el.setAttribute("aria-label", `${label}: ${(options.find((o) => o.value === v) || {}).label || v}`); el.classList.add("pill"); };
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
    starting: ["Starting", "rocket"], loading: ["Loading model", "cpu"], waiting: ["Waiting for the model", "cloud"], thinking: ["Thinking", "brain"], writing: ["Writing", "message-square-text"],
    coding: ["Coding", "code-xml"], reading: ["Reading files", "file-search"], running: ["Running a command", "square-terminal"],
    validating: ["Validating", "shield-check"], fixing: ["Fixing what Tandem found", "wrench"], planning: ["Planning", "list-checks"], images: ["Finding photos", "image"], working: ["Working", "sparkles"],
  };
  const A = { el: null, t0: 0, timer: 0 };
  function activity(phase, detail) {
    const [label, icon] = PHASES[phase] || [phase, "sparkles"];
    if (!A.el || !A.el.isConnected) {
      A.el = document.createElement("div");
      A.el.className = "tl-item tl-activity";
      A.el.innerHTML = `<div class="act-card mat-thick" role="status" aria-live="polite">
          <span class="act-logo"><span class="act-ring"></span><img src="assets/logo.png" alt="" width="28" height="28"></span>
          <div class="act-body"><div class="act-phase"><span class="act-ic"></span><span class="act-label t-body-strong"></span><span class="act-dots"><i></i><i></i><i></i></span></div>
            <div class="act-detail t-caption text-3"></div></div>
          <span class="act-time t-caption text-3 mono"></span></div>`;
      $("#agentEmpty").hidden = true;
      $("#composer").before(A.el);                            // floats over the timeline, above the composer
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
  function activityEnd() { clearInterval(A.timer); if (A.el) A.el.remove(); A.el = null; Object.keys(MC).forEach((k) => delete MC[k]); }

  /* live model calls (the cloud Planner, vision checks) under the status card: who, which model, how far */
  const CALL_ROLE = { planner: "Planner", reviewer: "Reviewer", coder: "Coder", vision: "Vision check" };
  const PROV = { openrouter: "OpenRouter", orcarouter: "OrcaRouter", freepi: "Freepi", openai: "OpenAI", anthropic: "Anthropic", gemini: "Gemini", groq: "Groq",
                 nvidia: "NVIDIA", deepseek: "DeepSeek", mistral: "Mistral", together: "Together", ollama: "Ollama",
                 llamacpp: "llama.cpp", lmstudio: "LM Studio" };
  const MC = {};                                     // call_id -> {role, model, provider, t0, chars, note, done}
  const fmtS = (ms) => { const s = Math.max(0, Math.floor(ms / 1000)); return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`; };
  function renderCalls() {
    if (!A.el || !A.el.isConnected) return;
    let box = A.el.querySelector(".act-calls");
    const ids = Object.keys(MC);
    if (!ids.length) { if (box) box.remove(); return; }
    if (!box) { box = document.createElement("div"); box.className = "act-calls"; A.el.querySelector(".act-body").appendChild(box); }
    box.innerHTML = ids.map((id) => {
      const c = MC[id];
      const tok = Math.round(c.chars / 4);
      const state = c.done ? (c.ok ? `done · ${c.tokens_out.toLocaleString()} tokens` : "failed")
        : c.note ? c.note : tok ? `streaming · ~${tok.toLocaleString()} tokens` : "waiting for the first token";
      return `<div class="act-call ${c.done ? (c.ok ? "ok" : "fail") : ""}">
        ${UI.icon(c.done ? (c.ok ? "check" : "x") : "cloud", "sm")}
        <span class="t-caption"><b>${UI.esc(CALL_ROLE[c.role] || c.role || "Model")}</b> · ${UI.esc(c.model)}${c.provider ? ` <span class="text-3">(${UI.esc(c.provider)})</span>` : ""}</span>
        <span class="t-caption text-3 act-call-state">${UI.esc(state)}</span>
        <span class="t-caption text-3 mono act-call-time">${fmtS((c.end || Date.now()) - c.t0)}</span></div>`;
    }).join("");
  }
  setInterval(() => { if (Object.keys(MC).length) renderCalls(); }, 1000);
  App.on("model_call", (e) => {
    if (e.agent === "claude_code" || !App.state.running) return;   // the CLI's own turns have their own status
    const id = String(e.call_id ?? "");
    if (e.kind === "call_start") {
      const raw = String(e.model || ""), free = /:free$/.test(raw);
      const model = raw.split("/").pop().replace(/:free$/, "");
      const prov = PROV[e.provider] || e.provider || "";
      MC[id] = { role: e.role, model, provider: prov + (free ? (prov ? " · free" : "free") : ""), t0: Date.now(), chars: 0 };
    } else if (e.kind === "chunk" && MC[id]) {
      MC[id].chars += (e.text || "").length + (e.thinking || "").length; MC[id].note = "";
      return;                                                           // the 1 s ticker redraws; no reflow per token
    } else if (e.kind === "call_end" && MC[id]) {
      Object.assign(MC[id], { done: true, ok: !!e.ok, tokens_out: e.tokens_out || Math.round(MC[id].chars / 4), end: Date.now() });
      setTimeout(() => { delete MC[id]; renderCalls(); }, e.ok ? 2500 : 6000);
    } else if (e.kind === "retry" || e.kind === "error") {
      const live = Object.values(MC).filter((c) => !c.done && c.role === e.role).pop();
      if (live) live.note = e.kind === "retry" ? `retry ${e.attempt}/${e.of} in ${e.delay} s · ${String(e.message || "").slice(0, 60)}`
        : (e.status == 429 ? "rate limited by the provider" : String(e.message || "error").slice(0, 80));
    } else if (e.kind === "fallback" && e.free) {
      const who = CALL_ROLE[e.role] || "Agent", nm = (s) => String(s || "").split("/").pop();
      add(`<div class="tl-note t-callout">${UI.icon("shuffle", "sm")}<div><b>${UI.esc(who)} switched model.</b> ${UI.esc(nm(e.frm))} is not available right now, so ${UI.esc(nm(e.to))} is used instead. It is free too.</div></div>`);
      UI.toast(`${who}: ${nm(e.frm)} is down, using ${nm(e.to)}`, "warn", 6000);
      return;
    } else return;
    renderCalls();
  });
  App.on("activity", (e) => { if (App.state.running) activity(e.phase, e.detail); });
  // the built-in agent reports through its existing status line: Planning / Running <step> / Complete
  App.on("status", (e) => {
    if (!App.state.running) return;
    const s = (e.status || "").toLowerCase();
    if (/complete|failed|stopped|done/.test(s)) return;
    activity(/image/.test(s) ? "images" : /plan/.test(s) ? "planning" : /run/.test(s) ? "coding" : /valid/.test(s) ? "validating" : /claude/.test(s) ? "starting" : "working", e.meta || "");
  });

  /* the model's words as they stream in: one bubble per turn, a caret while it is still writing */
  const ST = {};
  App.on("engine_stream", (e) => {
    let b = ST[e.turn];
    if (!b || !b.isConnected) {
      const el = add(`<div class="tl-note t-callout text-2 tl-stream">${UI.icon("message-square", "sm")}<div class="stream-text"></div></div>`);
      b = ST[e.turn] = el.querySelector(".stream-text");
      b.parentElement.classList.add("live");
      b._raw = "";
    }
    b._raw += e.text || "";
    if (!b._pending) {                       // re-render at most once a frame while tokens pour in
      b._pending = true;
      requestAnimationFrame(() => { b._pending = false; b.innerHTML = UI.md(rel(b._raw)); });
    }
  });
  App.on("engine_stream_end", (e) => { const b = ST[e.turn]; if (b) b.parentElement.classList.remove("live"); delete ST[e.turn]; });

  /* the code itself while Claude Code writes it: one card per file. The finished step takes the card over. */
  const CODE = {};                                  // key -> {el, shown, text, state}
  const CODE_VERB = { live: ["Writing", "Editing"], done: ["Wrote", "Edited"], cut: ["Cut off", "Cut off"] };
  let codeRaf = 0;
  function codeHead(c) {
    const n = c.text ? c.text.split("\n").length : 0;
    c.el.querySelector(".code-verb").textContent = CODE_VERB[c.state][c.tool === "Write" ? 0 : 1];
    c.el.querySelector(".code-file").textContent = c.path || "a file";
    c.el.querySelector(".code-lines").textContent = c.state === "cut" ? "not saved: the reply ended early" : n ? `${n.toLocaleString()} line${n === 1 ? "" : "s"}` : "";
  }
  function codePaint(c) {
    const pre = c.el.querySelector(".code-text"), box = c.el.querySelector(".code-scroll");
    const follow = c.state === "live" && box.scrollHeight - box.scrollTop - box.clientHeight < 60;
    if (c.shown.length <= c.text.length && c.text.startsWith(c.shown) && pre.firstChild) pre.firstChild.data = c.shown;
    else pre.textContent = c.shown;
    const n = c.shown ? c.shown.split("\n").length : 0;
    if (n !== c.n) { c.n = n; c.el.querySelector(".code-nums").textContent = Array.from({ length: n }, (_, i) => i + 1).join("\n"); }
    if (follow) box.scrollTop = box.scrollHeight;
  }
  /* pieces arrive a few times a second; reveal each over about a third of a second so it reads as typing */
  function codeTick() {
    codeRaf = 0;
    let more = false;
    Object.values(CODE).forEach((c) => {
      const left = c.text.length - c.shown.length;
      if (left <= 0) return;
      c.shown = c.text.slice(0, c.shown.length + Math.max(6, Math.ceil(left / 7)));
      codePaint(c);
      if (c.shown.length < c.text.length) more = true;
    });
    if (more) codeRaf = requestAnimationFrame(codeTick);
  }
  App.on("engine_code", (e) => {
    let c = CODE[e.key];
    if (!c || !c.el.isConnected) {
      if (e.state === "cut") return;
      const el = add(`<div class="code-card live"><div class="code-head">${UI.icon(e.tool === "Write" ? "file-plus" : "file-pen", "sm")}
          <span class="code-verb"></span><span class="code-file mono"></span><span class="code-lines"></span>
          <button class="tl-more code-more" type="button" aria-expanded="false">Expand</button></div>
          <div class="code-scroll" tabindex="0" aria-label="Code being written"><pre class="code-nums" aria-hidden="true"></pre><pre class="code-text"></pre></div></div>`);
      c = CODE[e.key] = { el: el.querySelector(".code-card"), item: el, text: "", shown: "", n: 0 };
      c.el.querySelector(".code-more").addEventListener("click", (ev) => {
        const open = c.el.classList.toggle("is-open");
        ev.currentTarget.textContent = open ? "Collapse" : "Expand"; ev.currentTarget.setAttribute("aria-expanded", String(open));
      });
    }
    Object.assign(c, { tool: e.tool, path: rel(e.path) || c.path, state: e.state });
    if (e.state === "live") {
      c.text += e.text || "";
      if (document.documentElement.classList.contains("reduce-motion") || matchMedia("(prefers-reduced-motion: reduce)").matches) { c.shown = c.text; codePaint(c); }
      else if (!codeRaf) codeRaf = requestAnimationFrame(codeTick);
    } else {
      if (e.state === "done") c.text = e.text || c.text;
      c.shown = c.text; codePaint(c);
      c.el.classList.remove("live"); c.el.classList.add(e.state);
      if (e.state === "done") S.code = c;             // the step event that follows takes it over
      delete CODE[e.key];
    }
    codeHead(c);
  });

  /* ── Claude Code's subagents: one card each, updated in place while the agent works ──────────────────── */
  const AG = {};                                    // id -> {el, t0, status}
  const AG_ICON = { backend: "server", frontend: "layout-dashboard", reviewer: "search-check", Explore: "telescope", Plan: "list-checks" };
  const AG_STATUS = { running: "Working", done: "Done", failed: "Failed", stopped: "Stopped" };
  let agTimer = 0;
  const clock = (s) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
  function agentTick() {
    const live = Object.values(AG).filter((a) => a.status === "running" && a.el.isConnected);
    live.forEach((a) => { a.el.querySelector(".ag-time").textContent = clock((Date.now() - a.t0) / 1000); });
    if (!live.length) { clearInterval(agTimer); agTimer = 0; }
  }
  App.on("engine_agent", (e) => {
    let a = AG[e.id];
    if (!a || !a.el.isConnected) {
      S.group = null;
      const el = add(`<div class="ag-card"><div class="ag-head"><span class="ag-ic">${UI.icon(AG_ICON[e.name] || "bot", "sm")}</span>
          <span class="ag-name"></span><span class="ag-title"></span><span class="ag-chip"></span><span class="ag-time mono"></span></div>
          <div class="ag-action mono"></div>
          <details class="ag-more"><summary><span class="ag-count"></span></summary><ol class="ag-steps"></ol><div class="ag-sum"></div></details></div>`);
      a = AG[e.id] = { el: el.querySelector(".ag-card"), t0: Date.now() - (e.seconds || 0) * 1000 };
    }
    a.status = e.status;
    const q = (s) => a.el.querySelector(s), n = e.tools || 0, open = q(".ag-more").open;
    a.el.dataset.status = e.status;
    q(".ag-name").textContent = `${e.name} agent`;
    q(".ag-title").textContent = e.title || "";
    q(".ag-chip").textContent = AG_STATUS[e.status] || e.status;
    q(".ag-time").textContent = clock(e.seconds || 0);
    q(".ag-action").textContent = rel(e.action || ""); q(".ag-action").hidden = !e.action;
    q(".ag-count").textContent = [`${n} action${n === 1 ? "" : "s"}`, e.files ? `${e.files} file${e.files === 1 ? "" : "s"} written` : "",
      e.tokens ? `${e.tokens.toLocaleString()} tokens` : ""].filter(Boolean).join(" · ");
    q(".ag-steps").innerHTML = (e.steps || []).map((s) => `<li class="mono">${UI.esc(rel(s))}</li>`).join("");
    q(".ag-sum").textContent = rel(e.summary || ""); q(".ag-sum").hidden = !e.summary;
    if (e.status === "failed" && e.summary) q(".ag-more").open = true;      // say why without a click
    if (open && e.status === "running") q(".ag-steps").scrollTop = 1e6;
    if (e.status === "running" && !agTimer) agTimer = setInterval(agentTick, 1000);
  });

  /* ── timeline ───────────────────────────────────────────────────────────── */
  function add(html, cls = "") {
    $("#agentEmpty").hidden = true;
    $('.view[data-view="agent"]').classList.add("busy");
    const el = document.createElement("div");
    el.className = "tl-item " + cls;
    el.innerHTML = html;
    $("#timeline").appendChild(el);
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

  /* ── paths: the workspace root is shown once (in the goal header); every step shows the path inside it ── */
  const wsRoot = () => String((App.state && App.state.workspace) || (S.init && S.init.workspace) || "").replace(/[\\/]+$/, "");
  function rel(text) {
    const root = wsRoot();
    if (!root || !text) return String(text || "");
    const fwd = root.replace(/\\/g, "/"), back = root.replace(/\//g, "\\");
    const esc = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    // "C:/ws/index.html" -> "index.html"; "C:/ws" alone -> "./"; quoted or not, either slash style, any case
    return String(text).replace(new RegExp(`(?:${esc(fwd)}|${esc(back)})(?:[\\\\/]+|(?=["'\\s)]|$))`, "gi"), (m) =>
      /[\\/]$/.test(m) ? "" : "./");
  }

  /* reads, searches and listings are exploration: consecutive ones fold into one "Explored N files" group */
  const EXPLORE = /^(read|read_file|grep|glob|ls|list_dir|list_files|search|search_files|view|find)$/i;
  const isExplore = (e) => EXPLORE.test(String(e.tool || "").trim()) ||
    /^(Read|Grep|Glob|LS|Search)\b/.test(String(e.preamble || "")) ||
    (/^bash$/i.test(e.tool || "") && /^\s*(ls|cat|head|tail|find|grep|rg|wc|pwd|tree)\b/.test(e.detail || ""));
  const TOOL_ICON_FEED = { write: "file-plus", edit: "file-pen", multiedit: "file-pen", write_file: "file-plus", bash: "square-terminal",
                           run_command: "square-terminal", skill: "sparkles", todowrite: "list-checks" };
  const stepTitle = (e) => rel(e.preamble || e.tool || "Working");

  function liveRail() { return `<span class="tl-rail is-live" aria-label="Running"><span class="spinner"></span></span>`; }
  function doneRail(ok) { return UI.icon(ok ? "check" : "x", "sm"); }

  function exploreWhat(e) {
    const p = rel(e.path || "");
    // a search over the whole workspace says what it looked for, not "./"
    if (!p || p === "./") return rel(e.detail || e.preamble || e.tool || "").replace(/^(Grep|Glob|Search|LS):\s*/i, "");
    return p;
  }
  function exploreRow(e) {
    const what = exploreWhat(e);
    return `<div class="tl-step tl-xrow live"><span class="tl-rail is-live"><span class="spinner"></span></span>
      <div class="tl-body"><span class="tl-x-tool">${UI.esc(e.tool || "Read")}</span><span class="tl-x-what mono" title="${UI.esc(what)}">${UI.esc(what)}</span>
      <div class="tl-result"></div></div></div>`;
  }
  function groupSummary(g) {
    const files = g.files.size, n = g.count;
    const label = n === 1 ? g.first : files > 1 ? `Explored ${files} files` : `Explored ${n} times`;
    g.el.querySelector(".tl-group-label").textContent = label;
    g.el.querySelector(".tl-group-meta").textContent = `${n} step${n === 1 ? "" : "s"}`;
  }

  function step(e) {
    if (S.curStep) S.curStep.classList.remove("live");
    if (isExplore(e)) {
      const last = $("#timeline").lastElementChild;
      if (!S.group || S.group.el !== last) {
        const el = add(`<details class="tl-group"><summary>
            <span class="tl-rail tl-rail-group">${UI.icon("file-search", "sm")}</span>
            <span class="tl-group-label t-body-strong">Explored</span><span class="tl-group-meta t-caption"></span>
            ${UI.icon("chevron-down", "sm")}</summary><div class="tl-group-body"></div></details>`, "tl-group-item");
        S.group = { el, count: 0, files: new Set(), first: `${e.tool || "Read"} ${exploreWhat(e)}` };
      }
      const g = S.group;
      g.count++;
      g.files.add(exploreWhat(e) || String(g.count));
      g.el.querySelector(".tl-group-body").insertAdjacentHTML("beforeend", exploreRow(e));
      groupSummary(g);
      S.curStep = g.el.querySelector(".tl-group-body").lastElementChild;
      return;
    }
    S.group = null;
    const label = e.total ? `Step ${e.index} of ${e.total}` : `Step ${e.index}`;
    const icon = TOOL_ICON_FEED[String(e.tool || "").toLowerCase()];
    const detail = rel(e.detail);
    const el = add(`<div class="tl-step live">
        ${liveRail()}
        <div class="tl-body"><div class="tl-head">${icon ? UI.icon(icon, "sm") : ""}<span class="tl-title">${UI.esc(stepTitle(e))}</span>
          <span class="tl-meta">${label}${e.attempt > 1 ? ` · attempt ${e.attempt}` : ""}</span></div>
          ${e.path && !stepTitle(e).includes(rel(e.path)) ? `<div class="tl-path mono">${UI.esc(e.tool)} · ${UI.esc(rel(e.path))}</div>` : ""}
          ${detail ? `<details class="tl-detail"><summary>Details</summary><pre>${UI.esc(detail)}</pre></details>` : ""}
          <div class="tl-result"></div></div></div>`);
    S.curStep = el.querySelector(".tl-step");
    if (S.code && /^(write|edit|multiedit|notebookedit)$/i.test(e.tool || "")) {
      const old = el.querySelector(".tl-detail");      // the card shows the whole text, "Details" only its start
      if (old) old.remove();
      el.querySelector(".tl-result").before(S.code.el);
      S.code.item.remove();
    }
    S.code = null;
  }

  /* a result: one calm line; anything longer is clamped behind "Show more" (file excerpts, command output) */
  function resultHtml(text, ok) {
    const t = rel(text).trim();
    if (!t) return "";
    const long = t.length > 160 || t.split("\n").length > 2;
    return `<div class="tl-out ${ok ? "" : "is-err"} ${long ? "is-clamped" : ""}"><pre>${UI.esc(t)}</pre>
      ${long ? `<button class="tl-more" type="button" aria-expanded="false">Show more</button>` : ""}</div>`;
  }
  function stepResult(e) {
    const s = S.curStep; if (!s) return;
    s.classList.remove("live"); s.classList.add(e.ok ? "ok" : "fail");
    const rail = s.querySelector(".tl-rail");
    rail.classList.remove("is-live"); rail.removeAttribute("aria-label");
    rail.innerHTML = doneRail(e.ok);
    const inGroup = s.classList.contains("tl-xrow");
    if (!inGroup || !e.ok) s.querySelector(".tl-result").innerHTML = resultHtml(e.text || "", e.ok);
    if (inGroup && !e.ok && S.group) S.group.el.classList.add("has-fail");
    S.curStep = null;
  }
  document.addEventListener("click", (ev) => {
    const b = ev.target.closest(".tl-more"); if (!b) return;
    const box = b.closest(".tl-out"), open = box.classList.toggle("is-open");
    b.textContent = open ? "Show less" : "Show more"; b.setAttribute("aria-expanded", String(open));
  });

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
  App.on("goal", (e) => {
    if (S.follow) S.follow.start();                       // a new run starts at its newest entry again
    $("#timeline").innerHTML = ""; S.group = null; S.code = null; Object.keys(CODE).forEach((k) => delete CODE[k]); Object.keys(AG).forEach((k) => delete AG[k]);
    add(`<div class="tl-goal"><span class="t-caption text-3">${UI.esc(e.goal_type)}</span><div class="tl-goal-text" tabindex="0" role="region" aria-label="Your prompt">${UI.esc(String(e.text || "").trim())}</div></div>`);
    const root = wsRoot();
    if (root) add(`<div class="tl-ws" title="${UI.esc(root)}">${UI.icon("folder-open", "sm")}<span class="tl-ws-label">Workspace</span>
      <span class="mono tl-ws-path">${UI.esc(root)}</span><span class="tl-ws-hint">paths below are relative to this folder</span></div>`, "tl-ws-item");
  });
  App.on("plan", (e) => { if (e.plan && e.plan.steps) planCard(e); });
  App.on("step", step);
  App.on("step_result", stepResult);
  App.on("ask", ask);
  App.on("planner_failed", (e) => add(`<div class="card tl-error">${UI.icon("circle-alert", "sm")}<div><div class="t-body-strong" style="font:var(--t-body-strong)">Planner failed</div>
    <div class="t-callout text-2">${UI.esc(e.reason)}</div><div class="t-caption text-3">No fallback plan was run. Check the Planner model and try again.</div></div></div>`));
  App.on("llm_error", (e) => add(`<div class="card tl-error">${UI.icon("circle-alert", "sm")}<div class="t-callout text-2">${UI.esc((e.card && e.card.role ? e.card.role + ": " : "") + e.error)}</div></div>`));
  /* Claude Code engine: its narration between steps, and the verdict Tandem's own validation reached */
  App.on("engine_note", (e) => add(`<div class="tl-note t-callout text-2">${UI.icon("info", "sm")}<div style="white-space:pre-wrap">${UI.esc(rel(e.text))}</div></div>`));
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
    /* red is for what is wrong; facts and next steps (routes checked, how to go online) stay grey */
    const list = (rows, cls) => (rows || []).length ? `<ul class="t-callout ${cls}">${rows.map((x) => `<li>${UI.esc(x)}</li>`).join("")}</ul>` : "";
    const tests = (e.tests || []).length ? e.tests.map((t) => `${UI.esc(t.label)}: ${t.ok ? "passed" : "FAILED"}`).join(" · ") : "the project declares no tests";
    add(`<div class="card ${bad ? "tl-error" : ""}">${UI.icon(ok ? "circle-check" : bad ? "circle-x" : "circle-alert", "sm")}<div>
      <div class="t-body-strong" style="font:var(--t-body-strong)">Claude Code task ${UI.esc(String(e.verdict).replace(/_/g, " "))}</div>
      <div class="t-callout text-2">${n("created")} created · ${n("modified")} modified · ${n("deleted")} deleted · tests: ${tests}</div>
      ${list(bad ? (e.reasons || []).concat(e.issues || []) : e.issues, "err-text")}
      ${list((bad ? [] : e.reasons || []).concat(e.notes || []), "text-2")}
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
