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
    async agents() { return (await this.init()).agents; },
    async providers() { return [{ id: "ollama", name: "Ollama" }, { id: "groq", name: "Groq" }, { id: "nim", name: "NVIDIA NIM" }, { id: "opencode", name: "OpenCode Zen" }]; },
    async models(pid) { const base = ["qwen2.5-coder:7b-instruct-q4_K_M", "gpt-oss:20b", "llama3.1:8b"];
      if (pid === "ollama") return base;
      const fam = ["aion-labs/aion-", "amazon/nova-", "anthropic/claude-sonnet-", "anthropic/claude-opus-", "google/gemini-", "meta-llama/llama-", "mistralai/mistral-", "openai/gpt-oss-", "qwen/qwen3-", "deepseek/deepseek-"];
      return fam.flatMap((f) => [1, 2, 3, 4, 5, 6].map((n) => f + n + (n % 2 ? "" : "-instruct"))); },
    async set_role() { return { ok: true, agents: await this.agents() }; },
    async use_recommended_coder() { const a = await this.agents(); a[1].model = "qwen2.5-coder:7b-instruct-q4_K_M"; delete a[1].warning; return { ok: true, agents: a }; },
    async perf() { return { cpu: 14, gpu: 62, vram: 71, ram: 44, vram_text: "5.7 / 8 GB", gpu_temp: 61, cpu_temp: null, power: 112.4 }; },
    async files() { return [{ path: "assets", dir: true }, { path: "assets/hero.webp", size: 81234 }, { path: "css", dir: true }, { path: "css/style.css", size: 5120 },
      { path: "index.html", size: 4210 }, { path: "app.js", size: 1530 }, { path: "README.md", size: 300 }]; },
    async changes() { return [{ path: "css/style.css", added: 6, removed: 2, status: "pending" }, { path: "index.html", added: 41, removed: 0, status: "pending", new: true },
      { path: "app.js", added: 3, removed: 1, status: "accepted" }]; },
    async diff(p) { return { ok: true, path: p, added: 6, removed: 2, status: "pending", rows: [
      { k: "hunk", t: "@@ -12,7 +12,11 @@" }, { k: "ctx", o: 12, n: 12, t: ".hero {" }, { k: "del", o: 13, t: "  background: #333;" },
      { k: "add", n: 13, t: "  background: var(--surface);" }, { k: "add", n: 14, t: "  min-height: 72vh;" }, { k: "ctx", o: 14, n: 15, t: "  display: grid;" },
      { k: "del", o: 15, t: "  color: #999;" }, { k: "add", n: 16, t: "  color: var(--text);" }, { k: "add", n: 17, t: "  place-items: center;" },
      { k: "ctx", o: 16, n: 18, t: "}" }, { k: "add", n: 19, t: ".hero.is-open { outline: 2px solid var(--accent); }" }, { k: "add", n: 20, t: "" }] }; },
    async decide_change() { return { ok: true }; },
    async read_file(p) { return { ok: true, path: p, text: "<!doctype html>\n<html lang=\"en\">\n<head>\n  <meta charset=\"utf-8\">\n  <title>Kiln Coffee</title>\n  <link rel=\"stylesheet\" href=\"css/style.css\">\n</head>\n<body>\n  <header class=\"hero\">\n    <h1>Kiln Coffee</h1>\n  </header>\n</body>\n</html>\n" }; },
    async save_file() { return { ok: true }; },
    _mon: true,
    async monitor() {
      if (!this._mon) return { events: [], state: {}, tokens: {} };
      this._mon = false;
      return { state: { planner: "idle", coder: "streaming", reviewer: "idle" }, tokens: { planner: 3120, coder: 9840, reviewer: 1210 }, events: [
        { type: "step", role: "", step: "Step 2 · Style it" },
        { type: "call_start", role: "planner", call_id: 1, model: "openai/gpt-oss-120b", tokens_est: 2100, prompt: "Plan the build…" },
        { type: "call_end", role: "planner", call_id: 1, ok: true, text: "{\"steps\": [3 steps]}", tokens_in: 2100, tokens_out: 1020, total_ms: 4200, ttft_ms: 600 },
        { type: "call_start", role: "coder", call_id: 2, model: "gpt-oss:20b", tokens_est: 3400, prompt: "Write css/style.css…" },
        { type: "chunk", role: "coder", call_id: 2, text: ":root {\n  --surface: #1a1410;\n  --text: #f4ede4;\n}\n.hero {\n  min-height: 72vh;" },
        { type: "tool_call", role: "coder", name: "write_file", args: { path: "index.html" }, duration_ms: 12, ok: true },
        { type: "parse", role: "coder", outcome: "block", path: "index.html" },
        { type: "call_start", role: "reviewer", call_id: 3, model: "nemotron-3.5", tokens_est: 900, prompt: "Review index.html…" },
        { type: "call_end", role: "reviewer", call_id: 3, ok: true, text: "{\"ok\": true, \"issues\": []}", tokens_in: 900, tokens_out: 310, total_ms: 2100 }] };
    },
    async engine_get() {
      return { backend: "claude_code", backends: { builtin: "Built-in Agent", claude_code: "Claude Code CLI" }, endpoint: "http://127.0.0.1:8082/v1",
        cli: { ok: true, version: "2.1.331", path: "C:/Users/you/.local/bin/claude.exe" },
        proxy: { state: "running", pid: 4120, managed: true, totals: { requests: 42, errors: 1 } },
        upstream: { provider: "llamacpp", host: "192.168.1.20", port: 9931, model: "qwen3-coder" }, upstream_url: "http://192.168.1.20:9931/v1",
        credential: "not needed", providers: [{ id: "llamacpp", name: "llama.cpp" }, { id: "lmstudio", name: "LM Studio" }, { id: "openai", name: "OpenAI" }],
        claude: { timeout_min: 60, idle_timeout_min: 15, run_tests: true, stop_proxy_on_exit: true }, task: null, orphans: [] };
    },
    async engine_set() { return { ok: true, engine: await this.engine_get() }; },
    async engine_provider_defaults() { return { host: "127.0.0.1", port: 9931 }; },
    async proxy_action(a) { return { ok: true, message: "Tandem proxy 1.0.0 answering", proxy: (await this.engine_get()).proxy }; },
    async upstream_test() { return { ok: true, provider: "llama.cpp", latency_ms: 38, model_found: true, tools_accepted: true, models: ["qwen3-coder"] }; },
    async engine_resume() { return { ok: true }; },
    async settings_get() {
      const prov = (id, name, url, o = {}) => Object.assign({ id, name, base_url: url, enabled: true, needs_key: true, has_key: false, builtin: true }, o);
      const sw = ["#7a3a1c", "#283c9e", "#1e7d70", "#8a2f68", "#454a56", "#2c6a42"];
      return { workspace: "C:\\Users\\you\\Documents\\AI Agent Builds\\build-20261117-152039", keep_alive: "30m", ui: {}, design: { uiux_on: true, uiux_installed: true, reactbits_on: true, uiux_version: "UI/UX Pro Max 2.15.0 (MIT, (c) 2024 Next Level Builder)",
          image_providers: [
            { id: "pexels", name: "Pexels", needs_key: true, has_key: true, enabled: true, hotlink: false, rate: "200/hour, 20,000/month", key_url: "https://www.pexels.com/api/", note: "Free key, curated modern photography; the best default for landing pages." },
            { id: "unsplash", name: "Unsplash", needs_key: true, has_key: false, enabled: true, hotlink: true, rate: "50/hour demo, 1,000/hour production", key_url: "https://unsplash.com/developers", note: "Free key; its terms require hotlinking, so these photos are not stored in the build." },
            { id: "pixabay", name: "Pixabay", needs_key: true, has_key: false, enabled: true, hotlink: false, rate: "100 per 60 s", key_url: "https://pixabay.com/api/docs/", note: "Free key; search results are cached 24 h and files are stored locally, as its terms require." },
            { id: "flickr", name: "Flickr", needs_key: true, has_key: false, enabled: true, hotlink: false, rate: "3,600 per hour", key_url: "https://www.flickr.com/services/apps/create/apply/", note: "Free key. Only commercially reusable Creative-Commons and public-domain photos are searched; attribution is mandatory." },
            { id: "openverse", name: "Openverse", needs_key: false, has_key: false, enabled: true, hotlink: false, rate: "20 per minute, 200 per day (anonymous)", key_url: "", note: "No key needed. Creative-Commons and public-domain images from 90+ sources; the licence name is put in the credit line, which CC requires." },
            { id: "commons", name: "Wikimedia Commons", needs_key: false, has_key: false, enabled: true, hotlink: false, rate: "no published limit; be polite", key_url: "", note: "No key needed. Public-domain and CC media; strong for places, food, objects and history, weaker for polished commercial photography." }] }, agent: { command_mode: "ask", project_allow: ["npm run *"], instructions: ["TANDEM.md"] },
        wallpaper: { preset: "Ember", path: "", blur: 18, dim: 0.55, reduce_effects: false },
        presets: ["Ember", "Midnight", "Aurora", "Dusk", "Graphite", "Forest"].map((n, i) => ({ name: n, thumb: `data:image/svg+xml,${encodeURIComponent(`<svg xmlns='http://www.w3.org/2000/svg' width='160' height='90'><defs><radialGradient id='g' cx='.3' cy='.3'><stop offset='0' stop-color='#fff' stop-opacity='.35'/><stop offset='1' stop-color='#000' stop-opacity='0'/></radialGradient></defs><rect width='160' height='90' fill='${sw[i]}'/><rect width='160' height='90' fill='url(#g)'/></svg>`).replace(/'/g, "%27")}` })),
        providers: [prov("ollama", "Ollama", "http://localhost:11434", { local: true, needs_key: false }), prov("groq", "Groq", "https://api.groq.com/openai/v1", { has_key: true }),
          prov("nvidia", "NVIDIA NIM", "https://integrate.api.nvidia.com/v1", { has_key: true }), prov("opencode", "OpenCode Zen", "https://opencode.ai/zen/v1"),
          prov("openrouter", "OpenRouter", "https://openrouter.ai/api/v1", { enabled: false }), prov("anthropic", "Anthropic", "https://api.anthropic.com", { enabled: false })] };
    },
    async set_provider() { return { ok: true }; }, async set_design() { return { ok: true }; },
    async set_image_provider() { return { ok: true }; }, async set_image_key() { return { ok: true }; },
    async test_image_provider() { return { ok: true, message: "OK: 3 results" }; }, async open_image_key_page() { return { ok: true }; }, async set_command_mode() { return { ok: true }; }, async instructions_file() { return { ok: true, path: "TANDEM.md" }; },
    async permissions_get() { return { mode: "ask", workspace: "build", rules: [
      { kind: "allow", rule: "Bash(npm run *)", scope: "local" }, { kind: "ask", rule: "Edit(package.json)", scope: "project" },
      { kind: "deny", rule: "Read(./.env)", scope: "user" }], safe: ["Bash(npm run build)", "Bash(git diff *)"], deny: ["Bash(git push *)"] }; },
    async hooks_get() { return { trusted: false, project_hooks: true, events: [], hooks: [
      { scope: "user", event: "PreToolUse", matcher: "run_command", if: "Bash(rm *)", command: "python ~/hooks/no_rm.py", timeout: 10, onFailure: "block" },
      { scope: "project", event: "StepDone", matcher: "*", if: "", command: "npm run lint", timeout: 120, onFailure: "continue" }] }; },
    async hooks_file() { return { ok: true, path: ".tandem/settings.json" }; }, async set_trust() { return this.hooks_get(); },
    async permission_add() { return { ok: true, ...(await this.permissions_get()) }; }, async permission_remove() { return { ok: true }; }, async set_key() { return { ok: true }; },
    async test_provider() { return { ok: true, status: 200, message: "ok" }; },
    async set_wallpaper(f) { return f; }, async pick_wallpaper() { return { ok: false }; }, async set_ui() { return { ok: true }; },
    async open_folder() { return { ok: true }; }, async new_workspace() { return { ok: true }; }, async choose_workspace() { return { ok: false }; },
    async terminal_run() { return { ok: true }; }, async terminal_stop() { return { ok: true }; },
    async memory() { return { sessions: 3, files: 12, facts: ["Uses Inter"], last_goal: "Kiln coffee landing page" }; },
    async visual_qa() {
      /* One mobile viewport that changed and was critiqued, one desktop viewport that did not change and so
         cost no vision call -- plus a category nothing measured, which must read "not measured". */
      const shot = (w, h, bg) => "data:image/svg+xml;base64," + btoa(
        `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${w} ${h}"><rect width="${w}" height="${h}" fill="${bg}"/>` +
        `<rect x="${w * 0.08}" y="${h * 0.1}" width="${w * 0.84}" height="${h * 0.22}" rx="12" fill="#d88a54"/>` +
        `<rect x="${w * 0.08}" y="${h * 0.4}" width="${w * 0.5}" height="18" rx="6" fill="#f5f2ed"/></svg>`);
      return { ok: true, has_round: true, cached: false, max_shot_width: 1024,
        brief: { fonts: { display: "Fraunces", body: "Inter" },
                 palette: { bg: "#1a1210", surface: "#241a17", accent: "#d88a54", text: "#f5f2ed" },
                 hero: { headline: "Roasted in small batches" } },
        viewports: [
          { viewport: "375x812", changed: true, diff: 0.21, regression: true, bytes: 920000, sent_bytes: 86000,
            shot: shot(375, 640, "#1a1210"), previous: shot(375, 640, "#2b2b2b") },
          { viewport: "1366x768", changed: false, diff: 0, regression: false, bytes: 1480000, sent_bytes: 0,
            shot: shot(1366, 700, "#1a1210"), previous: "" }],
        fixes: [{ selector: ".hero h1", property: "font-size", value: "clamp(2.5rem, 6vw, 4.5rem)", why: "the headline is smaller than the body copy on mobile" }],
        scores: {
          functional: { value: 100, measured: true, checks: 6, failed: 0, failures: [], notes: [] },
          visual: { value: 67, measured: true, checks: 3, failed: 1, notes: ["vision rubric 82/100 over 8 dimensions"],
                    failures: ["critique: .hero h1 font-size - the headline is smaller than the body copy on mobile"] },
          technical: { value: 100, measured: true, checks: 2, failed: 0, failures: [], notes: [] },
          accessibility: { value: null, measured: false, checks: 0, failed: 0, failures: [],
                           notes: ["no Vision model configured (Settings > Images)"] } },
        not_measured: ["accessibility"],
        assets: [{ purpose: "hero", src: "assets/images/hero/roasted-beans.jpg", alt: "Roasted beans cooling on a copper tray",
                   provider: "pexels", width: 1600, height: 900, fallback: false },
                 { purpose: "card", src: "assets/images/products/placeholder.svg", alt: "", provider: "", width: 800, height: 800, fallback: true }],
        history: [{ cached: false, viewports: 2, fixes: 3, regressions: 0 }, { cached: true, viewports: 2, fixes: 1, regressions: 1 }] };
    },
  };

  let api = null;
  const ready = new Promise((resolve) => {
    if (window.pywebview && window.pywebview.api) { api = window.pywebview.api; resolve(); return; }
    let done = false;
    window.addEventListener("pywebviewready", () => { if (!done) { done = true; api = window.pywebview.api; resolve(); } });
    // the mock is used ONLY when asked for (?mock=1: screenshots / design work), never as a silent fallback
    if (/[?&]mock=1(?![0-9])/.test(location.search)) { done = true; api = window.TANDEM_MOCK || MOCK; window.TANDEM_IS_MOCK = true; resolve(); }
    else setTimeout(() => { if (!done) console.error("pywebview bridge not ready after 10 s"); }, 10000);
  });

  window.Bridge = {
    ready,
    call: async (name, ...args) => { await ready; try { return await api[name](...args); } catch (e) { console.error(name, e); return null; } },
    get isMock() { return !!window.TANDEM_IS_MOCK; },
    mock: MOCK,
  };
})();
