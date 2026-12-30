/* Visual QA view: the design specification the run builds to, the screenshots the engine took, the issues
   found, the four quality scores and the assets. Read-only -- it renders what the engine already recorded
   (Api.visual_qa), never triggers a screenshot or a model call. */
(function () {
  "use strict";
  const $ = (s, el = document) => el.querySelector(s);
  const view = (n) => $(`.view[data-view="${n}"]`);
  const V = { data: null, prev: {}, loading: false };
  const CATS = ["functional", "visual", "technical", "accessibility"];
  const kb = (n) => `${Math.round((n || 0) / 1024)} KB`;
  const pct = (d) => `${(d * 100).toFixed(1)}%`;
  const scoreCls = (v) => (v == null ? "" : v >= 80 ? "ok" : v >= 50 ? "warn" : "bad");

  function shell() {
    view("visual").innerHTML = `<div class="pane vq-pane mat-thin">
      <div class="pane-head">
        <span class="t-headline" style="font:var(--t-headline)">Visual QA</span>
        <span class="badge" id="vqStage">idle</span>
        <span class="sp"></span>
        <button class="btn" id="vqReload">Refresh</button>
      </div>
      <div class="vq-body" id="vqBody"></div></div>`;
    $("#vqReload").onclick = () => load(true);
  }

  async function load(force) {
    if (V.loading) return;
    V.loading = true;
    const r = await Bridge.call("visual_qa", true);
    V.loading = false;
    if (!r || !r.ok) return;
    V.data = r;
    render();
  }

  function render() {
    const d = V.data, body = $("#vqBody");
    if (!body) return;
    $("#vqStage").textContent = !d.has_round ? "no round yet" : d.cached ? "critique reused from cache" : "critique fresh";
    $("#vqStage").className = "badge" + (d.cached ? " ok" : "");
    const nothing = !d.has_round && !Object.keys(d.scores || {}).length && !Object.keys(d.brief || {}).length && !(d.assets || []).length;
    if (nothing) {
      body.innerHTML = `<div class="view-hint">${UI.icon("scan-eye")}<span>Run a visual build: the design specification,
        screenshots, issues and scores appear here.</span></div>`;
      return;
    }
    const top = body.scrollTop;          // a before/after toggle re-renders; it must not jump the page
    body.innerHTML = scores(d) + spec(d) + shots(d) + issues(d) + assets(d) + history(d);
    body.scrollTop = top;
    body.querySelectorAll("[data-swap]").forEach((b) => (b.onclick = () => {
      V.prev[b.dataset.swap] = !V.prev[b.dataset.swap];
      render();
    }));
  }

  /* ── the four scores, each from checks that actually ran ─────────────────────── */
  function scores(d) {
    const s = d.scores || {};
    if (!Object.keys(s).length) return section("Quality", "No quality report yet.", "");
    const cards = CATS.filter((c) => s[c]).map((c) => {
      const x = s[c], measured = x.measured;
      return `<div class="vq-score ${scoreCls(measured ? x.value : null)}">
        <div class="vq-num">${measured && x.value != null ? x.value : "–"}</div>
        <div class="t-body-strong vq-cat">${UI.esc(c)}</div>
        <div class="t-caption text-3">${measured ? `${(x.checks || 0) - (x.failed || 0)}/${x.checks || 0} checks` : "not measured"}</div>
      </div>`;
    }).join("");
    const notes = CATS.filter((c) => s[c] && (s[c].notes || []).length)
      .map((c) => `${UI.esc(c)}: ${UI.esc((s[c].notes || []).join("; "))}`).join("<br>");
    return section("Quality",
      "Four separate scores, each the share of checks that actually ran and passed. A category nothing measured says so instead of showing a pass.",
      `<div class="vq-scores">${cards}</div>${notes ? `<div class="t-caption text-3 vq-notes">${notes}</div>` : ""}`);
  }

  /* ── design specification ─────────────────────────────────────────────────────── */
  function spec(d) {
    const b = d.brief || {};
    if (!Object.keys(b).length) return section("Design specification", "No design specification in this run.", "");
    const pal = b.palette || {}, fonts = b.fonts || {};
    const chips = Object.entries(pal).filter(([, v]) => typeof v === "string" && v[0] === "#")
      .map(([k, v]) => `<span class="vq-chip"><i style="background:${UI.esc(v)}"></i>${UI.esc(k)}<code>${UI.esc(v)}</code></span>`).join("");
    return section("Design specification",
      "The decisions every coding step builds to. Generated before implementation, not invented per file.",
      `<div class="vq-chips">${chips}</div>
       <div class="t-caption text-3">Display: ${UI.esc(fonts.display || "–")} · Body: ${UI.esc(fonts.body || "–")}</div>
       <details class="vq-det"><summary class="t-caption text-3">Full specification</summary><pre>${UI.esc(JSON.stringify(b, null, 2))}</pre></details>`);
  }

  /* ── screenshots, with before/after ───────────────────────────────────────────── */
  function shots(d) {
    const vps = d.viewports || [];
    if (!vps.length) return section("Screenshots", "No screenshots in this run.", "");
    const cells = vps.map((v) => {
      const showPrev = V.prev[v.viewport] && v.previous;
      const src = showPrev ? v.previous : v.shot;
      const meta = [v.viewport, v.changed ? "changed" : "unchanged"];
      if (v.diff != null) meta.push(pct(v.diff) + " differs" + (v.regression ? " (regression)" : " (noise)"));
      if (v.sent_bytes) meta.push(`sent ${kb(v.sent_bytes)} of ${kb(v.bytes)}`);
      else if (!v.changed) meta.push("no vision call");
      return `<figure class="vq-shot${v.regression ? " flag" : ""}">
        ${src ? `<img src="${src}" alt="${UI.esc(v.viewport)} screenshot" loading="lazy">`
              : `<div class="vq-noshot t-caption text-3">screenshot not on disk</div>`}
        <figcaption class="t-caption text-3">${UI.esc(meta.join(" · "))}</figcaption>
        ${v.previous ? `<button class="btn sm" data-swap="${UI.esc(v.viewport)}">${showPrev ? "Show after" : "Show before"}</button>` : ""}
      </figure>`;
    }).join("");
    return section("Screenshots",
      "Captured by the engine in headless Chromium. A viewport marked unchanged was not sent to the vision model at all.",
      `<div class="vq-shots">${cells}</div>`);
  }

  /* ── issues ───────────────────────────────────────────────────────────────────── */
  function issues(d) {
    const rows = (d.fixes || []).map((f) => ({ cat: "visual",
      text: `${f.selector || ""} { ${f.property || ""}: ${f.value || ""} } — ${f.why || ""}` }));
    /* The quality report lists each critique fix as a failed visual check too; show it once. */
    CATS.forEach((c) => ((d.scores[c] || {}).failures || []).forEach((t) => {
      if (!/^critique: /.test(t)) rows.push({ cat: c, text: t });
    }));
    if (!rows.length) return section("Issues (0)", "Nothing failed in the last round.", "");
    return section(`Issues (${rows.length})`,
      "Visual fixes from the critique, and every check that failed, by category.",
      `<ul class="vq-issues">${rows.map((r) => `<li><span class="badge ${r.cat === "visual" ? "" : "warn"}">${UI.esc(r.cat)}</span>
        <span class="mono t-caption">${UI.esc(r.text)}</span></li>`).join("")}</ul>`);
  }

  /* ── assets ───────────────────────────────────────────────────────────────────── */
  function assets(d) {
    const a = d.assets || [];
    if (!a.length) return section("Assets (0)", "No images in this project.", "");
    return section(`Assets (${a.length})`,
      "Downloaded into the project and verified to load. A placeholder is reported as one.",
      `<ul class="vq-assets">${a.map((r) => `<li>
        <span class="badge ${r.fallback ? "warn" : "ok"}">${UI.esc(r.fallback ? "placeholder" : r.provider || "local")}</span>
        <span class="mono t-caption">${UI.esc(r.purpose)} · ${r.width}×${r.height} · ${UI.esc(r.src)}</span>
        <span class="t-caption text-3">alt: ${UI.esc(r.alt || "(none)")}</span></li>`).join("")}</ul>`);
  }

  function history(d) {
    const h = d.history || [];
    if (!h.length) return "";
    return section(`Validation history (${h.length})`,
      "One line per visual round, newest last. 'cached' means no vision call was made.",
      `<ul class="vq-hist">${h.map((x) => `<li class="t-caption text-3">${x.cached ? "cached" : "fresh"} ·
        ${x.viewports} viewport(s) · ${x.fixes} fix(es)${x.regressions ? ` · ${x.regressions} visual change(s)` : ""}</li>`).join("")}</ul>`);
  }

  function section(title, sub, html) {
    return `<section class="vq-sec"><h3 class="t-body-strong">${UI.esc(title)}</h3>
      <p class="t-caption text-3">${UI.esc(sub)}</p>${html}</section>`;
  }

  /* ── wiring: load on open, and after a run finishes writing a round ───────────── */
  /* index.html loads these files dynamically, so "init" may already have been emitted by the time this
     file runs: build the shell straight away, or the view would stay blank until the next event. */
  function boot() { if (!$("#vqBody")) shell(); load(); }
  boot();
  App.on("init", boot);
  App.on("view", (e) => { if (e.view === "visual") boot(); });
  let t = 0;
  App.on("log", (e) => {
    if (!/critique|VERIFIED|QUALITY|Visual change/i.test(e.text || "")) return;
    clearTimeout(t);
    t = setTimeout(() => load(), 600);        // the engine just wrote a round; pick it up once, not per line
  });
})();
