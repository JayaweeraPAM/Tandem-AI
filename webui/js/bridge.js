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
        agents: MOCK.agentList(),
        goal_types: ["Write code", "Fix bug", "Refactor", "Research", "Web Design", "Full-stack app"],
        tiers: { simple: "Simple", normal: "Normal", premium: "Premium", custom: "Custom" }, tier: "premium",
        run_modes: { review: "Review plan then run", auto: "Auto-run" }, run_mode: "auto",
        engines: { solo: "Solo", trio: "Trio", team: "Team" }, engine: "trio", running: false,
        account: MOCK._acct(),
      };
    },
    // OpenRouter account in the title bar: ?account=in starts signed in
    _signedIn: new URLSearchParams(location.search).get("account") === "in",
    _acct() { return this._signedIn ? { signed_in: true, masked: "sk-or-v1-…9f2c" } : { signed_in: false, masked: "" }; },
    async account_status() {
      if (this._signedIn) setTimeout(() => this._events.push({ type: "account", signed_in: true, masked: "sk-or-v1-…9f2c", label: "Tandem AI",
        usage: 1.37, limit: 10, limit_remaining: 8.63, is_free_tier: false, ok: true, error: "" }), 400);
      return this._acct();
    },
    async openrouter_sign_in() {
      this._events.push({ type: "account", signed_in: false, state: "waiting", error: "" });
      this._signTimer = setTimeout(() => { this._signedIn = true; this._events.push({ type: "account", signed_in: true, state: "signed_in", error: "" }); }, 2500);
      return { ok: true, state: "waiting" };
    },
    async openrouter_cancel_sign_in() { clearTimeout(this._signTimer); this._events.push({ type: "account", signed_in: false, state: "cancelled", error: "" }); return { ok: true }; },
    async openrouter_sign_out() { this._signedIn = false; this._events.push({ type: "account", signed_in: false, state: "signed_out" }); return { ok: true }; },
    async open_openrouter_keys() { return { ok: true }; },
    async events() { const e = this._events; this._events = []; return { events: e, running: false, tokens: 0, elapsed: 0 }; },
    async run() { return { ok: true }; }, async stop() { return { ok: true }; },
    async approve_plan() { return { ok: true }; }, async reject_plan() { return { ok: true }; },
    async answer() { return { ok: true }; }, async set_option() { return { ok: true }; },
    async window_action() { return { ok: true }; }, async backdrop() { return null; },
    async probe_agents() { return { ok: true }; },
    async agents() { return MOCK.agentList(); },
    agentList() {
      const q = new URLSearchParams(location.search), P = this._roles;
      const base = { vram_gb: 8, num_ctx: 16384 };
      const mk = (role, o) => Object.assign({ role, same_as_planner: false, online: true, loaded: true, reasoning: false, ...base }, o);
      const pl = mk("planner", { provider: P.planner.provider, provider_name: this._pname(P.planner.provider), model: P.planner.model, local: this._islocal(P.planner.provider) });
      const co = mk("coder", { provider: P.coder.provider, provider_name: this._pname(P.coder.provider), model: P.coder.model, local: this._islocal(P.coder.provider),
        online: q.get("offline") !== "1", reasoning: /gpt-oss|qwen3|r1/i.test(P.coder.model), engine_upstream: true, upstream_url: "http://192.168.50.152:9931/v1" });
      const rv = P.reviewer.same ? mk("reviewer", { same_as_planner: true, provider: pl.provider, provider_name: pl.provider_name, model: pl.model, local: pl.local })
        : mk("reviewer", { provider: P.reviewer.provider, provider_name: this._pname(P.reviewer.provider), model: P.reviewer.model, local: this._islocal(P.reviewer.provider) });
      return [pl, co, rv].map((a) => { const w = a.local && /80b|gpt-oss:20b/i.test(a.model) ? `${a.model} needs ~54 GB` : ""; return w ? Object.assign(a, { warning: w, fix: a.role === "coder" }) : a; });
    },
    _roles: { planner: { provider: "openrouter", model: "particle-ai/particle-1:free" }, coder: { provider: "llamacpp", model: "Qwen3-Coder-Next-80B" }, reviewer: { same: true } },
    _pname(id) { return { openrouter: "OpenRouter", llamacpp: "llama.cpp", ollama: "Ollama", groq: "Groq" }[id] || id; },
    _islocal(id) { return id === "llamacpp" || id === "ollama"; },
    _prefs: {},
    async pref_get(k) { return this._prefs[k] || ""; }, async pref_set(k, v) { this._prefs[k] = v; return { ok: true }; },
    async pick_gguf() { return { ok: true, path: "C:/models/Qwen2.5-Coder-7B-Q4_K_M.gguf", name: "Qwen2.5-Coder-7B-Q4_K_M.gguf" }; },
    async providers() { return [{ id: "llamacpp", name: "llama.cpp", local: true, kind: "openai" }, { id: "ollama", name: "Ollama", local: true, kind: "ollama" },
      { id: "openrouter", name: "OpenRouter", local: false, kind: "openai" }, { id: "groq", name: "Groq", local: false, kind: "openai" }]; },
    async provider_usage() {
      const b = (r, i, o, e = 0) => ({ requests: r, errors: e, tokens_in: i, tokens_out: o, estimated: 0 }), z = b(0, 0, 0);
      const u = (k) => (k ? { today: b(12 * k, 41200 * k, 9800 * k), week: b(48 * k, 182000 * k, 40100 * k, 1), month: b(190 * k, 760000 * k, 151000 * k, 3), total: b(420 * k, 1900000 * k, 380000 * k, 5) } : { today: z, week: z, month: z, total: z });
      const p = (id, name, o = {}) => ({ id, name, local: false, enabled: true, needs_key: true, has_key: true, status: "ok", usage: u(0), limits: {}, has_account: false, ...o });
      const off = { enabled: false, has_key: false, status: "" }, reset = Date.now() / 1000 + 2400;
      return [p("ollama", "Ollama", { local: true, needs_key: false, has_key: false, usage: u(2) }), p("openrouter", "OpenRouter", { usage: u(1), has_account: true }),
        p("orcarouter", "OrcaRouter", { has_account: true }), p("groq", "Groq", { usage: u(3), limits: { requests: { limit: 1000, remaining: 130, reset_at: reset } } }),
        p("gemini", "Google Gemini", { has_key: false, status: "" }), p("anthropic", "Anthropic", off), p("openai", "OpenAI", off), p("deepseek", "DeepSeek", off), p("mistral", "Mistral", off), p("together", "Together", off)];
    },
    async provider_account(id) {
      await new Promise((r) => setTimeout(r, 300));
      return id === "openrouter" ? { ok: true, usage_monthly: 0, credits: { total: 0, used: 0 }, free_requests: { used: 12, limit: 50 } }
        : { ok: true, balances: [{ label: "Wallet", amount: 12.4, currency: "USD" }] };
    },
    async models_info(pid) {
      await new Promise((r) => setTimeout(r, 250));
      const q = new URLSearchParams(location.search);
      if (pid === "llamacpp") {
        const n = q.get("llama");
        if (n === "err") return { ok: false, error: "Connection refused (192.168.1.20:9931)", models: [] };
        if (n === "0") return { ok: true, models: [] };
        if (n === "1") return { ok: true, models: [{ id: "Qwen3-Coder-Next-80B", context: 131072, size_gb: 48 }] };
        return { ok: true, models: [{ id: "Qwen3-Coder-Next-80B", context: 131072, size_gb: 48 }, { id: "Qwen2.5-Coder-7B-Instruct-Q4_K_M", context: 32768, size_gb: 4.7 }, { id: "gpt-oss-20b-Q4_K_M", context: 131072, size_gb: 12 }] };
      }
      if (pid === "ollama") return { ok: true, models: ["qwen2.5-coder:7b-instruct-q4_K_M", "gpt-oss:20b", "llama3.1:8b", "qwen3:32b"].map((id) => ({ id, size_gb: null })) };
      const fam = ["particle-ai/particle-", "aion-labs/aion-", "amazon/nova-", "anthropic/claude-sonnet-", "anthropic/claude-opus-", "google/gemini-", "meta-llama/llama-3.3-", "mistralai/devstral-", "mistralai/mistral-",
        "openai/gpt-oss-", "qwen/qwen3-coder-", "qwen/qwen3-", "deepseek/deepseek-r1-", "deepseek/deepseek-v3-", "nvidia/nemotron-", "x-ai/grok-"];
      const out = [];
      fam.forEach((f, fi) => { for (let n = 1; n <= 20; n++) { const free = (n + fi) % 4 === 0;
        out.push({ id: f + n + (free ? ":free" : n % 7 === 0 ? ":thinking" : ""), context: [8192, 32768, 131072, 200000, 1048576][(n + fi) % 5], free, price_in: free ? 0 : 0.0000002 * n, price_out: free ? 0 : 0.0000008 * n }); } });
      return { ok: true, models: out };
    },
    async set_role(role, provider, model, same) {
      const R = this._roles;
      if (same) R.reviewer = { same: true };
      else { const cur = R[role].provider === provider ? R[role].model : ""; R[role] = { provider: provider || R[role].provider, model: model || cur || (provider === "ollama" ? "llama3.1:8b" : "openai/gpt-oss-1") }; }
      return { ok: true, agents: this.agentList() };
    },
    async use_recommended_coder() { this._roles.coder = { provider: "ollama", model: "qwen2.5-coder:7b-instruct-q4_K_M" }; return { ok: true, agents: this.agentList() }; },
    async perf() { return { cpu: 14, cpu_cores: 16, ram_text: "14.0 of 32 GB", gpu: new URLSearchParams(location.search).get("nogpu") ? null : 62, vram: new URLSearchParams(location.search).get("nogpu") ? null : 71, ram: 44, vram_text: "5.7 / 8 GB", vram_total_gb: new URLSearchParams(location.search).get("nogpu") ? null : 8, gpu_temp: 61, cpu_temp: null, power: 112.4 }; },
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
        { type: "call_end", role: "planner", call_id: 1, ok: true, text: JSON.stringify({ complexity: "medium", reasoning: "A single page with a menu and a booking form.", steps: [
            { id: "s1", title: "Page structure", files: ["index.html"], instruction: "Write the **header**, menu and booking form." },
            { id: "s2", title: "Style it", files: ["css/style.css", "app.js"], instruction: "Warm palette, large photos." }], design_brief: { mood: "Warm and calm", palette: ["#1a1410", "#f0b052"] } }), tokens_in: 2100, tokens_out: 1020, total_ms: 4200, ttft_ms: 600 },
        { type: "call_start", role: "coder", call_id: 2, model: "gpt-oss:20b", tokens_est: 3400, prompt: "Write css/style.css…" },
        { type: "chunk", role: "coder", call_id: 2, text: ":root {\n  --surface: #1a1410;\n  --text: #f4ede4;\n}\n.hero {\n  min-height: 72vh;" },
        { type: "tool_call", role: "coder", name: "write_file", args: { path: "index.html" }, duration_ms: 12, ok: true },
        { type: "tool_start", role: "coder", name: "Bash", tool_use_id: "t2", source: "claude_code", args: { command: "npm test", description: "Run the tests" } },
        { type: "parse", role: "coder", outcome: "block", path: "index.html" },
        { type: "call_start", role: "reviewer", call_id: 3, model: "nemotron-3.5", tokens_est: 900, prompt: "Review index.html…" },
        { type: "call_end", role: "reviewer", call_id: 3, ok: true, text: JSON.stringify({ problems: [{ file: "index.html", quote: "<img src=hero.webp>", problem: "The hero photo has no alternative text.", fix: "Add an alt text that describes the photo." }] }), tokens_in: 900, tokens_out: 310, total_ms: 2100 }] };
    },
    async engine_get() {
      return { backend: "claude_code", backends: { builtin: "Built-in Agent", claude_code: "Claude Code CLI" }, endpoint: "http://127.0.0.1:8082/v1",
        cli: { ok: true, version: "2.1.331", path: "C:/Users/you/.local/bin/claude.exe" },
        proxy: { state: "running", pid: 4120, managed: true, totals: { requests: 42, errors: 1 } },
        upstream: { provider: "llamacpp", host: "192.168.1.20", port: 9931, model: "qwen3-coder" }, upstream_url: "http://192.168.1.20:9931/v1",
        credential: "not needed", providers: [{ id: "llamacpp", name: "llama.cpp" }, { id: "lmstudio", name: "LM Studio" }, { id: "openai", name: "OpenAI" }],
        claude: { timeout_min: 60, idle_timeout_min: 15, run_tests: true, stop_proxy_on_exit: true, planner_spec: true, code_review: true, subagents: true }, task: null, orphans: [] };
    },
    async engine_set() { return { ok: true, engine: await this.engine_get() }; },
    async engine_provider_defaults() { return { host: "127.0.0.1", port: 9931 }; },
    async proxy_action(a) { return { ok: true, message: "Tandem proxy 1.0.0 answering", proxy: (await this.engine_get()).proxy }; },
    async upstream_test() { return { ok: true, provider: "llama.cpp", latency_ms: 38, model_found: true, tools_accepted: true, models: ["qwen3-coder"] }; },
    async engine_resume() { return { ok: true }; },
    async settings_get() {
      const prov = (id, name, url, o = {}) => Object.assign({ id, name, base_url: url, enabled: true, needs_key: true, has_key: false, builtin: true }, o);
      const sw = ["#B8782E"];
      return { workspace: "C:\\Users\\you\\Documents\\AI Agent Builds\\build-20261117-152039", keep_alive: "30m", ui: {}, design: { uiux_on: true, uiux_installed: true, reactbits_on: true, uiux_version: "UI/UX Pro Max 2.15.0 (MIT, (c) 2024 Next Level Builder)",
          image_providers: [
            { id: "pexels", name: "Pexels", needs_key: true, has_key: true, enabled: true, hotlink: false, rate: "200/hour, 20,000/month", key_url: "https://www.pexels.com/api/", note: "Free key, curated modern photography; the best default for landing pages." },
            { id: "unsplash", name: "Unsplash", needs_key: true, has_key: false, enabled: true, hotlink: true, rate: "50/hour demo, 1,000/hour production", key_url: "https://unsplash.com/developers", note: "Free key; its terms require hotlinking, so these photos are not stored in the build." },
            { id: "pixabay", name: "Pixabay", needs_key: true, has_key: false, enabled: true, hotlink: false, rate: "100 per 60 s", key_url: "https://pixabay.com/api/docs/", note: "Free key; search results are cached 24 h and files are stored locally, as its terms require." },
            { id: "flickr", name: "Flickr", needs_key: true, has_key: false, enabled: true, hotlink: false, rate: "3,600 per hour", key_url: "https://www.flickr.com/services/apps/create/apply/", note: "Free key. Only commercially reusable Creative-Commons and public-domain photos are searched; attribution is mandatory." },
            { id: "openverse", name: "Openverse", needs_key: false, has_key: false, enabled: true, hotlink: false, rate: "20 per minute, 200 per day (anonymous)", key_url: "", note: "No key needed. Creative-Commons and public-domain images from 90+ sources; the licence name is put in the credit line, which CC requires." },
            { id: "commons", name: "Wikimedia Commons", needs_key: false, has_key: false, enabled: true, hotlink: false, rate: "no published limit; be polite", key_url: "", note: "No key needed. Public-domain and CC media; strong for places, food, objects and history, weaker for polished commercial photography." }] }, agent: { command_mode: "ask", project_allow: ["npm run *"], instructions: ["TANDEM.md"] },
        wallpaper: { preset: "Dune", path: "", blur: 8, dim: 0.36, reduce_effects: false },
        presets: ["Dune"].map((n, i) => ({ name: n, thumb: `data:image/svg+xml,${encodeURIComponent(`<svg xmlns='http://www.w3.org/2000/svg' width='160' height='90'><defs><radialGradient id='g' cx='.3' cy='.3'><stop offset='0' stop-color='#fff' stop-opacity='.35'/><stop offset='1' stop-color='#000' stop-opacity='0'/></radialGradient></defs><rect width='160' height='90' fill='${sw[i]}'/><rect width='160' height='90' fill='url(#g)'/></svg>`).replace(/'/g, "%27")}` })),
        providers: [prov("ollama", "Ollama", "http://localhost:11434", { local: true, needs_key: false }), prov("groq", "Groq", "https://api.groq.com/openai/v1", { has_key: true }),
          prov("nvidia", "NVIDIA NIM", "https://integrate.api.nvidia.com/v1", { has_key: true }), prov("opencode", "OpenCode Zen", "https://opencode.ai/zen/v1"),
          prov("openrouter", "OpenRouter", "https://openrouter.ai/api/v1", { enabled: false }), prov("anthropic", "Anthropic", "https://api.anthropic.com", { enabled: false })] };
    },
    async set_provider() { return { ok: true }; }, async set_design() { return { ok: true }; },
    _img: { source: "", check: { provider: "", model: "" } },
    async image_settings() {
      const c = this._img.check, p = (await this.providers()).find((x) => x.id === c.provider);
      return { source: this._img.source, sources: [["pexels", "Pexels", 1, 1], ["unsplash", "Unsplash", 1, 0], ["pixabay", "Pixabay", 1, 0], ["flickr", "Flickr", 1, 0], ["openverse", "Openverse", 0, 0], ["commons", "Wikimedia Commons", 0, 0]]
        .map(([id, name, k, h]) => ({ id, name, needs_key: !!k, has_key: !!h, enabled: true })), check: { ...c, provider_name: p ? p.name : "", online: true, auto_model: "" } };
    },
    async set_image_source(id) {
      if (["unsplash", "pixabay", "flickr"].includes(id)) return { ok: false, needs_key: true, error: "This source needs an API key first. Add it in Settings > Design." };
      this._img.source = id; return { ok: true, images: await this.image_settings() };
    },
    async set_image_check(provider, model) { this._img.check = { provider, model }; return { ok: true, images: await this.image_settings() }; },
    async image_models(pid) { return { ...(await this.models_info(pid)), filtered: true }; },
    async test_image_check() { await new Promise((r) => setTimeout(r, 400)); return { ok: true, message: "OK: Burnt orange", images: await this.image_settings() }; },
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
