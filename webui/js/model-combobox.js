/* ModelCombobox: a searchable, virtualised model picker that opens as a wide popover beside the sidebar (a centred
   modal on narrow windows), so it never covers the row being edited.

     ModelCombobox.open({ anchor, role, provider: {id, name, local, kind}, current, vramGb, numCtx,
                          models (optional, preloaded: [{id, context, free, price_in, price_out, size_gb}]),
                          load(refresh) (optional, used instead of models_info),
                          onSelect(id), onBrowse() (optional, llama.cpp "Browse GGUF…") })

   Search + count, chips (Free / Code / Reasoning / Fits VRAM), "Recommended" and "Recently used" sections, vendor
   groups with a sticky header, keyboard (Up/Down/Home/End/Enter/Esc, Tab is trapped), roles combobox/listbox/option.
   Rows have fixed heights, so only the visible ones are in the DOM (300+ models stay fast). */
(function () {
  "use strict";
  const MU = window.ModelUtils;
  const ROW_H = 34, HEAD_H = 26, BUFFER = 6;
  let inst = null;

  function open(o) {
    if (inst) inst.close(false);
    const S = {
      o, all: [], state: "loading", error: "", query: "", chips: { free: false, code: false, reasoning: false, fits: false },
      items: [], offs: [], total: 0, active: -1, sticky: null,
    };
    const prov = o.provider;
    const canFit = !!(prov.local && o.vramGb);
    const modal = innerWidth < 720 || innerWidth - sidebarRight() - 16 < 420;

    const pop = document.createElement("div");
    pop.className = "mc-pop mat-thick" + (modal ? " mc-modal" : "");
    pop.setAttribute("role", "dialog");
    pop.setAttribute("aria-label", `Select model for ${o.role}`);
    pop.innerHTML = `
      <div class="mc-head"><span class="mc-title">Select model</span><span class="mc-sub t-caption text-3"></span>
        <button class="btn icon-btn mc-refresh" aria-label="Reload model list" data-tip="Reload list">${UI.icon("refresh-cw", "sm")}</button>
        <button class="btn icon-btn mc-x" aria-label="Close">${UI.icon("x", "sm")}</button></div>
      <div class="mc-search">${UI.icon("search", "sm")}
        <input type="text" role="combobox" aria-expanded="true" aria-controls="mc-list" aria-autocomplete="list"
          aria-label="Search models" placeholder="Search models" spellcheck="false" autocomplete="off">
        <span class="mc-count t-caption text-3" id="mc-count" aria-live="polite"></span></div>
      <div class="mc-chips" role="group" aria-label="Filters">
        ${prov.local ? "" : `<button class="mc-chip" data-c="free" aria-pressed="false">Free</button>`}
        <button class="mc-chip" data-c="code" aria-pressed="false">Code</button>
        <button class="mc-chip" data-c="reasoning" aria-pressed="false">Reasoning</button>
        ${canFit ? `<button class="mc-chip" data-c="fits" aria-pressed="false" data-tip="Hide models that will not fit ${o.vramGb} GB of VRAM">Fits VRAM</button>` : ""}
      </div>
      <div class="mc-body"><div class="mc-sticky" aria-hidden="true"></div>
        <div class="mc-scroller" id="mc-list" role="listbox" aria-label="Models" tabindex="-1"><div class="mc-spacer"><div class="mc-rows"></div></div></div>
        <div class="mc-status"></div></div>`;
    let backdrop = null;
    if (modal) { backdrop = document.createElement("div"); backdrop.className = "mc-backdrop"; document.body.appendChild(backdrop); }
    document.body.appendChild(pop);

    const $ = (s) => pop.querySelector(s);
    const input = $("input"), scroller = $(".mc-scroller"), rowsEl = $(".mc-rows"), spacer = $(".mc-spacer");
    const statusEl = $(".mc-status"), stickyEl = $(".mc-sticky"), countEl = $(".mc-count");
    $(".mc-sub").textContent = `${cap(o.role)} · ${prov.name}`;

    function sidebarRight() { const sb = document.getElementById("sidebar"); return sb ? sb.getBoundingClientRect().right : 0; }
    function place() {
      if (modal) return;
      const a = o.anchor.getBoundingClientRect();
      const h = Math.min(580, innerHeight - 16);
      const left = sidebarRight() + 8;
      pop.style.left = left + "px";
      pop.style.width = Math.min(480, innerWidth - left - 8) + "px";
      pop.style.height = h + "px";
      pop.style.top = Math.max(8, Math.min(a.top - 80, innerHeight - h - 8)) + "px";
    }
    place();

    /* ── data ─────────────────────────────────────────────────────────────────────────────────────────── */
    async function load(refresh) {
      S.state = "loading"; S.error = ""; paint();
      if (o.models && !refresh) { S.all = o.models; S.state = o.models.length ? "ready" : "empty"; build(); return; }
      let r;
      try { r = await (o.load ? o.load(!!refresh) : Bridge.call("models_info", prov.id, !!refresh)); } catch (e) { r = { ok: false, error: String(e), models: [] }; }
      if (inst !== S) return;                       // closed while loading
      r = r || { ok: false, error: "No answer from the app", models: [] };
      S.all = (r.models || []).map((m) => (typeof m === "string" ? { id: m } : m));
      S.error = r.ok ? "" : (r.error || "Could not reach the server");
      S.state = S.all.length ? "ready" : (S.error ? "error" : "empty");
      build();
    }

    /* ── model list -> flat items (headers + options) ─────────────────────────────────────────────────── */
    function enrich(m) {
      const t = MU.tagsFor(m);
      const fit = prov.local ? MU.estimateFit(m.id, { vramGb: o.vramGb, numCtx: o.numCtx, sizeGb: m.size_gb }) : { level: "unknown" };
      return { info: m, tags: t, fit, p: MU.parseModelId(m.id) };
    }
    function build() {
      const words = S.query.toLowerCase().split(/\s+/).filter(Boolean);
      const anyFilter = words.length || Object.values(S.chips).some(Boolean);
      const rich = S.all.map(enrich).filter((e) => {
        const hay = (e.info.id + " " + e.p.vendor).toLowerCase();
        if (!words.every((w) => hay.includes(w))) return false;
        if (S.chips.free && !e.tags.free) return false;
        if (S.chips.code && !e.tags.code) return false;
        if (S.chips.reasoning && !e.tags.reasoning) return false;
        if (S.chips.fits && e.fit.level === "too_large") return false;
        return true;
      });
      const items = [];
      const group = (label, list, kind) => { if (list.length) { items.push({ type: "head", label, count: list.length }); list.forEach((e) => items.push({ type: "opt", e, kind })); } };
      if (!anyFilter) {
        const byId = new Map(rich.map((e) => [e.info.id, e]));
        const recs = [];
        (AgentConfig.recommended[o.role] || []).forEach((rx) => rich.forEach((e) => { if (rx.test(e.info.id) && !recs.includes(e) && recs.length < 4) recs.push(e); }));
        group("Recommended", recs, "rec");
        group("Recently used", MU.Prefs.recentFor(prov.id).map((id) => byId.get(id)).filter(Boolean).slice(0, 5), "recent");
      }
      const vendors = new Map();
      rich.forEach((e) => { const v = e.p.vendor || "Other"; if (!vendors.has(v)) vendors.set(v, []); vendors.get(v).push(e); });
      [...vendors.keys()].sort((a, b) => (a === "Other") - (b === "Other") || a.localeCompare(b, undefined, { sensitivity: "base" }))
        .forEach((v) => group(v, vendors.get(v).sort((a, b) => a.info.id.localeCompare(b.info.id)), "v"));
      S.items = items;
      S.offs = []; let y = 0;
      items.forEach((it) => { S.offs.push(y); y += it.type === "head" ? HEAD_H : ROW_H; });
      S.total = y;
      const n = rich.length;
      countEl.textContent = S.state === "ready" ? (anyFilter ? `${n} of ${S.all.length}` : `${S.all.length} models`) : "";
      const cur = items.findIndex((it) => it.type === "opt" && it.e.info.id === o.current);
      S.active = items.findIndex((it, i) => it.type === "opt" && (cur < 0 || i === cur));
      scroller.scrollTop = 0;
      paint();
      if (S.active >= 0 && cur >= 0) reveal(S.active);
    }

    /* ── painting: status / virtual rows / sticky header ──────────────────────────────────────────────── */
    function paint() {
      const ready = S.state === "ready" && S.items.length > 0;
      scroller.style.display = ready ? "" : "none";
      spacer.style.height = S.total + "px";
      statusEl.innerHTML = "";
      pop.querySelector(".mc-body").setAttribute("aria-busy", String(S.state === "loading"));
      if (S.state === "loading") {
        statusEl.innerHTML = Array.from({ length: 7 }, () => `<div class="mc-skel"></div>`).join("") +
          `<div class="mc-msg t-callout text-3">${prov.local ? "Asking the server for its models…" : "Loading models…"}</div>`;
      } else if (S.state === "error" || S.state === "empty" || (S.state === "ready" && !S.items.length)) {
        const none = S.state === "ready";
        const title = none ? "No models match" : S.state === "error" ? "Could not load models" : (prov.id === "llamacpp" ? "No models found on the server" : "No models available");
        const hint = none ? "Try a different search or clear the filters."
          : S.state === "error" ? esc(S.error)
          : prov.id === "llamacpp" ? "Start llama-server with a model, then reload, or pick a GGUF file." : "Check the provider in Settings > Providers.";
        statusEl.innerHTML = `<div class="mc-empty">${UI.icon(S.state === "error" ? "circle-x" : "search")}<div class="t-body-strong" style="font:var(--t-body-strong)">${title}</div>
          <div class="t-callout text-2">${hint}</div><div class="mc-empty-actions">
          ${none ? `<button class="btn" data-a="clear">Clear filters</button>` : `<button class="btn" data-a="retry">${UI.icon("refresh-cw", "sm")}Retry</button>`}
          ${!none && prov.id === "llamacpp" && o.onBrowse ? `<button class="btn primary" data-a="browse">${UI.icon("folder-open", "sm")}Browse GGUF…</button>` : ""}</div></div>`;
        statusEl.querySelector('[data-a="retry"]')?.addEventListener("click", () => load(true));
        statusEl.querySelector('[data-a="clear"]')?.addEventListener("click", () => { S.query = ""; input.value = ""; Object.keys(S.chips).forEach((k) => (S.chips[k] = false)); syncChips(); build(); input.focus(); });
        statusEl.querySelector('[data-a="browse"]')?.addEventListener("click", () => { close(); o.onBrowse(); });
      }
      if (S.state === "error" && S.items.length) { /* cached list still usable: show it, with the error as a banner */
        statusEl.insertAdjacentHTML("afterbegin", `<div class="mc-banner t-caption">${UI.icon("triangle-alert", "sm")}Showing the last known list · ${esc(S.error)}</div>`);
      }
      rows();
    }
    function esc(s) { return UI.esc(s); }

    function rows() {
      if (!S.items.length || scroller.style.display === "none") { rowsEl.innerHTML = ""; stickyEl.hidden = true; return; }
      const st = scroller.scrollTop, vh = scroller.clientHeight || 400;
      let lo = 0, hi = S.items.length - 1;                       // first item whose bottom is below the scroll top
      while (lo < hi) { const mid = (lo + hi) >> 1; const bottom = S.offs[mid] + (S.items[mid].type === "head" ? HEAD_H : ROW_H); if (bottom <= st) lo = mid + 1; else hi = mid; }
      const first = Math.max(0, lo - BUFFER);
      let html = "";
      for (let i = first; i < S.items.length && S.offs[i] < st + vh + BUFFER * ROW_H; i++) html += rowHtml(i);
      rowsEl.innerHTML = html;
      let h = -1;                                                 // sticky: the header of the section at the top
      for (let i = 0; i < S.items.length && S.offs[i] <= st; i++) if (S.items[i].type === "head") h = i;
      const stuck = st > 0 && h >= 0 && S.offs[h] < st ? S.items[h] : null;
      stickyEl.hidden = !stuck;
      if (stuck) stickyEl.innerHTML = headHtml(stuck);
      rowsEl.querySelectorAll(".mc-name[data-mid]").forEach(fitName);
      const a = S.items[S.active];
      if (a && a.type === "opt") input.setAttribute("aria-activedescendant", "mc-o-" + S.active); else input.removeAttribute("aria-activedescendant");
    }
    function headHtml(it) { return `<span>${esc(it.label)}</span><span class="mc-hcount">${it.count}</span>`; }
    function rowHtml(i) {
      const it = S.items[i], top = S.offs[i];
      if (it.type === "head") return `<div class="mc-head-row" role="presentation" style="top:${top}px;height:${HEAD_H}px">${headHtml(it)}</div>`;
      const { info, tags, fit, p } = it.e;
      const cur = info.id === o.current;
      const price = !tags.free && (info.price_in != null || info.price_out != null) ? MU.fmtPrice(info.price_in, info.price_out) : "";
      const meta = [
        prov.local && fit.level !== "unknown" ? `<span class="fitb ${fit.level}" data-tip="~${fit.need} GB needed, ${fit.vram} GB VRAM">${UI.icon(fit.level === "fits" ? "check" : fit.level === "tight" ? "triangle-alert" : "ban", "sm")}${{ fits: "Fits", tight: "Tight", too_large: "Too large" }[fit.level]}</span>` : "",
        info.context ? `<span class="mc-ctx" data-tip="Context window">${MU.fmtCtx(info.context)}</span>` : "",
        tags.free ? `<span class="vbadge free">free</span>` : price ? `<span class="mc-price" data-tip="Price per million tokens, input/output">${esc(price)}</span>` : "",
      ].join("");
      return `<div class="mc-opt${i === S.active ? " active" : ""}${cur ? " cur" : ""}" role="option" id="mc-o-${i}" aria-selected="${cur}" data-i="${i}" title="${esc(info.id)}" style="top:${top}px;height:${ROW_H}px">
        <span class="mc-check">${cur ? UI.icon("check", "sm") : ""}</span>
        <span class="mc-name" data-mid="${esc(p.name + (p.detail ? ":" + p.detail : ""))}">${esc(p.name)}</span>${p.variant && !tags.free ? `<span class="vbadge">${esc(p.variant)}</span>` : ""}
        ${p.detail ? `<span class="mc-detail">${esc(p.detail)}</span>` : ""}<span class="mc-meta">${meta}</span></div>`;
    }
    function fitName(el) {                                          // middle-ellipsis for names that overflow
      if (el.scrollWidth <= el.clientWidth + 1) return;
      const full = el.dataset.mid;
      el.textContent = MU.midEllipsis(full, el.clientWidth - 2, getComputedStyle(el).font);
    }

    function reveal(i) {
      const top = S.offs[i], bottom = top + ROW_H, st = scroller.scrollTop, vh = scroller.clientHeight;
      if (top - HEAD_H < st) scroller.scrollTop = Math.max(0, top - HEAD_H);
      else if (bottom > st + vh) scroller.scrollTop = bottom - vh;
      rows();
    }
    function move(d) {
      const opts = S.items.map((it, i) => (it.type === "opt" ? i : -1)).filter((i) => i >= 0);
      if (!opts.length) return;
      const at = opts.indexOf(S.active);
      S.active = opts[d === "home" ? 0 : d === "end" ? opts.length - 1 : Math.max(0, Math.min(opts.length - 1, (at < 0 ? 0 : at) + d))];
      reveal(S.active);
    }
    function choose(i) {
      const it = S.items[i];
      if (!it || it.type !== "opt") return;
      const id = it.e.info.id;
      close();
      MU.Prefs.pushRecent(prov.id, id);
      o.onSelect(id);
    }
    function syncChips() { pop.querySelectorAll(".mc-chip").forEach((c) => c.setAttribute("aria-pressed", String(!!S.chips[c.dataset.c]))); }

    /* ── events ───────────────────────────────────────────────────────────────────────────────────────── */
    scroller.addEventListener("scroll", () => requestAnimationFrame(rows));
    rowsEl.addEventListener("mousedown", (e) => e.preventDefault());           // keep focus in the search box
    rowsEl.addEventListener("click", (e) => { const r = e.target.closest(".mc-opt"); if (r) choose(+r.dataset.i); });
    rowsEl.addEventListener("mousemove", (e) => {
      const r = e.target.closest(".mc-opt");
      if (r && +r.dataset.i !== S.active) { rowsEl.querySelector(".mc-opt.active")?.classList.remove("active"); S.active = +r.dataset.i; r.classList.add("active"); input.setAttribute("aria-activedescendant", r.id); }
    });
    input.addEventListener("input", () => { S.query = input.value; build(); });
    pop.querySelectorAll(".mc-chip").forEach((c) => c.addEventListener("click", () => { S.chips[c.dataset.c] = !S.chips[c.dataset.c]; syncChips(); build(); }));
    $(".mc-x").addEventListener("click", () => close());
    $(".mc-refresh").addEventListener("click", () => { o.models = null; load(true); });
    pop.addEventListener("keydown", (e) => {
      if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); if (input.value) { input.value = ""; S.query = ""; build(); } else close(); return; }
      if (e.key === "ArrowDown") { e.preventDefault(); move(1); } else if (e.key === "ArrowUp") { e.preventDefault(); move(-1); }
      else if (e.key === "PageDown") { e.preventDefault(); move(8); } else if (e.key === "PageUp") { e.preventDefault(); move(-8); }
      else if ((e.key === "Home" || e.key === "End") && e.target === input && e.ctrlKey) { e.preventDefault(); move(e.key === "Home" ? "home" : "end"); }
      else if (e.key === "Enter" && e.target === input) { e.preventDefault(); choose(S.active); }
      else if (e.key === "Tab") {                                              // focus trap
        const f = [...pop.querySelectorAll("input, button:not([disabled])")].filter((x) => x.offsetParent !== null);
        if (!f.length) return;
        const i = f.indexOf(document.activeElement);
        const n = e.shiftKey ? (i <= 0 ? f.length - 1 : i - 1) : (i === f.length - 1 ? 0 : i + 1);
        e.preventDefault(); f[n].focus();
      }
    });
    const outside = (e) => { if (!pop.contains(e.target)) close(); };
    document.addEventListener("mousedown", outside, true);
    const onResize = () => { if (inst === S) { place(); rows(); } };
    window.addEventListener("resize", onResize);

    function close(restore = true) {
      if (inst !== S) return;
      inst = null;
      document.removeEventListener("mousedown", outside, true);
      window.removeEventListener("resize", onResize);
      pop.remove(); if (backdrop) backdrop.remove();
      if (restore && o.anchor && o.anchor.isConnected) o.anchor.focus();
    }
    S.close = close;
    inst = S;
    requestAnimationFrame(() => input.focus());
    load(false);
    return S;
  }

  function close(restore) { if (inst) inst.close(restore !== false); }
  const cap = (s) => s.charAt(0).toUpperCase() + s.slice(1);
  window.ModelCombobox = { open, close, isOpen: () => !!inst };
})();
