/* The single door to Python. In the app: window.pywebview.api. In a plain browser (screenshots, design work):
   a mock with realistic data, so every view can be rendered without the engine. */
(function () {
  "use strict";
  const MOCK = {
    _events: [],
    async init() {
      return {
        workspace: "C:\\Users\\you\\Documents\\AI Agent Builds\\build-20261117-152039",
        workspace_name: "build-20261117-152039",
        agents: [
          { role: "planner", provider_name: "Groq", model: "openai/gpt-oss-120b", online: true },
          { role: "coder", provider_name: "Ollama", model: "gpt-oss:20b", online: true, warning: "gpt-oss:20b needs ~13.9 GB, likely over your 8 GB of VRAM." },
          { role: "reviewer", provider_name: "NVIDIA NIM", model: "nemotron-3.5", online: true },
        ],
        goal_types: ["Write code", "Fix bug", "Refactor", "Research", "Web Design"],
        tiers: { simple: "Simple", normal: "Normal", premium: "Premium", custom: "Custom" }, tier: "premium",
        run_modes: { review: "Review plan then run", auto: "Auto-run" }, run_mode: "auto",
        engines: { solo: "Solo", trio: "Trio", team: "Team" }, engine: "trio", running: false,
      };
    },
    async events() { const e = this._events; this._events = []; return { events: e, running: false, tokens: 0, elapsed: 0 }; },
    async run() { return { ok: true }; }, async stop() { return { ok: true }; },
    async approve_plan() { return { ok: true }; }, async reject_plan() { return { ok: true }; },
    async answer() { return { ok: true }; }, async set_option() { return { ok: true }; },
    async window_action() { return { ok: true }; }, async backdrop() { return null; },
    async probe_agents() { return { ok: true }; },
  };

  let api = null;
  const ready = new Promise((resolve) => {
    if (window.pywebview && window.pywebview.api) { api = window.pywebview.api; resolve(); return; }
    let done = false;
    window.addEventListener("pywebviewready", () => { if (!done) { done = true; api = window.pywebview.api; resolve(); } });
    // the mock is used ONLY when asked for (?mock=1: screenshots / design work), never as a silent fallback
    if (/[?&]mock=1/.test(location.search)) { done = true; api = window.TANDEM_MOCK || MOCK; window.TANDEM_IS_MOCK = true; resolve(); }
    else setTimeout(() => { if (!done) console.error("pywebview bridge not ready after 10 s"); }, 10000);
  });

  window.Bridge = {
    ready,
    call: async (name, ...args) => { await ready; try { return await api[name](...args); } catch (e) { console.error(name, e); return null; } },
    get isMock() { return !!window.TANDEM_IS_MOCK; },
    mock: MOCK,
  };
})();
