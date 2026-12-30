/* Agents panel (sidebar): PresetSwitcher, AgentRow (accordion), AgentEditor, FitWarning. The model picker is
   ModelCombobox (model-combobox.js); pure helpers are in model-utils.js; presets in agent-presets.js.
   Backend calls (unchanged unless noted): providers, set_role, use_recommended_coder, models_info (new, additive),
   pick_gguf (new), pref_get / pref_set (new). */
(function () {
  "use strict";
  const MU = window.ModelUtils, Cfg = window.AgentConfig;
  const NAMES = { planner: "Planner", coder: "Coder", reviewer: "Reviewer" };
  const esc = (s) => UI.esc(s);
  const S = { agents: [], open: null, providers: null, hwVram: null, host: null, applying: false, cache: new Map() };

  /* ── state helpers ─────────────────────────────────────────────────────────────────────────────────────── */
  function setAgents(list) { S.agents = list; S.host.onAgents(list); render(); }
  function applyResult(r) {
    if (r && r.agents) setAgents(r.agents);
    if (r && r.ok === false && r.error) UI.toast(r.error, "err", 6000);
    return r;
  }
  async function providers() {
    if (!S.providers) S.providers = (await Bridge.call("providers")) || [];
    return S.providers;
  }
  /* model lists per provider: local servers are asked live (cached 15 s), cloud lists once per session */
  function modelsFor(pid, local, force) {
    const hit = S.cache.get(pid);
    if (hit && !force && (!local || Date.now() - hit.t < 15000)) return hit.p;
    const p = Bridge.call("models_info", pid, !!force).then((r) => ({ ok: !r || r.ok !== false, error: (r && r.error) || "", models: ((r && r.models) || []).map((m) => (typeof m === "string" ? { id: m } : m)) }))
      .catch((e) => ({ ok: false, error: String(e), models: [] }));
    S.cache.set(pid, { t: Date.now(), p });
    return p;
  }
  function sizeOf(a) {                                       // file size the server reported, when the list is loaded
    const hit = S.cache.get(a.provider);
    const m = hit && hit.res && hit.res.models.find((x) => x.id === a.model);
    return m ? m.size_gb : undefined;
  }
  function fitOf(a) {
    if (!a.local || !a.model) return { level: "unknown" };
    return MU.estimateFit(a.model, { vramGb: a.vram_gb || S.hwVram, numCtx: a.num_ctx || 16384, sizeGb: sizeOf(a) });
  }
  function statusOf(a) {
    if (!a.online) return { cls: "err", icon: "server-off", text: "Server offline" };
    if (fitOf(a).level === "too_large") return { cls: "warn", icon: "ban", text: "Too large" };
    if (a.local && a.loaded === false) return { cls: "warn", icon: "circle-dashed", text: "Not loaded" };
    return { cls: "ok", icon: "circle-check", text: "Connected" };
  }

  /* ── PresetSwitcher ────────────────────────────────────────────────────────────────────────────────────── */
  function detectPreset(agents) {
    const [pl, co, rv] = ["planner", "coder", "reviewer"].map((r) => agents.find((a) => a.role === r));
    if (!pl || !co || !rv) return "";
    const kind = (a) => (a.local ? "local" : "cloud");
    const exact = Cfg.presets.find((p) => [pl, co, rv].every((a) => { const r = p.roles[a.role];
      return r.model && !a.same_as_planner && a.provider === r.provider && a.model === r.model; }));
    if (exact) return exact.id;
    const hit = Cfg.presets.find((p) => !p.roles.coder.model && kind(pl) === p.roles.planner.kind && kind(co) === p.roles.coder.kind &&
      (p.roles.reviewer === "same" ? rv.same_as_planner : kind(rv) === p.roles.reviewer.kind));
    return hit ? hit.id : "";
  }
  function PresetSwitcher() {
    const el = document.createElement("div");
    el.className = "preset-switch";
    const cur = detectPreset(S.agents);
    el.innerHTML = `<div class="t-caption text-3 preset-label" id="presetLbl">Preset${cur ? "" : `<span class="preset-custom" data-tip="Your own mix of models. Pick a preset to replace it">Custom</span>`}</div>
      <div class="segmented sm preset-seg" role="tablist" aria-labelledby="presetLbl" ${cur ? "" : "data-custom"}>
        ${Cfg.presets.map((p) => `<button data-value="${p.id}" aria-selected="${p.id === cur}">${UI.icon(p.icon, "sm")}${esc(p.label)}</button>`).join("")}</div>`;
    const seg = el.querySelector(".segmented");
    requestAnimationFrame(() => UI.segmented(seg, (id) => applyPreset(id)));
    if (S.applying) seg.setAttribute("aria-busy", "true");
    return el;
  }
  /* one click configures all three agents from the config object */
  async function applyPreset(id) {
    const preset = Cfg.presets.find((p) => p.id === id);
    if (!preset || S.applying) return;
    S.applying = true; render();
    try {
      const provs = await providers();
      const pick = (kind) => (Cfg.providerOrder[kind] || []).map((pid) => provs.find((p) => p.id === pid && !!p.local === (kind === "local"))).find(Boolean)
        || provs.find((p) => !!p.local === (kind === "local"));
      for (const role of ["planner", "coder", "reviewer"]) {
        const rule = preset.roles[role];
        if (rule === "same") { applyResult(await Bridge.call("set_role", role, "", "", true)); continue; }
        if (rule.model) {
          const p = provs.find((x) => x.id === rule.provider);
          if (!p) { UI.toast(`Enable ${rule.provider === "freepi" ? "Freepi" : "OpenRouter"} in Settings > Providers to use the default ${NAMES[role]}.`, "warn", 6000); continue; }
          applyResult(await Bridge.call("set_role", role, rule.provider, rule.model));
          continue;
        }
        const prov = pick(rule.kind);
        if (!prov) { UI.toast(`No enabled ${rule.kind} provider for the ${NAMES[role]}. Enable one in Settings > Providers.`, "warn", 6000); continue; }
        const res = await modelsFor(prov.id, prov.local, true);
        const vram = S.hwVram;
        const usable = res.models.filter((m) => !prov.local || MU.estimateFit(m.id, { vramGb: vram, sizeGb: m.size_gb }).level !== "too_large");
        let pool = usable.length ? usable : res.models;
        let chosen;
        if (rule.free) {                                      // best FREE model for the role, never a paid one by surprise
          const free = pool.filter((m) => MU.tagsFor(m).free);
          if (!free.length) { UI.toast(`${prov.name} lists no free models right now, so the ${NAMES[role]} was not changed.`, "warn", 6000); continue; }
          chosen = MU.rankModels(free, (Cfg.freeRanking || {})[role])[0];
        } else {
          const rx = Cfg.modelPrefs[role] || [];
          chosen = rx.map((r) => pool.find((m) => r.test(m.id))).find(Boolean) || pool[0];
        }
        if (!chosen) { UI.toast(`${prov.name} has no models to pick for the ${NAMES[role]}.`, "warn", 6000); continue; }
        applyResult(await Bridge.call("set_role", role, prov.id, chosen.id));
      }
      UI.toast(`${preset.label} preset applied`, "ok");
    } finally { S.applying = false; render(); }
  }

  /* ── AgentRow ──────────────────────────────────────────────────────────────────────────────────────────── */
  /* two calm lines under the role: the model (whole words, end ellipsis, full id on hover) and where it runs */
  function subHtml(a) {
    if (!a.model) return `<span class="agent-model"><span class="msub">No model selected</span></span>`;
    const p = MU.parseModelId(a.model);
    const name = p.name + (p.detail ? ":" + p.detail : "");
    const tail = a.same_as_planner ? "Same as Planner" : a.provider_name;
    return `<span class="agent-model" title="${esc(a.model)}"><b class="mname-full">${esc(name)}</b>${p.variant ? `<span class="vbadge ${p.variant === "free" ? "free" : ""}">${esc(p.variant)}</span>` : ""}</span>
      <span class="agent-prov">${esc(tail)}${p.vendor && !a.same_as_planner ? ` · ${esc(p.vendor)}` : ""}</span>`;
  }
  function AgentRow(a) {
    const open = S.open === a.role, st = statusOf(a), p = MU.parseModelId(a.model);
    const full = [a.model, p.vendor && `by ${p.vendor}`, `via ${a.provider_name}`].filter(Boolean).join(" ");
    const row = document.createElement("div");
    row.className = "agent-row" + (open ? " open" : "");
    row.dataset.role = a.role;
    row.innerHTML = `<button class="agent-head" id="ah-${a.role}" aria-expanded="${open}" aria-controls="ae-${a.role}" title="${esc(full)}">
        <span class="role-bar ${a.role}" aria-hidden="true"></span>
        <span class="agent-main">
          <span class="agent-line"><span class="agent-name">${NAMES[a.role]}</span>
            <span class="status-chip ${st.cls}">${UI.icon(st.icon, "sm")}${st.text}</span></span>
          <span class="agent-sub">${subHtml(a)}</span></span>
        <span class="chev" aria-hidden="true">${UI.icon("chevron-down", "sm")}</span></button>
      <div class="agent-edit" id="ae-${a.role}" role="region" aria-labelledby="ah-${a.role}"></div>`;
    row.querySelector(".agent-head").addEventListener("click", () => { S.open = open ? null : a.role; render(); if (!open) row.scrollIntoView({ block: "nearest" }); });
    if (open) row.querySelector(".agent-edit").appendChild(AgentEditor(a));
    return row;
  }

  /* ── AgentEditor: stacked, full width ──────────────────────────────────────────────────────────────────── */
  function AgentEditor(a) {
    const el = document.createElement("div");
    el.className = "ed";
    const rev = a.role === "reviewer";
    const planner = S.agents.find((x) => x.role === "planner");
    el.innerHTML = `
      ${rev ? `<label class="chk"><input type="checkbox" id="same-${a.role}" ${a.same_as_planner ? "checked" : ""}><span class="chk-box" aria-hidden="true">${UI.icon("check", "sm")}</span>
          <span>Use Planner's model</span></label>
        <div class="ed-using t-caption text-3" ${a.same_as_planner ? "" : "hidden"}>${planner ? `Using ${esc(MU.parseModelId(planner.model).name)} via ${esc(planner.provider_name)}` : ""}</div>` : ""}
      <div class="ed-fields" ${rev && a.same_as_planner ? "hidden" : ""}>
        <div class="ed-field"><span class="ed-label" id="pl-${a.role}">Provider</span><button class="select ed-select" data-k="p" aria-labelledby="pl-${a.role}"></button></div>
        <div class="ed-field"><span class="ed-label" id="ml-${a.role}">Model</span><div class="ed-model" data-k="m" aria-labelledby="ml-${a.role}"></div></div>
      </div>
      ${a.engine_upstream ? `<div class="ed-upstream t-caption text-3">${UI.icon("link", "sm")}<span>Runs through the Claude Code engine, so this is its upstream${a.upstream_url ? `: ${esc(a.upstream_url)}` : ""}.</span></div>` : ""}
      <div class="ed-fit"></div>`;
    if (rev) el.querySelector("input").addEventListener("change", async (e) => {
      const same = e.target.checked;
      if (same) applyResult(await Bridge.call("set_role", "reviewer", "", "", true));
      else applyResult(await Bridge.call("set_role", "reviewer", a.provider, a.model));      // start from the Planner's choice, then edit
    });
    const fit = FitWarning(a);
    if (fit) el.querySelector(".ed-fit").appendChild(fit);
    if (rev && a.same_as_planner) return el;
    fillProvider(el, a);
    fillModel(el.querySelector(".ed-model"), a);
    return el;
  }
  async function fillProvider(el, a) {
    const provs = await providers();
    UI.select(el.querySelector('[data-k="p"]'), provs.map((p) => ({ label: p.name, value: p.id })), a.provider,
      async (v) => applyResult(await Bridge.call("set_role", a.role, v, "")));
  }
  function modelButton(a) {
    const p = MU.parseModelId(a.model);
    const b = document.createElement("button");
    b.className = "select ed-select model-btn";
    b.setAttribute("aria-haspopup", "dialog");
    b.setAttribute("aria-labelledby", `ml-${a.role}`);
    b.title = a.model;
    b.innerHTML = `<span class="mb-main"><b class="mname" data-full="${esc(p.name + (p.detail ? ":" + p.detail : ""))}">${esc(p.name + (p.detail ? ":" + p.detail : "") || "Choose a model")}</b>${p.variant ? `<span class="vbadge ${p.variant === "free" ? "free" : ""}">${esc(p.variant)}</span>` : ""}${p.vendor ? `<span class="msub"> · ${esc(p.vendor)}</span>` : ""}</span>${UI.icon("chevrons-up-down", "sm")}`;
    return b;
  }
  async function fillModel(slot, a) {
    const prov = (await providers()).find((p) => p.id === a.provider) || { id: a.provider, name: a.provider_name, local: a.local };
    const choose = async (id) => applyResult(await Bridge.call("set_role", a.role, a.provider, id));
    const openPicker = (btn, models) => ModelCombobox.open({
      anchor: btn, role: a.role, provider: prov, current: a.model, vramGb: a.vram_gb || S.hwVram, numCtx: a.num_ctx || 16384,
      models, onSelect: choose,
      onBrowse: async () => { const r = await Bridge.call("pick_gguf"); if (r && r.ok) choose(r.name); else if (r && r.error) UI.toast(r.error, "err"); },
    });
    if (!prov.local) {                                       // cloud: the picker loads (and caches) its own list
      const btn = modelButton(a); slot.appendChild(btn);
      btn.addEventListener("click", () => openPicker(btn));
      return;
    }
    slot.innerHTML = `<div class="ed-loading t-callout text-3" aria-busy="true">${UI.icon("loader-circle", "sm")}Detecting models…</div>`;
    const res = await modelsFor(prov.id, true);
    const hit = S.cache.get(prov.id); if (hit) hit.res = res;
    if (!slot.isConnected) return;
    slot.innerHTML = "";
    if (!res.models.length) {                                // nothing detected: empty state
      slot.innerHTML = `<div class="ed-empty">${UI.icon(res.ok ? "search" : "circle-x")}
        <div><div class="t-body-strong" style="font:var(--t-body-strong)">${res.ok ? "No models found" : "Could not reach the server"}</div>
        <div class="t-caption text-3">${esc(res.ok ? (prov.id === "llamacpp" ? "Load a model in llama-server, or pick a GGUF file." : "Nothing is loaded on this server.") : res.error)}</div></div>
        <div class="ed-empty-actions"><button class="btn" data-a="retry">${UI.icon("refresh-cw", "sm")}Retry</button>
        ${prov.id === "llamacpp" ? `<button class="btn primary" data-a="browse">${UI.icon("folder-open", "sm")}Browse GGUF…</button>` : ""}</div></div>`;
      slot.querySelector('[data-a="retry"]').onclick = async () => { S.cache.delete(prov.id); slot.innerHTML = ""; fillModel(slot, a); };
      const br = slot.querySelector('[data-a="browse"]');
      if (br) br.onclick = async () => { const r = await Bridge.call("pick_gguf"); if (r && r.ok) choose(r.name); else if (r && r.error) UI.toast(r.error, "err"); };
      return;
    }
    if (res.models.length === 1) {                           // one model: nothing to choose, so no select
      const only = res.models[0], p = MU.parseModelId(only.id);
      slot.innerHTML = `<div class="ed-static" title="${esc(only.id)}">${UI.icon("circle-check", "sm")}<b class="mname" data-full="${esc(p.name)}">${esc(p.name)}</b></div>
        <div class="t-caption text-3">Only model on this server</div>
        ${a.model !== only.id ? `<button class="btn primary ed-use">Use this model</button>` : ""}`;
      const u = slot.querySelector(".ed-use"); if (u) u.onclick = () => choose(only.id);
      fitNames(slot);
      return;
    }
    const btn = modelButton(a); slot.appendChild(btn);
    btn.addEventListener("click", () => openPicker(btn, res.models));
    fitNames(slot);
  }

  /* ── FitWarning: inline panel, not a tooltip paragraph ─────────────────────────────────────────────────── */
  function FitWarning(a) {
    const f = fitOf(a);
    const reasoning = a.role === "coder" && a.reasoning;
    const bad = f.level === "too_large" || f.level === "tight";
    if (!a.local || (!bad && !reasoning)) return null;
    const el = document.createElement("div");
    if (bad && Prefs().isDismissed(a.provider, a.model)) {
      el.className = "fit-dismissed t-caption text-3";
      el.innerHTML = `${UI.icon("triangle-alert", "sm")}Fit warning hidden for this model<button class="link" type="button">Show</button>`;
      el.querySelector("button").onclick = () => { Prefs().undismiss(a.provider, a.model); render(); };
      return el;
    }
    const gb = (v) => (v >= 10 ? Math.round(v) : v), need = f.need != null ? `~${gb(f.need)} GB` : "", vram = f.vram != null ? `${gb(f.vram)} GB` : "";
    const canSwitch = a.role === "coder" && a.model !== Cfg.recommendedCoder;
    const target = MU.parseModelId(Cfg.recommendedCoder).pretty;
    el.className = `fit-panel ${f.level}`;
    el.setAttribute("role", "group");
    el.setAttribute("aria-label", "Model fit");
    el.innerHTML = `
      ${bad ? `<div class="fit-head">${UI.icon(f.level === "too_large" ? "ban" : "triangle-alert")}
        <span>${f.level === "too_large" ? `Won't fit: needs ${need}, ${vram} VRAM detected` : `Tight fit: needs ${need} of ${vram} VRAM`}</span></div>
        <div class="fit-bars" role="img" aria-label="Needs ${need}; ${vram} of VRAM available">
          <div class="fit-line"><span>Required</span><div class="fit-track"><i class="req" style="width:100%"></i></div><span>${need}</span></div>
          <div class="fit-line"><span>Available</span><div class="fit-track"><i class="avail" style="width:${Math.min(100, Math.round(100 / f.ratio))}%"></i></div><span>${vram}</span></div></div>` : ""}
      ${reasoning ? `<div class="fit-note t-caption">${UI.icon("clock", "sm")}Reasoning model: slower per file</div>` : ""}
      ${bad ? `<div class="fit-actions">${canSwitch ? `<button class="btn primary" data-a="switch">Switch to ${esc(target)}</button>` : ""}
        <button class="btn" data-a="keep">Keep anyway</button></div>` : ""}`;
    const sw = el.querySelector('[data-a="switch"]');
    if (sw) sw.onclick = async () => { sw.disabled = true; const r = await Bridge.call("use_recommended_coder"); applyResult(r); S.cache.delete("ollama"); UI.toast(`Coder set to ${target}`, "ok"); };
    const keep = el.querySelector('[data-a="keep"]');
    if (keep) keep.onclick = () => { Prefs().dismiss(a.provider, a.model); render(); };
    return el;
  }
  const Prefs = () => MU.Prefs;

  /* ── layout / ellipsis ─────────────────────────────────────────────────────────────────────────────────── */
  function fitNames(root) {
    root.querySelectorAll(".mname[data-full]").forEach((el) => {
      el.textContent = el.dataset.full;
      if (el.scrollWidth <= el.clientWidth + 1) return;
      el.textContent = MU.midEllipsis(el.dataset.full, el.clientWidth - 2, getComputedStyle(el).font);
    });
  }
  let ro = null;
  function render() {
    const host = S.host && S.host.el;
    if (!host) return;
    host.innerHTML = "";
    host.appendChild(PresetSwitcher());
    const list = document.createElement("div");
    list.className = "group agent-list";
    S.agents.forEach((a) => list.appendChild(AgentRow(a)));
    host.appendChild(list);
    fitNames(host);
    if (!ro) { ro = new ResizeObserver(() => fitNames(S.host.el)); ro.observe(host); }
  }

  window.AgentsPanel = {
    mount(el, onAgents) { S.host = { el, onAgents: onAgents || (() => {}) }; MU.Prefs.load(Bridge).then(render); },
    set(list) { S.agents = list || []; render(); },
    setHardware(vramGb) { if (vramGb !== S.hwVram) { S.hwVram = vramGb; render(); } },
    refreshProviders() { S.providers = null; },
  };
})();
