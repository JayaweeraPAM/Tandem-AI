/* Sidebar: Agents (compact rows, inline provider/model pickers, warning badge + popover), System performance
   (one card of four mini rings, details popover), Folder memory (one row -> popover), workspace chip, Stop. */
(function () {
  "use strict";
  const $ = (s, el = document) => el.querySelector(s);
  const NAMES = { planner: "Planner", coder: "Coder", reviewer: "Reviewer" };
  const S = { agents: [], open: null, providers: null };

  function shell() {
    $("#sidebar").innerHTML = `
      <div class="sb-section">
        <div class="sb-title">Agents</div>
        <div class="group" id="agentList"></div>
      </div>
      <div class="sb-section">
        <div class="sb-title">System</div>
        <button class="perf-card" id="perfCard" aria-label="System performance details"></button>
      </div>
      <div class="sb-section">
        <div class="group"><button class="row-item clickable sb-row" id="memRow">${UI.icon("brain")}
          <span class="label">Memory</span><span class="text-3 t-callout" id="memCount">0 sessions</span>${UI.icon("chevron-right", "sm")}</button></div>
      </div>
      <div class="sb-foot">
        <button class="chip sb-wschip" id="wsChip"></button>
        <button class="btn destructive lg sb-stop" id="stopBtn">${UI.icon("square", "sm")}Stop</button>
      </div>`;
    $("#memRow").addEventListener("click", openMemory);
    $("#perfCard").addEventListener("click", openPerf);
    $("#stopBtn").addEventListener("click", () => { Bridge.call("stop"); UI.toast("Stopping after the current step…"); });
  }

  /* ── agents ─────────────────────────────────────────────────────────────── */
  function renderAgents() {
    const list = $("#agentList");
    list.innerHTML = "";
    S.agents.forEach((a) => {
      const sub = a.same_as_planner ? "Same as Planner" : `${a.provider_name} · ${a.model || "no model"}`;
      const row = document.createElement("div");
      row.className = "agent-row" + (S.open === a.role ? " open" : "");
      row.innerHTML = `
        <button class="row-item clickable agent-head" aria-expanded="${S.open === a.role}">
          <span class="dot ${a.role}"></span>
          <span class="label"><span class="agent-name">${NAMES[a.role]}</span><span class="sub" data-tip="${UI.esc(sub)}">${UI.esc(sub)}</span></span>
          ${a.warning ? `<span class="badge warn agent-warn" role="button" tabindex="0" aria-label="Warning">${UI.icon("triangle-alert", "sm")}</span>` : ""}
          <span class="dot ${a.online ? "ok" : ""}" data-tip="${a.online ? "Online" : "Not reachable"}"></span>
        </button>
        <div class="agent-edit"></div>`;
      row.querySelector(".agent-head").addEventListener("click", (e) => {
        if (e.target.closest(".agent-warn")) return;
        S.open = S.open === a.role ? null : a.role;
        renderAgents();
      });
      const warn = row.querySelector(".agent-warn");
      if (warn) warn.addEventListener("click", (e) => { e.stopPropagation(); warningPopover(warn, a); });
      if (S.open === a.role) buildEditor(row.querySelector(".agent-edit"), a);
      list.appendChild(row);
    });
  }

  function warningPopover(anchor, a) {
    const pop = UI.menu([], anchor);
    pop.classList.add("info-pop");
    pop.innerHTML = `<div class="info-body"><div class="t-body-strong" style="font:var(--t-body-strong)">${NAMES[a.role]} may be slow</div>
      <div class="t-callout text-2">${UI.esc(a.warning)}</div>
      ${a.fix ? `<button class="btn primary" id="useRec">Use recommended model</button><div class="t-caption text-3">qwen2.5-coder:7b-instruct-q4_K_M</div>` : ""}</div>`;
    const b = pop.querySelector("#useRec");
    if (b) b.addEventListener("click", async () => {
      const r = await Bridge.call("use_recommended_coder");
      UI.closePopover();
      if (r && r.agents) { S.agents = r.agents; renderAgents(); emitAgents(); }
      UI.toast("Coder set to qwen2.5-coder:7b", "ok");
    });
  }

  async function buildEditor(el, a) {
    if (!S.providers) S.providers = (await Bridge.call("providers")) || [];
    el.innerHTML = `<div class="edit-row"><span class="t-callout text-2">Provider</span><button class="select" data-k="p"></button></div>
      <div class="edit-row"><span class="t-callout text-2">Model</span><button class="select" data-k="m"></button></div>`;
    const provOpts = (a.role === "reviewer" ? [{ label: "Same as Planner", value: "__same" }] : [])
      .concat(S.providers.map((p) => ({ label: p.name, value: p.id })));
    const applyRole = (r) => {
      if (r && r.agents) { S.agents = r.agents; renderAgents(); emitAgents(); }
      if (r && r.ok === false && r.error) UI.toast(r.error, "err", 6000);
    };
    const provSel = UI.select(el.querySelector('[data-k="p"]'), provOpts, a.same_as_planner ? "__same" : a.provider, async (v) => {
      applyRole(v === "__same" ? await Bridge.call("set_role", a.role, "", "", true)
        : await Bridge.call("set_role", a.role, v, ""));
    });
    const mBtn = el.querySelector('[data-k="m"]');
    if (a.same_as_planner) { mBtn.disabled = true; mBtn.innerHTML = "<span>Planner's model</span>"; return; }
    const models = (await Bridge.call("models", a.provider)) || [];
    if (a.model && !models.includes(a.model)) models.unshift(a.model);
    UI.select(mBtn, models.map((m) => ({ label: m, value: m })), a.model, async (v) => {
      applyRole(await Bridge.call("set_role", a.role, a.provider, v));
    });
    void provSel;
  }

  function emitAgents() { App.state.agents = S.agents; (App.handlers.agents || []).forEach((f) => f({ type: "agents", agents: S.agents })); }

  /* ── performance: four mini rings in one card, details on click ─────────── */
  let perfData = null;
  function renderPerf(p) {
    perfData = p;
    const ring = (label, v, color) => `<span class="perf-item"><span class="ring" style="--v:${v ?? 0};--ring-c:${color}">
      <span>${v == null ? "–" : v}</span></span><span class="t-caption text-3">${label}</span></span>`;
    $("#perfCard").innerHTML = ring("CPU", p.cpu, "var(--blue)") + ring("GPU", p.gpu, "var(--purple)") +
      ring("VRAM", p.vram, "var(--orange)") + ring("RAM", p.ram, "var(--teal)");
  }
  function openPerf() {
    if (!perfData) return;
    const p = perfData;
    const pop = UI.menu([], $("#perfCard"));
    pop.classList.add("info-pop");
    pop.innerHTML = `<div class="info-body"><div class="t-body-strong" style="font:var(--t-body-strong)">System</div>
      <div class="kv"><span>VRAM</span><span>${UI.esc(p.vram_text)}</span><span>GPU temperature</span><span>${p.gpu_temp ?? "–"} °C</span>
      <span>CPU temperature</span><span>${p.cpu_temp ?? "–"} °C</span><span>Power</span><span>${p.power} W</span></div></div>`;
  }
  async function pollPerf() {
    const p = await Bridge.call("perf");
    if (p) renderPerf(p);
    setTimeout(pollPerf, document.hidden ? 6000 : 2000);
  }

  /* ── memory: one row, details in a popover ───────────────────────────────── */
  let mem = { sessions: 0, files: 0, facts: [], last_goal: "" };
  async function loadMemory() {
    mem = (await Bridge.call("memory")) || mem;
    $("#memCount").textContent = `${mem.sessions} session${mem.sessions === 1 ? "" : "s"}`;
  }
  function openMemory() {
    const pop = UI.menu([], $("#memRow"));
    pop.classList.add("info-pop");
    pop.innerHTML = `<div class="info-body"><div class="t-body-strong" style="font:var(--t-body-strong)">Folder memory</div>
      <div class="kv"><span>Sessions</span><span>${mem.sessions}</span><span>Files logged</span><span>${mem.files}</span>
      <span>Facts</span><span>${mem.facts.length}</span></div>
      ${mem.last_goal ? `<div class="t-callout text-2">Last goal: ${UI.esc(mem.last_goal)}</div>` : `<div class="t-callout text-3">Nothing remembered for this folder yet.</div>`}</div>`;
  }

  /* ── wiring ─────────────────────────────────────────────────────────────── */
  App.on("init", (e) => {
    shell();
    S.agents = e.state.agents || [];
    renderAgents();
    const ws = $("#wsChip");
    ws.innerHTML = UI.icon("folder", "sm") + `<span>${UI.esc(e.state.workspace_name || "")}</span>`;
    ws.dataset.tip = e.state.workspace || "";
    loadMemory();
    pollPerf();
  });
  App.on("agents", (e) => { if (e.agents !== S.agents) { S.agents = e.agents; renderAgents(); } });
  App.on("running", (e) => { if (!e.running) loadMemory(); });
})();
