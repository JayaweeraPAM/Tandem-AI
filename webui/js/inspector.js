/* Inspector (right panel): the live plan checklist and the workspace file tree.
   Files the agent changed carry an orange dot; clicking a file opens it in the Editor. */
(function () {
  "use strict";
  const $ = (s, el = document) => el.querySelector(s);
  const S = { plan: null, cur: 0, files: [], changed: new Set(), collapsed: new Set(), sel: "" };

  function shell() {
    $("#inspector").innerHTML = `
      <div class="sb-section insp-plan"><div class="sb-title insp-title">Plan<span class="t-caption text-3" id="planCount"></span></div>
        <div class="group plan-check" id="planCheck"></div></div>
      <div class="sb-section insp-files"><div class="sb-title insp-title">Files
          <button class="btn icon-btn sm-btn" id="filesRefresh" data-tip="Refresh" aria-label="Refresh files">${UI.icon("refresh-cw", "sm")}</button></div>
        <div class="tree" id="tree" role="tree"></div></div>`;
    $("#filesRefresh").addEventListener("click", loadFiles);
    renderPlan();
  }

  /* ── plan checklist ───────────────────────────────────────────────────── */
  function renderPlan() {
    const el = $("#planCheck");
    const steps = (S.plan && S.plan.steps) || [];
    if (!steps.length) { el.innerHTML = `<div class="row-item t-callout text-3">No plan yet</div>`; $("#planCount").textContent = ""; return; }
    const done = steps.filter((s, i) => s.status === "done" || s.status === "completed" || i < S.cur - 1).length;
    $("#planCount").textContent = `${done} of ${steps.length}`;
    el.innerHTML = steps.map((s, i) => {
      const st = s.status === "failed" ? "fail" : (s.status === "done" || s.status === "completed" || i < S.cur - 1) ? "done"
        : i === S.cur - 1 && App.state.running ? "live" : "";
      const mark = st === "done" ? UI.icon("check", "sm") : st === "fail" ? UI.icon("x", "sm") : st === "live" ? `<span class="spinner"></span>` : "";
      return `<div class="row-item check ${st}" data-tip="${UI.esc(s.instruction || "")}"><span class="check-box">${mark}</span>
        <span class="label t-callout">${UI.esc(s.title)}</span></div>`;
    }).join("");
  }

  /* ── file tree ────────────────────────────────────────────────────────── */
  let loadTimer = 0;
  function loadFilesSoon() { clearTimeout(loadTimer); loadTimer = setTimeout(loadFiles, 250); }
  async function loadFiles() {
    S.files = (await Bridge.call("files")) || [];
    const ch = (await Bridge.call("changes")) || [];
    S.changed = new Set(ch.filter((c) => c.status === "pending").map((c) => c.path));
    renderTree();
  }
  const ICON = (p) => /\.(html?)$/.test(p) ? "file-code" : /\.(css|scss)$/.test(p) ? "palette" : /\.(js|ts|py|jsx|tsx)$/.test(p) ? "file-code"
    : /\.(png|jpe?g|svg|webp|gif)$/.test(p) ? "image" : /\.(md|txt)$/.test(p) ? "file-text" : "file";
  function renderTree() {
    const tree = $("#tree");
    if (!S.files.length) { tree.innerHTML = `<div class="row-item t-callout text-3">Empty folder</div>`; return; }
    const hidden = (p) => [...S.collapsed].some((d) => p.startsWith(d + "/"));
    tree.innerHTML = S.files.filter((f) => !hidden(f.path)).map((f) => {
      const depth = f.path.split("/").length - 1, name = f.path.split("/").pop();
      const open = !S.collapsed.has(f.path);
      return `<button class="tree-row ${f.dir ? "dir" : ""} ${S.sel === f.path ? "sel" : ""}" role="treeitem" data-p="${UI.esc(f.path)}" data-dir="${f.dir ? 1 : ""}"
        style="padding-left:${8 + depth * 14}px">${f.dir ? UI.icon(open ? "chevron-down" : "chevron-right", "sm") + UI.icon("folder", "sm")
        : `<span class="tw"></span>${UI.icon(ICON(name), "sm")}`}<span class="nm">${UI.esc(name)}</span>${S.changed.has(f.path) ? `<span class="dot warn" data-tip="Changed by the agent"></span>` : ""}</button>`;
    }).join("");
    tree.querySelectorAll(".tree-row").forEach((b) => b.addEventListener("click", () => {
      const p = b.dataset.p;
      if (b.dataset.dir) { S.collapsed.has(p) ? S.collapsed.delete(p) : S.collapsed.add(p); renderTree(); return; }
      S.sel = p; renderTree();
      App.openFile(p);
    }));
  }

  App.on("init", () => { shell(); loadFiles(); });
  App.on("plan", (e) => { if (e.plan && e.plan.steps) { S.plan = e.plan; if (e.review !== false || !S.cur) S.cur = 0; renderPlan(); } });
  App.on("goal", () => { S.plan = null; S.cur = 0; renderPlan(); });
  App.on("step", (e) => { S.cur = e.index || S.cur; renderPlan(); });
  App.on("running", () => renderPlan());
  App.on("files_changed", loadFilesSoon);
  App.on("change", loadFilesSoon);
  App.on("file_selected", (e) => { S.sel = e.path; renderTree(); });
})();
