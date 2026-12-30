/* App shell: icons, view switching, sidebar toggle, window controls, status bar, event pump.
   Views register handlers in later phases via App.on(type, fn). */
(function () {
  "use strict";
  const $ = (s, el = document) => el.querySelector(s);
  const $$ = (s, el = document) => [...el.querySelectorAll(s)];
  const App = (window.App = { state: {}, handlers: {} });

  App.on = (type, fn) => (App.handlers[type] = App.handlers[type] || []).push(fn);
  const emit = (App.emit = (ev) => (App.handlers[ev.type] || []).forEach((fn) => { try { fn(ev); } catch (e) { console.error(ev.type, e); } }));

  /* icons declared as data-icon="name" become Lucide sprites (prepended to any label) */
  App.hydrateIcons = function (root = document) {
    $$("[data-icon]", root).forEach((el) => {
      if (el.querySelector(":scope > svg.icon")) return;
      const label = el.textContent.trim();
      el.innerHTML = UI.icon(el.dataset.icon, el.classList.contains("sb-item") ? "sm" : "") +
        (label ? `<span class="lbl">${UI.esc(label)}</span>` : "");
    });
  };

  /* ── views ─────────────────────────────────────────────────────────────── */
  App.showView = function (name) {
    $$(".view").forEach((v) => v.classList.toggle("active", v.dataset.view === name));
    App.state.view = name;
    App.views && App.views.select(name);
    emit({ type: "view", view: name });
  };

  function placeholder(view, icon, title, line) {
    const el = $(`.view[data-view="${view}"]`);
    if (el && !el.children.length) {
      el.innerHTML = `<div class="view-empty mat-thin">${UI.icon(icon)}<div class="t-headline">${UI.esc(title)}</div>
        <div class="t-callout text-3">${UI.esc(line)}</div></div>`;
    }
  }

  /* ── status bar ────────────────────────────────────────────────────────── */
  const fmtTime = (s) => { s = Math.floor(s || 0); const m = Math.floor(s / 60), h = Math.floor(m / 60);
    return (h ? h + ":" + String(m % 60).padStart(2, "0") : String(m).padStart(2, "0")) + ":" + String(s % 60).padStart(2, "0"); };
  /* the right panel: hidden on request; in a small window it opens over the page instead */
  App.toggleInspector = function () {
    $(".app").classList.toggle(matchMedia("(max-width: 1180px)").matches ? "inspector-over" : "inspector-collapsed");
  };
  App.setStatus = function (text, kind = "") {
    const el = $("#sbStatus");
    el.innerHTML = `<span class="dot ${kind}"></span><span>${UI.esc(text)}</span>`;
  };
  function renderStatusBar(st) {
    const online = (st.agents || []).filter((a) => a.online).length;
    $("#sbAgents").innerHTML = `<span class="dot ${online === 3 ? "ok" : online ? "warn" : "err"}"></span>${online} of 3 agents online`;
    const ws = $("#sbWorkspace");
    ws.innerHTML = UI.icon("folder", "sm") + `<span>${UI.esc(st.workspace_name || "")}</span>`;
    ws.dataset.tip = st.workspace || "";
  }

  /* ── event pump: Python -> UI ─────────────────────────────────────────── */
  async function pump() {
    const r = await Bridge.call("events");
    if (r) {
      (r.events || []).forEach(emit);
      $("#sbTokens").textContent = `${(r.tokens || 0).toLocaleString()} tokens`;
      $("#sbTimer").innerHTML = UI.icon("timer", "sm") + `<span>${fmtTime(r.elapsed)}</span>`;
      if (r.running !== App.state.running) {
        App.state.running = r.running;
        emit({ type: "running", running: r.running });
      }
    }
    setTimeout(pump, App.state.running ? 100 : 300);
  }
  App.on("status", (e) => {
    const s = e.status || "";
    const kind = /fail|error|blocked/i.test(s) ? "err" : /complete|done/i.test(s) ? "ok" : /stop/i.test(s) ? "" : "warn";
    App.setStatus(s + (e.meta ? " · " + e.meta : ""), kind);
  });
  App.on("workspace", (e) => { Object.assign(App.state, { workspace: e.workspace, workspace_name: e.workspace_name }); renderStatusBar(App.state);
    const c = document.querySelector("#wsChip"); if (c) { c.innerHTML = UI.icon("folder", "sm") + `<span>${UI.esc(e.workspace_name)}</span>`; c.dataset.tip = e.workspace; }
    UI.toast("Workspace: " + e.workspace_name); });
  App.on("agents", (e) => { App.state.agents = e.agents; renderStatusBar(App.state); });
  App.on("running", (e) => { document.documentElement.classList.toggle("is-running", !!e.running); if (!e.running) App.setStatus("Idle"); });

  /* ── wallpaper from Python (pre-blurred bitmap + adaptive dim) ──────────── */
  App.applyBackdrop = async function () {
    const b = await Bridge.call("backdrop", screen.width, screen.height);
    const root = document.documentElement.style;
    if (b && b.data_url) { root.setProperty("--wallpaper", `url(${b.data_url})`); root.setProperty("--wallpaper-dim", b.dim); }
    else root.setProperty("--wallpaper", "none");
  };

  /* ── boot ──────────────────────────────────────────────────────────────── */
  /* index.html loads these files dynamically (cache-busting), so DOMContentLoaded may already have fired by
     the time this runs: boot straight away in that case, or the app would never start. */
  const onReady = (fn) => (document.readyState === "loading" ? document.addEventListener("DOMContentLoaded", fn) : fn());
  const boot = async () => {
    App.hydrateIcons();
    $("#sidebarToggle").innerHTML = UI.icon("panel-left");
    App.views = UI.segmented($("#views"), (v) => App.showView(v));
    $("#sidebarToggle").addEventListener("click", () => $(".app").classList.toggle("sidebar-collapsed"));
    $("#inspectorToggle").addEventListener("click", () => App.toggleInspector());
    /* the title bar behaves like one of Windows: double-click fills the screen, the button shows what it will do */
    $("#toolbar").addEventListener("dblclick", (e) => { if (!e.target.closest("button, .segmented, .tb-account")) Bridge.call("window_action", "maximize"); });
    const winState = () => {
      const full = innerWidth >= screen.availWidth - 4 && innerHeight >= screen.availHeight - 6, b = $('[data-win="maximize"]');
      if (b.dataset.full === String(full)) return;
      b.dataset.full = String(full); b.innerHTML = UI.icon(full ? "copy" : "square", full ? "flip" : ""); b.setAttribute("aria-label", full ? "Restore" : "Maximize");
    };
    addEventListener("resize", winState); winState();
    $$("[data-win]").forEach((b) => b.addEventListener("click", () => Bridge.call("window_action", b.dataset.win)));
    document.addEventListener("keydown", (e) => {
      if (e.ctrlKey && e.key.toLowerCase() === "b") { $(".app").classList.toggle("sidebar-collapsed"); e.preventDefault(); }
      if (e.ctrlKey && e.key.toLowerCase() === "j") { App.toggleInspector(); e.preventDefault(); }
      if (e.ctrlKey && /^[1-6]$/.test(e.key)) { App.showView(["agent", "diff", "visual", "monitor", "editor", "terminal"][+e.key - 1]); e.preventDefault(); }
    });
    placeholder("agent", "sparkles", "Agent", "Built in phase 5");
    placeholder("diff", "git-compare", "Diff", "Built in phase 7");
    placeholder("monitor", "activity", "Model Monitor", "Built in phase 7");
    placeholder("editor", "code-xml", "Editor", "Built in phase 7");
    placeholder("terminal", "square-terminal", "Terminal", "Built in phase 7");
    App.state = Object.assign(App.state, await Bridge.call("init") || {});
    renderStatusBar(App.state);
    App.setStatus("Idle");
    App.applyBackdrop();
    emit({ type: "init", state: App.state });
    Bridge.call("probe_agents");
    pump();
  };
  if (window.TANDEM_LOADING) document.addEventListener("tandem-scripts", boot, { once: true }); else onReady(boot);
})();
