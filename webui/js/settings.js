/* Settings sheet (Providers, Appearance, General, About) and the Ctrl+K command palette. */
(function () {
  "use strict";
  const $ = (s, el = document) => el.querySelector(s);
  let sheet = null, data = null, tab = "providers";

  /* ── modal plumbing ─────────────────────────────────────────────────── */
  function overlay(cls, html) {
    const o = document.createElement("div");
    o.className = "overlay";
    o.innerHTML = `<div class="${cls} mat-thick" role="dialog" aria-modal="true">${html}</div>`;
    o.addEventListener("mousedown", (e) => { if (e.target === o) close(o); });
    document.body.appendChild(o);
    requestAnimationFrame(() => o.classList.add("open"));
    return o;
  }
  function close(o) { if (!o) return; o.classList.remove("open"); setTimeout(() => o.remove(), 220); if (o === sheet) sheet = null; if (o === pal) pal = null; }
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") { if (pal) close(pal); else if (sheet) close(sheet); } });

  /* ── Settings ───────────────────────────────────────────────────────── */
  const TABS = [["providers", "server", "Providers"], ["engine", "cpu", "Coding Engine"], ["design", "wand-sparkles", "Design"], ["appearance", "palette", "Appearance"], ["permissions", "shield-check", "Permissions"], ["general", "sliders-horizontal", "General"], ["about", "info", "About"]];
  App.openSettings = async function (which) {
    if (which) tab = which;
    data = (await Bridge.call("settings_get")) || { providers: [], presets: [], wallpaper: {}, ui: {} };
    if (sheet) { render(); return; }
    sheet = overlay("sheet", `<nav class="sheet-nav"><div class="t-headline sheet-title">Settings</div>${TABS.map(([id, ic, label]) =>
      `<button class="sheet-tab" data-t="${id}">${UI.icon(ic, "sm")}<span>${label}</span></button>`).join("")}</nav>
      <div class="sheet-body" id="sheetBody"></div>
      <button class="btn icon-btn sheet-close" aria-label="Close">${UI.icon("x", "sm")}</button>`);
    sheet.querySelector(".sheet-close").onclick = () => close(sheet);
    sheet.querySelectorAll(".sheet-tab").forEach((b) => (b.onclick = () => { tab = b.dataset.t; render(); }));
    render();
  };
  function render() {
    sheet.querySelectorAll(".sheet-tab").forEach((b) => b.classList.toggle("sel", b.dataset.t === tab));
    const body = $("#sheetBody");
    ({ providers, engine, design, appearance, permissions, general, about })[tab](body);
  }

  function design(body) {
    const d = data.design || {};
    body.innerHTML = `<h2>Design</h2><p class="text-2 t-callout">Used for Web Design and other visual goals. Both are built in and on by default.</p>
      <div class="group">
        <div class="row-item"><span class="label"><span class="t-body-strong">UI/UX Pro Max</span>
          <span class="sub">Design intelligence: picks a style, colour palette, font pairing and layout pattern for each build from 80 styles, 192 palettes and 74 font pairings, and gives the models its UX rules and anti-patterns.</span>
          <span class="sub">${d.uiux_installed ? UI.esc(d.uiux_version || "Built in") : "Not found in this installation"}</span></span>
          <button class="switch" role="switch" data-k="uiux" aria-label="UI/UX Pro Max" ${d.uiux_installed ? "" : "disabled"}></button></div>
        <div class="row-item"><span class="label"><span class="t-body-strong">React Bits components</span>
          <span class="sub">Animated components the Planner may use in React builds, within your tier's limits.</span></span>
          <button class="switch" role="switch" data-k="reactbits" aria-label="React Bits components"></button></div></div>
      <div class="sheet-label t-callout text-2">Stock photo providers</div>
      <p class="text-2 t-callout">Real photographs for generated sites, fetched by the engine in this order and
        credited in the footer and ATTRIBUTION.md. Openverse and Wikimedia Commons need no key; the others are
        skipped until you save one. Keys are kept in the Windows Credential Manager, never in settings files or
        logs.</p>
      <div class="group">${(d.image_providers || []).map((p) => `<div class="prov-row" data-id="${p.id}">
        <div class="prov-main"><span class="dot ${p.enabled ? "ok" : ""}"></span><span class="label"><span class="t-body-strong">${UI.esc(p.name)}</span>
          <span class="sub">${UI.esc(p.note)}</span></span>
          ${p.needs_key ? `<span class="badge ${p.has_key ? "ok" : ""}">${p.has_key ? "Key saved" : "No key"}</span>`
                        : `<span class="badge ok">No key needed</span>`}
          <button class="switch" role="switch" aria-label="Enable ${UI.esc(p.name)}"></button>${UI.icon("chevron-down", "sm")}</div>
        <div class="prov-edit">
          ${p.needs_key ? `<label class="edit-row"><span class="t-callout text-2">API key</span><input class="field" data-k="key" type="password" autocomplete="off" placeholder="${p.has_key ? "•••••••• saved (type to replace)" : "Paste key"}"></label>` : ""}
          <div class="t-callout text-2">${p.hotlink ? "Hotlinked from the provider, as its terms require" : "Downloaded into images/"}; rate limit ${UI.esc(p.rate)}.</div>
          <div class="tl-actions">${p.needs_key && p.key_url ? `<button class="btn" data-a="getkey">Get a key</button>` : ""}${p.needs_key && p.has_key ? `<button class="btn" data-a="forget">Remove key</button>` : ""}<button class="btn" data-a="test">Test</button>${p.needs_key ? `<button class="btn primary" data-a="save">Save</button>` : ""}</div>
          <div class="t-callout prov-msg"></div></div></div>`).join("")}</div>`;
    ["uiux", "reactbits"].forEach((k) => UI.switch(body.querySelector(`[data-k="${k}"]`), !!d[k + "_on"], async (v) => {
      const r = await Bridge.call("set_design", k, v);
      if (r && r.design) data.design = r.design;
      UI.toast(`${k === "uiux" ? "UI/UX Pro Max" : "React Bits"} ${v ? "on" : "off"} for the next run`);
    }));
    body.querySelectorAll(".prov-row").forEach((row) => {
      const p = (d.image_providers || []).find((x) => x.id === row.dataset.id), msg = row.querySelector(".prov-msg");
      UI.switch(row.querySelector(".switch"), p.enabled, async (v) => {
        const r = await Bridge.call("set_image_provider", p.id, v);
        if (r && r.design) data.design = r.design;
        p.enabled = v;
        row.querySelector(".dot").className = "dot " + (v ? "ok" : "");
      });
      row.querySelector(".prov-main").addEventListener("click", (e) => { if (!e.target.closest(".switch")) row.classList.toggle("open"); });
      row.querySelectorAll("[data-a]").forEach((b) => (b.onclick = async () => {
        if (b.dataset.a === "getkey") { Bridge.call("open_image_key_page", p.id); return; }
        msg.className = "t-callout prov-msg text-2"; msg.textContent = "…";
        if (b.dataset.a === "save") {
          const keyEl = row.querySelector('[data-k="key"]');
          if (!keyEl || !keyEl.value) { msg.textContent = "Paste a key first"; return; }
          const r = await Bridge.call("set_image_key", p.id, keyEl.value);
          keyEl.value = "";
          if (!r || !r.ok) { msg.className = "t-callout prov-msg err-text"; msg.textContent = (r && r.error) || "Could not save the key"; return; }
          App.openSettings();
        } else if (b.dataset.a === "forget") {
          await Bridge.call("set_image_key", p.id, ""); App.openSettings();
        } else {
          const r = await Bridge.call("test_image_provider", p.id);
          msg.className = "t-callout prov-msg " + (r && r.ok ? "add" : "err-text");
          msg.textContent = r ? r.message : "Test failed";
        }
      }));
    });
  }

  function providers(body) {
    body.innerHTML = `<h2>Providers</h2><p class="text-2 t-callout">API keys are kept in the Windows Credential Manager, never in settings files or logs. Once saved a key is never shown again.</p>
      <div class="group">${data.providers.map((p) => `<div class="prov-row" data-id="${p.id}">
        <div class="prov-main"><span class="dot ${p.enabled ? "ok" : ""}"></span><span class="label"><span class="t-body-strong">${UI.esc(p.name)}</span>
          <span class="sub">${UI.esc(p.base_url)}</span></span>
          ${p.needs_key ? `<span class="badge ${p.has_key ? "ok" : ""}">${p.has_key ? "Key saved" : "No key"}</span>` : `<span class="badge">Local</span>`}
          <button class="switch" role="switch" aria-label="Enable ${UI.esc(p.name)}"></button>${UI.icon("chevron-down", "sm")}</div>
        <div class="prov-edit">
          ${p.note ? `<div class="t-callout text-2">${UI.esc(p.note)}</div>` : ""}
          <label class="edit-row"><span class="t-callout text-2">Base URL</span><input class="field" data-k="url" value="${UI.esc(p.base_url)}"></label>
          ${p.needs_key ? `<label class="edit-row"><span class="t-callout text-2">API key</span><input class="field" data-k="key" type="password" autocomplete="off" placeholder="${p.has_key ? "•••••••• saved (type to replace)" : "Paste key"}"></label>` : ""}
          <div class="tl-actions">${p.needs_key && p.has_key ? `<button class="btn" data-a="forget">Remove key</button>` : ""}<button class="btn" data-a="test">Test</button><button class="btn primary" data-a="save">Save</button></div>
          <div class="t-callout prov-msg"></div></div></div>`).join("")}</div>`;
    body.querySelectorAll(".prov-row").forEach((row) => {
      const p = data.providers.find((x) => x.id === row.dataset.id), msg = row.querySelector(".prov-msg");
      UI.switch(row.querySelector(".switch"), p.enabled, async (v) => { await Bridge.call("set_provider", p.id, v, null); p.enabled = v; row.querySelector(".dot").className = "dot " + (v ? "ok" : ""); });
      row.querySelector(".prov-main").addEventListener("click", (e) => { if (!e.target.closest(".switch")) row.classList.toggle("open"); });
      row.querySelectorAll("[data-a]").forEach((b) => (b.onclick = async () => {
        msg.className = "t-callout prov-msg text-2"; msg.textContent = "…";
        if (b.dataset.a === "save") {
          const url = row.querySelector('[data-k="url"]').value, keyEl = row.querySelector('[data-k="key"]');
          await Bridge.call("set_provider", p.id, null, url);
          if (keyEl && keyEl.value) { const r = await Bridge.call("set_key", p.id, keyEl.value); keyEl.value = ""; if (!r || !r.ok) { msg.textContent = (r && r.error) || "Could not save the key"; return; } }
          msg.textContent = "Saved"; App.openSettings();
        } else if (b.dataset.a === "forget") {
          await Bridge.call("set_key", p.id, ""); App.openSettings();
        } else {
          const r = await Bridge.call("test_provider", p.id);
          msg.className = "t-callout prov-msg " + (r && r.ok ? "add" : "err-text");
          msg.textContent = r ? (r.ok ? "Connected" : `Failed${r.status ? " (" + r.status + ")" : ""}: ${r.message}`) : "Test failed";
        }
      }));
    });
  }

  /* ── Local Coding Engine: which backend runs coding tasks; Tandem's fixed proxy; the upstream it forwards to ── */
  const CRED = { saved: ["ok", "Key saved"], missing: ["err", "Key missing"], "not needed": ["", "No key needed"] };
  async function engine(body) {
    const e = await Bridge.call("engine_get");
    if (!e) { body.innerHTML = `<h2>Local Coding Engine</h2><p class="err-text">Could not read the engine settings.</p>`; return; }
    const px = e.proxy || {}, up = e.upstream || {}, cli = e.cli || {}, cr = CRED[e.credential] || CRED["not needed"];
    const pxState = { running: ["ok", "Running"], stopped: ["", "Stopped"], conflict: ["err", "Port in use"], token_mismatch: ["warn", "Needs restart"] }[px.state] || ["", px.state || "?"];
    const pxSub = px.message || (px.state === "running"
      ? `PID ${px.pid}${px.managed ? " · started by this Tandem" : " · reused"}${px.totals ? ` · ${px.totals.requests} requests, ${px.totals.errors} errors` : ""}`
      : "Starts automatically when a Claude Code task runs");
    const task = e.task;
    body.innerHTML = `<h2>Local Coding Engine</h2>
      <p class="text-2 t-callout">Which engine runs a coding task. The built-in agent uses Tandem's own planner, coder and read/write tools.
        Claude Code CLI runs headless in the workspace and talks to your model through Tandem's local proxy; its activity streams into the Model Monitor.</p>
      <div class="sheet-label t-callout text-2">Execution backend</div>
      <div class="group">
        <div class="row-item"><span class="label">Engine<span class="sub">Applies to the next run. A running task is never moved to another engine.</span></span>
          <nav class="segmented sm" id="ceBackend">${Object.entries(e.backends).map(([v, l]) => `<button data-value="${v}" aria-selected="${v === e.backend}">${UI.esc(l)}</button>`).join("")}</nav></div>
        <div class="row-item"><span class="label">Claude Code CLI<span class="sub">${UI.esc(cli.ok ? cli.path : (cli.message || "not found"))}</span></span>
          <span class="badge ${cli.ok ? "ok" : "err"}">${cli.ok ? "v" + UI.esc(cli.version) : "Unavailable"}</span></div>
      </div>
      <div class="sheet-label t-callout text-2">Proxy</div>
      <div class="group">
        <div class="row-item"><span class="label">Endpoint<span class="sub">Fixed for Tandem: localhost only, never another port</span></span>
          <input class="field mono" id="ceEndpoint" value="${UI.esc(e.endpoint)}" readonly aria-readonly="true" aria-label="Proxy endpoint (read-only)"></div>
        <div class="row-item"><span class="label">Status<span class="sub">${UI.esc(pxSub)}</span></span>
          <span class="badge ${pxState[0]}" id="cePxState">${pxState[1]}</span></div>
        <div class="row-item"><span class="label"></span><span class="tl-actions">
          <button class="btn" data-px="start">Start</button><button class="btn" data-px="stop">Stop</button>
          <button class="btn" data-px="restart">Restart</button><button class="btn" data-px="test">Test proxy</button></span></div>
        <div class="t-callout prov-msg pad" id="cePxMsg"></div>
      </div>
      <div class="sheet-label t-callout text-2">Upstream</div>
      <div class="group prov-edit ce-up" style="display:block">
        <label class="edit-row"><span class="t-callout text-2">Provider</span><button class="select" id="ceProv"></button></label>
        <label class="edit-row"><span class="t-callout text-2">Host / IP</span><input class="field mono" id="ceHost" value="${UI.esc(up.host)}" autocomplete="off" spellcheck="false"></label>
        <label class="edit-row"><span class="t-callout text-2">Port</span><input class="field mono" id="cePort" type="number" min="1" max="65535" value="${UI.esc(up.port)}"></label>
        <label class="edit-row"><span class="t-callout text-2">Model</span><input class="field mono" id="ceModel" value="${UI.esc(up.model)}" list="ceModels" placeholder="the model id the server serves" autocomplete="off" spellcheck="false"><datalist id="ceModels"></datalist></label>
        <div class="row-item"><span class="label">Credential<span class="sub">Keys are managed in Settings › Providers (Windows Credential Manager)</span></span><span class="badge ${cr[0]}" id="ceCred">${cr[1]}</span></div>
        <div class="row-item"><span class="label">Forwards to<span class="sub mono" id="ceUrl">${UI.esc(e.upstream_url || e.upstream_error || "")}</span></span></div>
        <div class="tl-actions"><button class="btn" id="ceTest">Test connection</button><button class="btn primary" id="ceSave">Save</button></div>
        <div class="t-callout prov-msg" id="ceMsg"></div>
      </div>
      <div class="sheet-label t-callout text-2">Claude Code task limits</div>
      <div class="group">
        <div class="row-item"><span class="label">Time limit<span class="sub">Minutes for one task</span></span><input class="field mono ce-num" data-c="timeout_min" type="number" min="1" value="${e.claude.timeout_min}" aria-label="Time limit in minutes"></div>
        <div class="row-item"><span class="label">Idle limit<span class="sub">Minutes without any output (waiting for your approval does not count)</span></span><input class="field mono ce-num" data-c="idle_timeout_min" type="number" min="1" value="${e.claude.idle_timeout_min}" aria-label="Idle limit in minutes"></div>
        <div class="row-item"><span class="label">Planner writes the build spec first<span class="sub">The Planner model analyses the goal and gives Claude Code the wireframe, files, fonts, colours, images and copy to use</span></span><button class="switch" role="switch" data-c="planner_spec" aria-label="Planner writes the build spec"></button></div>
        <div class="row-item"><span class="label">Fix rounds<span class="sub">How often Tandem sends what its checks found (lint, failing tests) back to Claude Code to fix. 0 = report only</span></span><input class="field mono ce-num" data-c="fix_rounds" type="number" min="0" max="5" value="${e.claude.fix_rounds ?? 2}" aria-label="Fix rounds"></div>
        <div class="row-item"><span class="label">Reviewer reads finished full-stack apps<span class="sub">Sends the project's code (never .env) to the Reviewer model once; Claude Code fixes what is really wrong</span></span><button class="switch" role="switch" data-c="code_review" aria-label="Reviewer reads finished full-stack apps"></button></div>
        <div class="row-item"><span class="label">Subagents for full-stack apps<span class="sub">Cloud coders may build the server and the pages at the same time. Uses more requests</span></span><button class="switch" role="switch" data-c="subagents" aria-label="Subagents for full-stack apps"></button></div>
        <div class="row-item"><span class="label">Run the project's tests<span class="sub">Tandem runs them itself after the CLI finishes</span></span><button class="switch" role="switch" data-c="run_tests" aria-label="Run tests"></button></div>
        <div class="row-item"><span class="label">Stop the proxy on exit<span class="sub">Only if this Tandem started it</span></span><button class="switch" role="switch" data-c="stop_proxy_on_exit" aria-label="Stop proxy on exit"></button></div>
      </div>
      ${task ? `<div class="sheet-label t-callout text-2">Last task</div><div class="group">
        <div class="row-item"><span class="label">${UI.esc(task.backend === "claude_code" ? "Claude Code" : "Built-in Agent")} · ${UI.esc(String(task.state).replace(/_/g, " "))}
          <span class="sub">${UI.esc(task.detail || "")}</span>${task.session_id ? `<span class="sub mono">session ${UI.esc(task.session_id)}</span>` : ""}</span></div>
        ${task.backend === "claude_code" && task.session_id && !task.running ? `<div class="row-item"><input class="field" id="ceResumeText" placeholder="Continue this session: what should Claude Code do next?" aria-label="Resume prompt"><button class="btn" id="ceResume">Resume</button></div>` : ""}
      </div>` : ""}`;
    const msg = (el, ok, text) => { el.className = "t-callout prov-msg " + (ok ? "add" : "err-text"); el.textContent = text; };
    UI.segmented($("#ceBackend"), async (v) => {
      const r = await Bridge.call("engine_set", { backend: v });
      if (!r || !r.ok) { UI.toast((r && r.error) || "Could not switch the engine", "err"); engine(body); return; }
      UI.toast(`Coding engine: ${e.backends[v]}`, "ok");
      if (window.App && App.state) App.state.coding_backend = v;
    });
    let prov = up.provider;
    UI.select($("#ceProv"), e.providers.map((p) => ({ value: p.id, label: p.name })), prov, async (v) => {
      prov = v;
      const d = await Bridge.call("engine_provider_defaults", v);
      if (d && d.host) { $("#ceHost").value = d.host; $("#cePort").value = d.port; }
    });
    const fields = () => ({ provider: prov, host: $("#ceHost").value.trim(), port: +$("#cePort").value, model: $("#ceModel").value.trim() });
    const save = async () => {
      const r = await Bridge.call("engine_set", { upstream: fields() });
      if (!r || !r.ok) { msg($("#ceMsg"), false, (r && r.error) || "Could not save"); return false; }
      $("#ceUrl").textContent = r.engine.upstream_url;
      const c = CRED[r.engine.credential] || CRED["not needed"]; $("#ceCred").className = "badge " + c[0]; $("#ceCred").textContent = c[1];
      msg($("#ceMsg"), true, "Saved"); return true;
    };
    $("#ceSave").onclick = save;
    $("#ceTest").onclick = async () => {
      if (!(await save())) return;
      const m = $("#ceMsg"); m.className = "t-callout prov-msg text-2"; m.textContent = "Testing through the proxy…";
      const r = await Bridge.call("upstream_test", true);
      if (r && r.models && r.models.length) $("#ceModels").innerHTML = r.models.map((x) => `<option value="${UI.esc(x)}">`).join("");
      msg(m, r && r.ok, r ? (r.ok ? `Connected to ${r.provider} (${r.latency_ms} ms)${r.model_found ? ", model found" : r.model_found === false ? ", the model is not on the provider's list but it answered" : ""}${r.tools_accepted ? ", tool calls accepted" : ""}` : r.message) : "Test failed");
    };
    body.querySelectorAll("[data-px]").forEach((b) => (b.onclick = async () => {
      const m = $("#cePxMsg"); m.className = "t-callout prov-msg pad text-2"; m.textContent = "…";
      const r = await Bridge.call("proxy_action", b.dataset.px);
      if (b.dataset.px === "test") { msg(m, r && r.ok, r ? r.message : "No answer"); return; }
      if (!r || !r.ok) { msg(m, false, (r && r.error) || "Failed"); return; }
      engine(body);
    }));
    body.querySelectorAll(".ce-num").forEach((inp) => (inp.onchange = async () => {
      const r = await Bridge.call("engine_set", { claude: { [inp.dataset.c]: +inp.value } });
      if (!r || !r.ok) UI.toast((r && r.error) || "Invalid value", "err");
    }));
    ["run_tests", "stop_proxy_on_exit", "planner_spec", "code_review", "subagents"].forEach((k) => UI.switch(body.querySelector(`[data-c="${k}"]`), e.claude[k] !== false, async (v) => {
      await Bridge.call("engine_set", { claude: { [k]: v } });
    }));
    const rb = $("#ceResume");
    if (rb) rb.onclick = async () => {
      const r = await Bridge.call("engine_resume", $("#ceResumeText").value);
      if (!r || !r.ok) { UI.toast((r && r.error) || "Could not resume", "err"); return; }
      close(sheet); if (App.showView) App.showView("monitor");
    };
  }

  function appearance(body) {
    const w = data.wallpaper;
    body.innerHTML = `<h2>Appearance</h2>
      <div class="sheet-label t-callout text-2">Wallpaper</div>
      <div class="walls">${data.presets.map((p) => `<button class="wall ${w.preset === p.name && !w.path ? "sel" : ""}" data-p="${p.name}" style="background-image:url('${p.thumb}')"><span>${p.name}</span></button>`).join("")}
        <button class="wall add ${w.path ? "sel" : ""}" data-p="">${UI.icon("image-plus")}<span>${w.path ? "Your image" : "Choose image…"}</span></button></div>
      <div class="group">
        <div class="row-item"><span class="label">Blur</span><input type="range" min="0" max="40" value="${w.blur}" data-k="blur"><span class="t-callout text-2 val">${w.blur}</span></div>
        <div class="row-item"><span class="label">Dim</span><input type="range" min="0" max="90" value="${Math.round(w.dim * 100)}" data-k="dim"><span class="t-callout text-2 val">${Math.round(w.dim * 100)}%</span></div>
        <div class="row-item"><span class="label">Reduce transparency<span class="sub">Solid panels instead of glass (faster on older GPUs)</span></span><button class="switch" role="switch" data-k="reduce"></button></div>
        <div class="row-item"><span class="label">Reduce motion</span><button class="switch" role="switch" data-k="motion"></button></div></div>`;
    body.querySelectorAll(".wall").forEach((b) => (b.onclick = async () => {
      if (b.dataset.p) await Bridge.call("set_wallpaper", { preset: b.dataset.p });
      else { const r = await Bridge.call("pick_wallpaper"); if (!r || !r.ok) { if (r && r.error) UI.toast(r.error, "err"); return; } }
      await App.applyBackdrop(); App.openSettings();
    }));
    let t = 0;
    body.querySelectorAll('input[type="range"]').forEach((r) => (r.oninput = () => {
      const k = r.dataset.k, v = k === "dim" ? r.value / 100 : +r.value;
      r.nextElementSibling.textContent = k === "dim" ? r.value + "%" : r.value;
      clearTimeout(t); t = setTimeout(async () => { await Bridge.call("set_wallpaper", { [k]: v }); App.applyBackdrop(); }, 250);
    }));
    UI.switch(body.querySelector('[data-k="reduce"]'), w.reduce_effects, async (v) => { await Bridge.call("set_wallpaper", { reduce_effects: v }); App.applyEffects({ reduce_effects: v }); });
    UI.switch(body.querySelector('[data-k="motion"]'), !!data.ui.reduce_motion, async (v) => { await Bridge.call("set_ui", "reduce_motion", v); App.applyEffects({ reduce_motion: v }); });
  }

  function general(body) {
    body.innerHTML = `<h2>General</h2><div class="group">
      <div class="row-item"><span class="label">Workspace<span class="sub">${UI.esc(data.workspace)}</span></span><button class="btn" data-a="open">Open</button></div>
      <div class="row-item"><span class="label">Change folder<span class="sub">Work on an existing project</span></span><button class="btn" data-a="choose">Choose…</button></div>
      <div class="row-item"><span class="label">New build folder<span class="sub">Start fresh in a new dated folder</span></span><button class="btn" data-a="new">New</button></div>
      <div class="row-item"><span class="label">Ollama keep-alive</span><span class="t-callout text-2">${UI.esc(data.keep_alive)}</span></div></div>
      <div class="sheet-label t-callout text-2">Agent</div><div class="group">
      <div class="row-item"><span class="label">Permissions<span class="sub">What the agent may run, read and edit without asking</span></span>
        <button class="btn" data-a="permissions">Open</button></div>
      <div class="row-item"><span class="label">Project instructions<span class="sub">${(data.agent && data.agent.instructions.length)
        ? UI.esc(data.agent.instructions.join(" + ")) + " is read by every agent" : "TANDEM.md: standing rules every agent reads before it plans, codes or reviews"}</span></span>
        <button class="btn" data-a="instructions">${data.agent && data.agent.instructions.includes("TANDEM.md") ? "Edit" : "Create"}</button></div>
      </div>
      <div class="sheet-label t-callout text-2">Keyboard</div><div class="group kbd-list">
      ${[["Ctrl K", "Command palette"], ["Ctrl B", "Toggle sidebar"], ["Ctrl 1–5", "Switch view"], ["Ctrl ,", "Settings"], ["Ctrl S", "Save file (Editor)"], ["Return", "Run goal"], ["Esc", "Close"]]
        .map(([k, d]) => `<div class="row-item"><span class="label">${d}</span><span>${k.split(" ").map((x) => `<kbd class="kbd">${x}</kbd>`).join(" ")}</span></div>`).join("")}</div>`;
    body.querySelectorAll("[data-a]").forEach((b) => (b.onclick = () => b.dataset.a === "permissions"
      ? (tab = "permissions", render()) : workspaceAction(b.dataset.a)));
  }

  /* ── Permissions: one rule list across user / project / local scopes ─────────────────────────────────────── */
  const SCOPE_LABEL = { user: "You, every project", project: "This project (shared)", local: "This project (you only)" };
  const KIND_LABEL = { allow: "Allow", ask: "Ask", deny: "Deny" };
  async function permissions(body) {
    const p = (await Bridge.call("permissions_get")) || { mode: "ask", rules: [], safe: [], deny: [] };
    const modes = [{ value: "ask", label: "Ask me" }, { value: "allow_all", label: "Run without asking" },
                   { value: "deny_unlisted", label: "Only allowed commands" }];
    const row = (r) => `<div class="row-item perm-row"><span class="badge ${r.kind === "deny" ? "err" : r.kind === "allow" ? "ok" : "warn"}">${KIND_LABEL[r.kind]}</span>
        <span class="label mono">${UI.esc(r.rule)}<span class="sub">${SCOPE_LABEL[r.scope]}</span></span>
        <button class="btn icon-btn" data-rm="${UI.esc(JSON.stringify(r))}" aria-label="Remove rule">${UI.icon("x", "sm")}</button></div>`;
    body.innerHTML = `<h2>Permissions</h2>
      <p class="text-2 t-callout">Deny beats Ask beats Allow, across every scope. Rules: <span class="mono">Bash(npm run test *)</span>,
        <span class="mono">Edit(src/**)</span>, <span class="mono">Read(./.env)</span>, <span class="mono">Browser(*)</span>. Files and the browser are allowed unless a rule says otherwise.</p>
      <div class="group"><div class="row-item"><span class="label">Other commands<span class="sub">Commands not covered by any rule</span></span>
        <button class="select" id="cmdMode"></button></div></div>
      <div class="sheet-label t-callout text-2">Your rules</div>
      <div class="group">${p.rules.length ? p.rules.map(row).join("") : `<div class="row-item t-callout text-3">No rules yet. "Always allow" on an approval adds one here.</div>`}</div>
      <div class="group perm-add"><div class="row-item">
        <button class="select" id="pKind"></button><button class="select" id="pScope"></button>
        <input class="field mono" id="pRule" placeholder="Bash(npm run test *)" aria-label="Rule">
        <button class="btn primary" id="pAdd">Add</button></div>
        <div class="t-callout err-text pad" id="pErr" hidden></div></div>
      <details class="perm-builtin"><summary class="t-callout text-2">Built-in rules (${p.safe.length} always allowed, ${p.deny.length} always denied)</summary>
        <p class="t-caption text-3 mono">${p.safe.map(UI.esc).join(" · ")}</p><p class="t-caption err-text mono">${p.deny.map(UI.esc).join(" · ")}</p></details>
      <div class="sheet-label t-callout text-2">Hooks</div><div id="hooksBox"></div>`;
    renderHooks($("#hooksBox"));
    UI.select($("#cmdMode"), modes, p.mode, async (v) => {
      await Bridge.call("set_command_mode", v);
      UI.toast("Other commands: " + modes.find((m) => m.value === v).label);
    });
    let kind = "allow", scope = "local";
    UI.select($("#pKind"), ["allow", "ask", "deny"].map((k) => ({ value: k, label: KIND_LABEL[k] })), kind, (v) => (kind = v));
    UI.select($("#pScope"), ["local", "project", "user"].map((s) => ({ value: s, label: SCOPE_LABEL[s] })), scope, (v) => (scope = v));
    const add = async () => {
      const rule = $("#pRule").value.trim();
      const r = await Bridge.call("permission_add", scope, kind, rule);
      if (r && r.ok) { UI.toast(`${KIND_LABEL[kind]}: ${rule}`, "ok"); permissions(body); }
      else { const e = $("#pErr"); e.hidden = false; e.textContent = (r && r.error) || "Could not add the rule"; }
    };
    $("#pAdd").onclick = add;
    $("#pRule").onkeydown = (e) => { if (e.key === "Enter") add(); };
    body.querySelectorAll("[data-rm]").forEach((b) => (b.onclick = async () => {
      const r = JSON.parse(b.dataset.rm);
      await Bridge.call("permission_remove", r.scope, r.kind, r.rule);
      permissions(body);
    }));
  }

  /* hooks: your own scripts at points in a run (exit 2 blocks); project hooks need this folder to be trusted */
  async function renderHooks(box) {
    const h = (await Bridge.call("hooks_get")) || { hooks: [], trusted: false, project_hooks: false };
    const row = (x) => `<div class="row-item perm-row"><span class="badge">${UI.esc(x.event)}</span>
        <span class="label mono">${UI.esc(x.command)}<span class="sub">${UI.esc(SCOPE_LABEL[x.scope])}${x.matcher && x.matcher !== "*" ? " · on " + UI.esc(x.matcher) : ""}${x.if ? " · if " + UI.esc(x.if) : ""} · ${x.timeout}s${x.onFailure === "block" ? " · blocks on failure" : ""}</span></span></div>`;
    box.innerHTML = `<p class="text-2 t-callout">Your own scripts run at SessionStart, UserPromptSubmit, PreToolUse, PostToolUse, StepDone and Stop.
        They get the details as JSON on stdin. Exit 2 blocks the action, with stderr as the reason. Any other failure only warns, and a timeout never hangs a run.</p>
      <div class="group">${h.hooks.length ? h.hooks.map(row).join("") : `<div class="row-item t-callout text-3">No hooks configured.</div>`}
        ${h.project_hooks ? `<div class="row-item"><span class="label">This folder's own hooks<span class="sub">${h.trusted
          ? "Trusted: they run during agent runs" : "Not trusted: they do not run (you are asked on the next run)"}</span></span>
          <button class="btn" id="hTrust">${h.trusted ? "Revoke" : "Trust"}</button></div>` : ""}</div>
      <div class="tl-actions"><button class="btn" id="hFile">Open this project's hooks file</button></div>`;
    $("#hFile").onclick = async () => {
      const r = await Bridge.call("hooks_file");
      if (r && r.ok) { if (sheet) close(sheet); App.openFile(r.path); }
    };
    const t = $("#hTrust");
    if (t) t.onclick = async () => { await Bridge.call("set_trust", !h.trusted); renderHooks(box); };
  }
  App.openInstructions = async function () {
    const r = await Bridge.call("instructions_file");
    if (r && r.ok) { if (sheet) close(sheet); App.openFile(r.path); }
  };
  async function workspaceAction(a) {
    if (a === "instructions") { App.openInstructions(); return; }
    const r = await Bridge.call({ open: "open_folder", choose: "choose_workspace", new: "new_workspace" }[a]);
    if (r && r.error) UI.toast(r.error, "err");
    if (sheet && tab === "general") App.openSettings();
  }

  function about(body) {
    body.innerHTML = `<div class="about"><img src="assets/logo.png" width="64" height="64" alt="">
      <div class="t-title" style="font:var(--t-title)">Tandem AI</div>
      <div class="t-callout text-2">Local + cloud multi-model coding agent.</div>
      <div class="group about-credits">
        <div class="row-item"><span class="label">Typeface</span><span class="t-callout text-2">Inter · SIL Open Font License</span></div>
        <div class="row-item"><span class="label">Design intelligence</span><span class="t-callout text-2">UI/UX Pro Max · MIT License</span></div>
        <div class="row-item"><span class="label">Icons</span><span class="t-callout text-2">Lucide · ISC License</span></div>
        <div class="row-item"><span class="label">Rendering</span><span class="t-callout text-2">pywebview · Microsoft Edge WebView2</span></div></div></div>`;
  }

  /* ── command palette ───────────────────────────────────────────────── */
  let pal = null;
  function commands() {
    const v = (name, label, icon, n) => ({ label: `Go to ${label}`, icon, hint: `Ctrl ${n}`, run: () => App.showView(name) });
    return [
      { label: "New goal", icon: "sparkles", run: () => { App.showView("agent"); setTimeout(() => $("#goal") && $("#goal").focus(), 50); } },
      { label: App.state.running ? "Stop the run" : "Stop the run (not running)", icon: "square", run: () => Bridge.call("stop") },
      v("agent", "Agent", "sparkles", 1), v("diff", "Diff", "git-compare", 2), v("visual", "Visual QA", "scan-eye", 3), v("monitor", "Monitor", "activity", 4), v("editor", "Editor", "code-xml", 5), v("terminal", "Terminal", "square-terminal", 6),
      { label: "Accept all changes", icon: "check-check", run: () => Bridge.call("decide_change", "*", true).then(() => { UI.toast("Kept all changes", "ok"); App.emit({ type: "files_changed" }); }) },
      { label: "Toggle sidebar", icon: "panel-left", hint: "Ctrl B", run: () => $(".app").classList.toggle("sidebar-collapsed") },
      { label: "Toggle plan and files", icon: "panel-right", hint: "Ctrl J", run: () => App.toggleInspector() },
      { label: "Settings", icon: "settings", hint: "Ctrl ,", run: () => App.openSettings("providers") },
      { label: "Change wallpaper", icon: "image", run: () => App.openSettings("appearance") },
      { label: "Open workspace folder", icon: "folder-open", run: () => workspaceAction("open") },
      { label: "Choose workspace folder…", icon: "folder-search", run: () => workspaceAction("choose") },
      { label: "New build folder", icon: "folder-plus", run: () => workspaceAction("new") },
      { label: "Test agent connections", icon: "plug-zap", run: () => { Bridge.call("probe_agents"); UI.toast("Testing connections…"); } },
      { label: "Edit project instructions (TANDEM.md)", icon: "file-text", run: () => App.openInstructions() },
      { label: "About Tandem AI", icon: "info", run: () => App.openSettings("about") },
    ];
  }
  App.openPalette = function () {
    if (pal) { close(pal); return; }
    const all = commands();
    let sel = 0, list = all;
    pal = overlay("palette", `<div class="pal-in">${UI.icon("search", "sm")}<input id="palQ" placeholder="Type a command…" aria-label="Command" autocomplete="off"></div><div class="pal-list" id="palList" role="listbox"></div>`);
    const q = $("#palQ"), box = $("#palList");
    const draw = () => {
      box.innerHTML = list.length ? list.map((c, i) => `<button class="pal-item ${i === sel ? "sel" : ""}" data-i="${i}" role="option">${UI.icon(c.icon, "sm")}<span class="label">${UI.esc(c.label)}</span>${c.hint ? `<span class="t-caption text-3">${c.hint}</span>` : ""}</button>`).join("")
        : `<div class="t-callout text-3 pad">No matching command</div>`;
      box.querySelectorAll(".pal-item").forEach((b) => { b.onclick = () => go(+b.dataset.i); b.onmousemove = () => { if (sel !== +b.dataset.i) { sel = +b.dataset.i; draw(); } }; });
      const s = box.querySelector(".sel"); if (s) s.scrollIntoView({ block: "nearest" });
    };
    const go = (i) => { const c = list[i]; close(pal); if (c) c.run(); };
    q.oninput = () => {
      const t = q.value.toLowerCase().trim();
      list = !t ? all : all.map((c) => { const l = c.label.toLowerCase(); let j = 0, score = l.includes(t) ? 100 - l.indexOf(t) : 0;
        if (!score) { for (const ch of l) if (ch === t[j]) j++; score = j === t.length ? 10 : 0; } return [score, c]; })
        .filter(([s]) => s).sort((a, b) => b[0] - a[0]).map(([, c]) => c);
      sel = 0; draw();
    };
    q.onkeydown = (e) => {
      if (e.key === "ArrowDown") { sel = Math.min(list.length - 1, sel + 1); draw(); e.preventDefault(); }
      if (e.key === "ArrowUp") { sel = Math.max(0, sel - 1); draw(); e.preventDefault(); }
      if (e.key === "Enter") { go(sel); e.preventDefault(); }
    };
    draw(); setTimeout(() => q.focus(), 30);
  };

  /* ── wiring ────────────────────────────────────────────────────────── */
  App.on("init", (e) => {
    $("#settingsBtn").onclick = () => App.openSettings();
    $("#paletteBtn").onclick = App.openPalette;
    App.applyEffects({ reduce_effects: e.state.wallpaper && e.state.wallpaper.reduce_effects, reduce_motion: e.state.reduce_motion });
  });
  document.addEventListener("keydown", (e) => {
    if (e.ctrlKey && e.key.toLowerCase() === "k") { e.preventDefault(); App.openPalette(); }
    if (e.ctrlKey && e.key === ",") { e.preventDefault(); App.openSettings(); }
  });
  App.applyEffects = function (o) {
    const r = document.documentElement.classList;
    if ("reduce_effects" in o) r.toggle("reduce-effects", !!o.reduce_effects);
    if ("reduce_motion" in o) r.toggle("reduce-motion", !!o.reduce_motion || matchMedia("(prefers-reduced-motion: reduce)").matches);
  };
})();
