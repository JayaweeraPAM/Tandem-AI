/* Sidebar: Agents (agents-panel.js), System performance
   (one card of four mini rings, details popover), Folder memory (one row -> popover), workspace chip, Stop. */
(function () {
  "use strict";
  const $ = (s, el = document) => el.querySelector(s);
  const NAMES = { planner: "Planner", coder: "Coder", reviewer: "Reviewer" };
  const S = { agents: [] };

  function shell() {
    $("#sidebar").innerHTML = `
      <div class="sb-section">
        <div class="sb-title">Agents</div>
        <div id="agentList"></div>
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

  /* ── agents: AgentsPanel (agents-panel.js) renders the preset switcher, rows and editors ───────────────── */
  function emitAgents() { App.state.agents = S.agents; (App.handlers.agents || []).forEach((f) => f({ type: "agents", agents: S.agents })); }

  /* ── performance: four mini rings in one card, details on click ─────────── */
  let perfData = null;
  function renderPerf(p) {
    perfData = p;
    /* no data reads "N/A", never a bare dash; a GPU that reports 0 % while its memory total is known is "idle" */
    const ring = (label, v, color, idle) => {
      const txt = v == null ? "N/A" : (idle && v === 0 ? "idle" : v);
      return `<span class="perf-item" aria-label="${label}: ${txt}${typeof txt === "number" ? " percent" : ""}"><span class="ring${v == null ? " na" : ""}" style="--v:${v ?? 0};--ring-c:${color}">
        <span>${txt}</span></span><span class="t-caption text-3">${label}</span></span>`;
    };
    $("#perfCard").innerHTML = ring("CPU", p.cpu, "var(--blue)") + ring("GPU", p.gpu, "var(--purple)", true) +
      ring("VRAM", p.vram, "var(--orange)", true) + ring("RAM", p.ram, "var(--teal)");
    if (window.AgentsPanel) AgentsPanel.setHardware(p.vram_total_gb || null);      // the detected total feeds the fit logic
  }
  function openPerf() {
    if (!perfData) return;
    const p = perfData;
    const pop = UI.menu([], $("#perfCard"));
    pop.classList.add("info-pop");
    pop.innerHTML = `<div class="info-body"><div class="t-body-strong" style="font:var(--t-body-strong)">System</div>
      <div class="kv"><span>VRAM</span><span>${UI.esc(p.vram_text === "n/a" ? "N/A (no NVIDIA GPU detected)" : p.vram_text)}</span><span>GPU temperature</span><span>${p.gpu_temp ?? "–"} °C</span>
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
    AgentsPanel.mount($("#agentList"), (list) => { S.agents = list; emitAgents(); });
    AgentsPanel.set(S.agents);
    const ws = $("#wsChip");
    ws.innerHTML = UI.icon("folder", "sm") + `<span>${UI.esc(e.state.workspace_name || "")}</span>`;
    ws.dataset.tip = e.state.workspace || "";
    loadMemory();
    pollPerf();
  });
  App.on("agents", (e) => { if (e.agents !== S.agents) { S.agents = e.agents; AgentsPanel.set(S.agents); } });
  App.on("running", (e) => { if (!e.running) loadMemory(); });
})();
