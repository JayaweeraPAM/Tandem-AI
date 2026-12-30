/* Provider usage in the title bar: every provider with what Tandem counted (requests, tokens), the rate limit the
   provider last reported, its balance where it has one, and a switch to turn the provider on or off.
   "Enabled only" hides the providers that are off; the choice is remembered. */
(function () {
  "use strict";
  const esc = (s) => UI.esc(String(s ?? ""));
  const n = (v) => Number(v || 0).toLocaleString("en-US");
  const short = (v) => (v >= 1e6 ? (v / 1e6).toFixed(1) + "M" : v >= 1e4 ? Math.round(v / 1e3) + "k" : v >= 1e3 ? (v / 1e3).toFixed(1) + "k" : String(v || 0));
  const plural = (v, w) => `${n(v)} ${w}${v === 1 ? "" : "s"}`;
  const money = (v, cur = "USD") => {
    const a = Math.abs(v), t = a > 0 && a < 0.01 ? a.toFixed(4) : a.toFixed(2);
    return (v < 0 ? "-" : "") + (cur === "USD" ? "$" + t : `${t} ${cur}`);
  };
  const until = (epoch) => {
    const s = Math.max(1, Math.round(epoch - Date.now() / 1000)), m = Math.round(s / 60);
    return s < 90 ? `${s} s` : m < 60 ? `${m} min` : `${Math.floor(m / 60)} h ${m % 60} min`;
  };

  let pop = null, list = [], showAll = false, kept = new Set();   // kept: switched off just now, so still listed
  const open = new Set(), accounts = {};                          // expanded rows; id -> balance answer (null = loading)

  const tokens = (b) => b.tokens_in + b.tokens_out;

  function bar(title, used, limit, note) {
    const pct = Math.min(100, Math.round((used / limit) * 100)), tone = used >= limit ? "err" : pct >= 80 ? "warn" : "ok";
    return `<div class="pu-limit"><div class="acct-sec-head"><span>${esc(title)}</span><span class="acct-${tone}">${n(used)} / ${n(limit)}</span></div>
      <div class="acct-bar" role="progressbar" aria-label="${esc(title)}" aria-valuemin="0" aria-valuemax="${limit}" aria-valuenow="${Math.min(used, limit)}"><i class="acct-${tone}" style="width:${pct}%"></i></div>
      ${note ? `<div class="t-caption text-3">${esc(note)}</div>` : ""}</div>`;
  }

  function accountHtml(p) {
    if (!p.has_account) return "";
    const a = accounts[p.id];
    if (!a) return `<div class="account-loading t-callout text-3"><span class="spinner"></span>Asking ${esc(p.name)}…</div>`;
    if (a.error || !a.ok) return `<div class="t-callout err-text">${esc(a.error || "No answer")}</div>`;
    let out = "", kv = "";
    const fr = a.free_requests;
    if (fr && fr.limit > 0) out += bar("Free models today", fr.used || 0, fr.limit, "Resets at 00:00 UTC");
    (a.balances || []).forEach((b) => (kv += `<span>${esc(b.label)}</span><span class="${b.amount < 0 ? "err-text" : ""}">${esc(money(b.amount, b.currency))}</span>`));
    if (typeof a.usage_monthly === "number") kv += `<span>Spent this month</span><span>${money(a.usage_monthly)}</span>`;
    if (a.credits && typeof a.credits.total === "number") kv += `<span>Credit balance</span><span>${money(a.credits.total - (a.credits.used || 0))}</span>`;
    return out + (kv ? `<div class="kv">${kv}</div>` : "");
  }

  function detailHtml(p) {
    const u = p.usage, cell = (label, b) => `<div><span class="t-caption text-3">${label}</span><b>${short(b.requests)}</b>
      <span class="t-caption text-3" data-tip="${n(b.tokens_in)} in, ${n(b.tokens_out)} out">${short(tokens(b))} tok</span></div>`;
    const limits = Object.entries(p.limits || {}).map(([k, v]) =>
      bar(`Rate limit: ${k}`, Math.max(0, v.limit - v.remaining), v.limit, `Resets in ${until(v.reset_at)}`)).join("");
    const notes = [];
    if (u.total.errors) notes.push(`${plural(u.total.errors, "failed request")} in total`);
    if (u.total.estimated) notes.push(`token counts of ${plural(u.total.estimated, "request")} are estimates`);
    return `<div class="acct-grid">${cell("Today", u.today)}${cell("This week", u.week)}${cell("This month", u.month)}${cell("All time", u.total)}</div>
      ${notes.length ? `<div class="t-caption text-3">${esc(notes.join("; "))}</div>` : ""}
      ${limits}${accountHtml(p)}`;
  }

  function rowHtml(p) {
    const t = p.usage.today, missing = p.needs_key && !p.has_key;
    const sub = t.requests ? `${plural(t.requests, "request")} · ${short(tokens(t))} tokens today`
      : p.usage.total.requests ? "Not used today" : "Not used yet";
    const dot = !p.enabled ? "" : missing ? "warn" : p.status === "fail" ? "err" : "ok";
    return `<div class="pu-row ${p.enabled ? "" : "off"} ${open.has(p.id) ? "open" : ""}" data-id="${esc(p.id)}">
      <div class="pu-main"><button class="pu-toggle" aria-expanded="${open.has(p.id)}">
          <span class="dot ${dot}"></span><span class="pu-name"><span class="t-body-strong">${esc(p.name)}</span><span class="t-caption text-3">${esc(sub)}</span></span>
          ${missing ? `<span class="badge ${p.enabled ? "warn" : ""}">No key</span>` : p.local ? `<span class="badge">Local</span>` : ""}
          ${UI.icon("chevron-down", "sm")}</button>
        <button class="switch" aria-label="Enable ${esc(p.name)}"></button></div>
      <div class="pu-detail">${open.has(p.id) ? detailHtml(p) : ""}</div></div>`;
  }

  function render() {
    if (!pop || !pop.isConnected) return;
    const scroll = pop.querySelector(".pu-list")?.scrollTop || 0;
    const rows = list.filter((p) => showAll || p.enabled || kept.has(p.id));
    pop.innerHTML = `<div class="pu-head"><span class="t-body-strong">Provider usage</span>
        <label class="pu-filter t-callout text-2">Enabled only<button class="switch" id="puFilter" aria-label="Show enabled providers only"></button></label></div>
      <div class="pu-list">${rows.map(rowHtml).join("") || `<div class="t-callout text-3 pu-empty">No provider is enabled. Turn off "Enabled only" to see them all.</div>`}</div>
      <div class="pu-foot t-caption text-3"><span>Requests and tokens are counted by Tandem AI on this computer.</span>
        <button class="btn" id="puSettings">${UI.icon("settings", "sm")}<span>Manage</span></button></div>`;
    pop.querySelector(".pu-list").scrollTop = scroll;
    UI.switch(pop.querySelector("#puFilter"), !showAll, (v) => {
      showAll = !v; kept.clear(); Bridge.call("pref_set", "usage_all", showAll ? "1" : ""); render();
    });
    pop.querySelector("#puSettings").onclick = () => { UI.closePopover(); App.openSettings("providers"); };
    pop.querySelectorAll(".pu-row").forEach((row) => {
      const p = list.find((x) => x.id === row.dataset.id);
      UI.switch(row.querySelector(".switch"), p.enabled, (v) => toggle(p, v));
      row.querySelector(".pu-toggle").onclick = () => {
        if (open.has(p.id)) open.delete(p.id); else { open.add(p.id); loadAccount(p); }
        render();
      };
    });
  }

  async function toggle(p, on) {
    p.enabled = on;
    if (!on) kept.add(p.id);
    render();
    const r = await Bridge.call("set_provider", p.id, on, null);
    if (!r || !r.ok) { p.enabled = !on; render(); UI.toast(`Could not switch ${p.name} ${on ? "on" : "off"}`, "err"); return; }
    if (window.AgentsPanel) AgentsPanel.refreshProviders();
  }

  async function loadAccount(p) {
    if (!p.has_account) return;
    accounts[p.id] = null;
    accounts[p.id] = (await Bridge.call("provider_account", p.id)) || { ok: false, error: "No answer" };
    render();
  }

  async function show() {
    pop = UI.menu([], document.getElementById("usageBtn"));
    pop.classList.add("usage-pop");
    pop.setAttribute("role", "dialog"); pop.setAttribute("aria-label", "Provider usage");
    pop.innerHTML = `<div class="account-loading t-callout text-3 pu-empty"><span class="spinner"></span>Loading usage…</div>`;
    const mine = pop, r = document.getElementById("usageBtn").getBoundingClientRect();
    const place = () => { mine.style.left = Math.max(8, Math.min(r.left, innerWidth - mine.offsetWidth - 8)) + "px"; mine.style.top = r.bottom + 4 + "px"; };
    place(); requestAnimationFrame(() => requestAnimationFrame(place));     // after UI.menu's own placement pass
    kept.clear();
    const [data, all] = await Promise.all([Bridge.call("provider_usage"), Bridge.call("pref_get", "usage_all")]);
    if (!Array.isArray(data)) { mine.innerHTML = `<div class="t-callout err-text pu-empty">Could not read the provider usage.</div>`; return; }
    list = data; showAll = all === "1";
    list.filter((p) => open.has(p.id)).forEach(loadAccount);
    render();
  }

  App.on("init", () => { document.getElementById("usageBtn").onclick = show; });
})();
