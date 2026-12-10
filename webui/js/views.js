/* Diff, Model Monitor, Editor and Terminal views. */
(function () {
  "use strict";
  const $ = (s, el = document) => el.querySelector(s);
  const view = (n) => $(`.view[data-view="${n}"]`);
  const NAMES = { planner: "Planner", coder: "Coder", reviewer: "Reviewer" };

  /* ══ Diff ═════════════════════════════════════════════════════════════ */
  const D = { list: [], sel: "" };
  function diffShell() {
    view("diff").innerHTML = `<div class="split">
      <div class="pane list-pane mat-thin"><div class="pane-head"><span class="t-headline" style="font:var(--t-headline)">Changes</span>
        <span class="t-caption text-3" id="chSum"></span></div>
        <div class="ch-list" id="chList"></div>
        <div class="pane-foot"><button class="btn" id="rejAll">Reject all</button><button class="btn primary" id="accAll">Accept all</button></div></div>
      <div class="pane diff-pane mat-thin"><div class="pane-head" id="diffHead"></div><div class="diff-body" id="diffBody"></div></div></div>`;
    $("#accAll").onclick = () => decide("*", true);
    $("#rejAll").onclick = () => decide("*", false);
  }
  async function loadChanges() {
    D.list = (await Bridge.call("changes")) || [];
    const pend = D.list.filter((c) => c.status === "pending").length;
    $("#chSum").textContent = D.list.length ? `${D.list.length} file${D.list.length === 1 ? "" : "s"} · ${pend} pending` : "";
    $("#accAll").disabled = $("#rejAll").disabled = !pend;
    $("#chList").innerHTML = D.list.length ? D.list.map((c) => `<button class="ch-row ${c.path === D.sel ? "sel" : ""}" data-p="${UI.esc(c.path)}">
        <span class="nm">${UI.esc(c.path)}</span>${c.new ? `<span class="badge ok">new</span>` : ""}
        <span class="t-caption add">+${c.added}</span><span class="t-caption del">−${c.removed}</span>
        ${c.status !== "pending" ? `<span class="badge ${c.status === "accepted" ? "ok" : "warn"}">${c.status}</span>` : ""}</button>`).join("")
      : `<div class="t-callout text-3 pad">The agent hasn't changed any files yet.</div>`;
    $("#chList").querySelectorAll(".ch-row").forEach((b) => (b.onclick = () => showDiff(b.dataset.p)));
    if (!D.sel && D.list.length) showDiff(D.list[0].path);
    else if (D.sel) showDiff(D.sel, true);
    else { $("#diffHead").innerHTML = ""; $("#diffBody").innerHTML = `<div class="view-hint">${UI.icon("git-compare")}<span>Changes appear here as the agent writes files</span></div>`; }
  }
  async function showDiff(path, keepScroll) {
    D.sel = path;
    $("#chList").querySelectorAll(".ch-row").forEach((b) => b.classList.toggle("sel", b.dataset.p === path));
    const d = await Bridge.call("diff", path);
    if (!d || !d.ok) return;
    $("#diffHead").innerHTML = `<span class="t-body-strong mono">${UI.esc(d.path)}</span><span class="t-caption add">+${d.added}</span><span class="t-caption del">−${d.removed}</span>
      <span class="sp"></span>${d.status === "pending" ? `<button class="btn" data-a="0">Reject</button><button class="btn primary" data-a="1">Accept</button>`
      : `<span class="badge ${d.status === "accepted" ? "ok" : "warn"}">${d.status}</span>`}`;
    $("#diffHead").querySelectorAll("[data-a]").forEach((b) => (b.onclick = () => decide(path, b.dataset.a === "1")));
    const body = $("#diffBody"), top = body.scrollTop;
    body.innerHTML = `<table class="diff">${d.rows.map((r) => r.k === "hunk"
      ? `<tr class="hunk"><td colspan="3">${UI.esc(r.t)}</td></tr>`
      : `<tr class="${r.k}"><td class="ln">${r.o ?? ""}</td><td class="ln">${r.n ?? ""}</td><td class="code">${r.k === "add" ? "+" : r.k === "del" ? "−" : " "} ${UI.esc(r.t)}</td></tr>`).join("")}</table>`;
    if (keepScroll) body.scrollTop = top;
  }
  async function decide(path, accept) {
    const r = await Bridge.call("decide_change", path, accept);
    if (r && r.ok === false) { UI.toast(r.error, "err"); return; }
    UI.toast(accept ? "Kept" : "Restored the original", accept ? "ok" : "");
    loadChanges();
  }

  /* ══ Model Monitor ═══════════════════════════════════════════════════ */
  const M = { calls: {}, state: {}, tokens: {} };
  function monShell() {
    view("monitor").innerHTML = `<div class="mon-cols">${["planner", "coder", "reviewer"].map((r) => `
      <div class="pane mon-col mat-thin" data-role="${r}"><div class="pane-head"><span class="dot ${r}"></span>
        <span class="t-headline" style="font:var(--t-headline)">${NAMES[r]}</span><span class="badge mon-state" id="st-${r}">idle</span>
        <span class="sp"></span><span class="t-caption text-3" id="tk-${r}">0 tokens</span></div>
        <div class="mon-feed" id="feed-${r}"><div class="view-hint">${UI.icon("activity")}<span>Waiting for ${NAMES[r]}</span></div></div></div>`).join("")}</div>`;
  }
  const short = (s, n = 140) => { s = String(s ?? ""); return s.length > n ? s.slice(0, n) + "…" : s; };
  function monAdd(role, html, cls = "") {
    const feed = $("#feed-" + role); if (!feed) return null;
    const hint = feed.querySelector(".view-hint"); if (hint) hint.remove();
    const stick = feed.scrollHeight - feed.scrollTop - feed.clientHeight < 60;
    const el = document.createElement("div"); el.className = "mon-ev " + cls; el.innerHTML = html; feed.appendChild(el);
    while (feed.children.length > 300) feed.firstChild.remove();
    if (stick) feed.scrollTop = feed.scrollHeight;
    return el;
  }
  const roles = (r) => (r ? [r] : ["planner", "coder", "reviewer"]).filter((x) => NAMES[x]);
  function monEvent(e) {
    const t = e.type;
    if (t === "chunk") {
      const c = M.calls[e.call_id]; if (!c) return;
      c.out.textContent += e.text || ""; if (e.thinking) c.think.textContent += e.thinking;
      if (e.thinking) c.think.parentElement.hidden = false;
      const f = $("#feed-" + e.role); if (f && f.scrollHeight - f.scrollTop - f.clientHeight < 80) f.scrollTop = f.scrollHeight;
      return;
    }
    if (t === "state") return;
    if (t === "step") { roles(e.role).forEach((r) => monAdd(r, `${UI.icon("flag", "sm")}<span>${UI.esc(e.step || e.step_id)}</span>`, "mon-step")); return; }
    if (t === "call_start") {
      const el = monAdd(e.role, `<div class="mon-h">${e.agent === "claude_code" ? SRC.cli : ""}${UI.icon("arrow-up-right", "sm")}<span class="t-body-strong">${UI.esc(e.model)}</span>
        <span class="t-caption text-3">~${(e.tokens_est || 0).toLocaleString()} tokens in${e.attempt > 1 ? ` · attempt ${e.attempt}` : ""}${e.fallback ? " · fallback" : ""}</span></div>
        <details><summary class="t-caption text-3">Prompt</summary><pre>${UI.esc(e.prompt)}</pre></details>
        <details hidden><summary class="t-caption text-3">Thinking</summary><pre class="think"></pre></details>
        <pre class="out"></pre><div class="mon-end t-caption text-3"><span class="spinner"></span> Streaming…</div>`, "mon-call");
      if (el) M.calls[e.call_id] = { el, out: el.querySelector(".out"), think: el.querySelector(".think") };
      return;
    }
    if (t === "call_end") {
      const c = M.calls[e.call_id];
      const meta = `${e.ok ? "" : "Failed · "}${(e.tokens_in || 0).toLocaleString()} in · ${(e.tokens_out || 0).toLocaleString()} out${e.counted === false ? " (relayed by the CLI; counted once from the upstream)" : ""} · ${((e.total_ms || 0) / 1000).toFixed(1)} s${e.ttft_ms ? ` · first token ${(e.ttft_ms / 1000).toFixed(1)} s` : ""}`;
      if (c) {
        if (!c.out.textContent && e.text) c.out.textContent = e.text;
        c.el.querySelector(".mon-end").innerHTML = `${UI.icon(e.ok ? "check" : "x", "sm")}<span>${UI.esc(meta)}</span>${e.error ? `<span class="err-text">${UI.esc(short(e.error, 300))}</span>` : ""}`;
        c.el.classList.add(e.ok ? "ok" : "fail"); delete M.calls[e.call_id];
      } else monAdd(e.role, `<div class="mon-h">${UI.icon(e.ok ? "check" : "x", "sm")}<span>${UI.esc(meta)}</span></div>`);
      return;
    }
    const line = {
      tool_call: () => `${e.source === "claude_code" ? SRC.cli : ""}${UI.icon(e.ok ? (TOOL_ICON[e.kind] || "wrench") : "x", "sm")}<span class="mono">${UI.esc(e.name)}</span><span class="text-3">${UI.esc(short(typeof e.args === "string" ? e.args : JSON.stringify(e.args), 90))} · ${e.duration_ms} ms</span>`,
      parse: () => `${UI.icon("scan-text", "sm")}<span>Parsed as ${UI.esc(e.outcome)}${e.path ? " · " + UI.esc(e.path) : ""}</span>`,
      guard: () => `${UI.icon("shield-alert", "sm")}<span>Blocked (${UI.esc(e.kind)}) ${UI.esc(e.path)}: ${UI.esc(short(e.reason))}</span>`,
      retry: () => `${UI.icon("rotate-ccw", "sm")}<span>Retry ${e.attempt}/${e.of} in ${e.delay} s · ${UI.esc(short(e.message))}</span>`,
      error: () => `${UI.icon("circle-alert", "sm")}<span class="err-text">${UI.esc(short(e.message, 300))}</span>`,
      fallback: () => `${UI.icon("shuffle", "sm")}<span>Fell back from ${UI.esc(e.frm)} to ${UI.esc(e.to)}</span>`,
      handoff: () => `${UI.icon("arrow-right-left", "sm")}<span>${UI.esc(NAMES[e.frm] || e.frm)} → ${UI.esc(NAMES[e.to] || e.to)}: ${UI.esc(e.handoff_title)}</span>`,
      escalation: () => `${UI.icon("triangle-alert", "sm")}<span>Escalated to ${UI.esc(NAMES[e.to] || e.to)}: ${UI.esc(short(e.reason))}</span>`,
      /* Local Coding Engine: Claude Code CLI / proxy / upstream, each labelled with its source */
      tool_start: () => e.source === "claude_code" ? `${SRC.cli}${UI.icon(TOOL_ICON[e.kind] || "wrench", "sm")}<span class="mono">${UI.esc(e.name)}</span><span class="text-3">${UI.esc(short(toolWhat(e.args), 110))}</span>` : "",
      cc_session: () => e.phase === "started"
        ? `${SRC.cli}${UI.icon("terminal", "sm")}<span>Session ${UI.esc(String(e.session_id).slice(0, 8))} started · ${UI.esc(e.model)} · Claude Code ${UI.esc(e.version)} · ${(e.tools || []).length} tools · ${UI.esc(e.permission_mode)} permissions</span>`
        : `${SRC.cli}${UI.icon(e.verdict === "completed" ? "circle-check" : e.verdict === "failed" ? "circle-x" : "circle-alert", "sm")}<span class="${e.verdict === "failed" ? "err-text" : ""}">Task ${UI.esc(String(e.verdict).replace(/_/g, " "))} · ${(e.files && e.files.created || []).length} created, ${(e.files && e.files.modified || []).length} modified · ${UI.esc(short([...(e.reasons || []), ...(e.issues || [])].join("; "), 260))}</span>`,
      cc_result: () => `${SRC.cli}${UI.icon(e.is_error ? "circle-x" : "flag", "sm")}<span class="${e.is_error ? "err-text" : ""}">CLI finished: ${UI.esc(e.subtype)} · ${e.num_turns ?? "?"} turns · ${((e.duration_ms || 0) / 1000).toFixed(1)} s (model ${((e.duration_api_ms || 0) / 1000).toFixed(1)} s)${e.errors && e.errors.length ? " · " + UI.esc(short(e.errors.join("; "), 200)) : ""}</span>`,
      cc_permission: () => `${SRC.cli}${UI.icon(e.decision === "deny" ? "shield-x" : e.decision === "ask" ? "shield-question" : "shield-check", "sm")}<span class="${e.decision === "deny" ? "err-text" : ""}">${UI.esc(e.tool)}: ${UI.esc(e.decision)}${e.reason ? " · " + UI.esc(short(e.reason, 200)) : ""}</span>`,
      cc_stderr: () => `${SRC.cli}${UI.icon("message-square-warning", "sm")}<span class="text-3 mono">${UI.esc(short(e.text, 240))}</span>`,
      cc_malformed: () => `${SRC.cli}${UI.icon("file-warning", "sm")}<span class="err-text">Unreadable CLI event skipped: ${UI.esc(short(e.error, 160))}</span>`,
      cc_note: () => `${SRC.cli}${UI.icon("info", "sm")}<span>${UI.esc(e.text)}</span>`,
      proxy_request: () => e.phase === "start"
        ? `${SRC.proxy}${UI.icon("arrow-right-left", "sm")}<span>Request → ${UI.esc(e.provider)} · ${UI.esc(e.upstream_model)} · ${e.n_messages} messages, ${e.n_tools} tools${e.stream ? " · streaming" : ""}</span>`
        : `${SRC.proxy}${UI.icon(e.status === "ok" ? "check" : "x", "sm")}<span class="${e.status === "error" ? "err-text" : ""}">${UI.esc(e.status)}${e.http_status ? " (HTTP " + e.http_status + ")" : ""} · ${((e.duration_ms || 0) / 1000).toFixed(1)} s${e.ttft_ms != null ? ` · first token ${(e.ttft_ms / 1000).toFixed(1)} s` : ""}${(e.tool_calls || []).length ? " · tool calls: " + UI.esc(e.tool_calls.join(", ")) : ""}${e.error ? " · " + UI.esc(short(e.error, 220)) : ""}</span>`,
      upstream_usage: () => `${SRC.upstream}${UI.icon("cpu", "sm")}<span>${UI.esc(e.model)} · ${e.input_tokens != null ? `${(e.input_tokens || 0).toLocaleString()} in · ${(e.output_tokens || 0).toLocaleString()} out` : "tokens not reported by the server"}${e.reasoning_chars ? ` · ${e.reasoning_chars.toLocaleString()} chars of reasoning` : ""}</span>`,
      validation: () => `${UI.icon(e.ok ? "test-tube" : "test-tube-diagonal", "sm")}<span class="${e.ok ? "" : "err-text"}">Tandem ran ${UI.esc(e.check)}: ${e.ok ? "passed" : "failed"}</span>`,
    }[t];
    if (line) { const html = line(); if (html) roles(e.role).forEach((r) => monAdd(r, html, "mon-line " + t)); }
  }
  const SRC = { cli: `<span class="badge src-cli" title="Claude Code CLI event">CLI</span>`,
                proxy: `<span class="badge src-proxy" title="Tandem proxy (127.0.0.1:8082)">Proxy</span>`,
                upstream: `<span class="badge src-up" title="Reported by the model server">Upstream</span>` };
  const TOOL_ICON = { file_read: "file-text", file_write: "file-plus", file_edit: "file-pen", search: "search", command: "square-terminal", task: "list-checks" };
  const toolWhat = (a) => { a = a || {}; return a.file_path || a.notebook_path || a.command || a.pattern || a.path || a.description || JSON.stringify(a); };
  async function pollMonitor() {
    const r = await Bridge.call("monitor");
    if (r) {
      (r.events || []).forEach((e) => {
        try { monEvent(e); } catch (err) { console.error(err); }
        // the Agent view shows live model calls (cloud Planner, vision checks) on its status card
        if (/^(call_start|chunk|call_end|retry|error|fallback)$/.test(e.type)) App.emit({ ...e, type: "model_call", kind: e.type });
      });
      Object.entries(r.state || {}).forEach(([k, v]) => { const el = $("#st-" + k); if (el) { el.textContent = v; el.className = "badge mon-state " + (v === "idle" ? "" : "ok"); } });
      Object.entries(r.tokens || {}).forEach(([k, v]) => { const el = $("#tk-" + k); if (el) el.textContent = `${v.toLocaleString()} tokens`; });
    }
    setTimeout(pollMonitor, App.state.running ? 250 : 1000);
  }

  /* ══ Editor ══════════════════════════════════════════════════════════ */
  const E = { path: "", saved: "", dirty: false };
  function edShell() {
    view("editor").innerHTML = `<div class="pane editor-pane mat-thin"><div class="pane-head" id="edHead"><span class="t-callout text-3">No file open</span></div>
      <div class="editor-body"><pre class="gutter" id="edGutter" aria-hidden="true"></pre>
      <textarea id="edText" spellcheck="false" wrap="off" aria-label="File contents" disabled></textarea></div></div>`;
    const ta = $("#edText");
    ta.addEventListener("input", () => { setDirty(ta.value !== E.saved); gutter(); });
    ta.addEventListener("scroll", () => ($("#edGutter").scrollTop = ta.scrollTop));
    ta.addEventListener("keydown", (e) => {
      if (e.key === "Tab") { e.preventDefault(); document.execCommand("insertText", false, "  "); }
      if (e.ctrlKey && e.key.toLowerCase() === "s") { e.preventDefault(); save(); }
    });
  }
  function gutter() { const n = $("#edText").value.split("\n").length; $("#edGutter").textContent = Array.from({ length: n }, (_, i) => i + 1).join("\n"); }
  function head() {
    $("#edHead").innerHTML = `${UI.icon("file-code", "sm")}<span class="t-body-strong mono">${UI.esc(E.path)}</span>${E.dirty ? `<span class="dot warn" data-tip="Unsaved changes"></span>` : ""}
      <span class="sp"></span><span class="t-caption text-3">Ctrl+S to save</span><button class="btn ${E.dirty ? "primary" : ""}" id="edSave" ${E.dirty ? "" : "disabled"}>Save</button>`;
    $("#edSave").onclick = save;
  }
  function setDirty(v) { if (E.dirty !== v) { E.dirty = v; head(); } }
  App.openFile = async function (path, quiet) {
    if (E.dirty && path !== E.path && !confirm(`Discard unsaved changes to ${E.path}?`)) return;
    const r = await Bridge.call("read_file", path);
    if (!r || !r.ok) { UI.toast((r && r.error) || "Could not open the file", "err"); return; }
    Object.assign(E, { path, saved: r.text, dirty: false });
    const ta = $("#edText"); ta.disabled = false; ta.value = r.text; gutter(); head();
    if (!quiet) App.showView("editor");
    (App.handlers.file_selected || []).forEach((f) => f({ path }));
  };
  async function save() {
    if (!E.path || !E.dirty) return;
    const text = $("#edText").value, r = await Bridge.call("save_file", E.path, text);
    if (r && r.ok) { E.saved = text; setDirty(false); UI.toast("Saved", "ok"); } else UI.toast((r && r.error) || "Save failed", "err");
  }

  /* ══ Terminal ════════════════════════════════════════════════════════ */
  const T = { filter: "all", hist: [], hi: 0 };
  function termShell() {
    view("terminal").innerHTML = `<div class="pane term-pane mat-thin"><div class="pane-head">
        <nav class="segmented sm" id="termFilter"><button data-value="all" aria-selected="true">All</button><button data-value="agent">Agent</button><button data-value="shell">Shell</button></nav>
        <span class="sp"></span><button class="btn icon-btn" id="termClear" data-tip="Clear" aria-label="Clear">${UI.icon("trash-2", "sm")}</button></div>
      <div class="term-out" id="termOut" data-filter="all"></div>
      <div class="term-in"><span class="mono text-3">›</span><input id="termIn" class="mono" placeholder="Run a command in the workspace…" spellcheck="false" aria-label="Command">
        <button class="btn" id="termStop" hidden>Stop</button></div></div>`;
    UI.segmented($("#termFilter"), (v) => ($("#termOut").dataset.filter = v));
    $("#termClear").onclick = () => ($("#termOut").innerHTML = "");
    $("#termStop").onclick = () => Bridge.call("terminal_stop");
    $("#termIn").addEventListener("keydown", async (e) => {
      const inp = e.target;
      if (e.key === "ArrowUp" && T.hist.length) { T.hi = Math.max(0, T.hi - 1); inp.value = T.hist[T.hi]; e.preventDefault(); }
      if (e.key === "ArrowDown" && T.hist.length) { T.hi = Math.min(T.hist.length, T.hi + 1); inp.value = T.hist[T.hi] || ""; e.preventDefault(); }
      if (e.key !== "Enter" || !inp.value.trim()) return;
      const cmd = inp.value.trim(); T.hist.push(cmd); T.hi = T.hist.length; inp.value = "";
      termLine(`› ${cmd}`, "shell cmd");
      const r = await Bridge.call("terminal_run", cmd);
      if (r && r.ok) $("#termStop").hidden = false; else termLine((r && r.error) || "Could not run", "shell err");
    });
  }
  function termLine(text, cls, ts) {
    const out = $("#termOut"); if (!out) return;
    const stick = out.scrollHeight - out.scrollTop - out.clientHeight < 40;
    const d = document.createElement("div"); d.className = "tl " + cls;
    d.innerHTML = (ts ? `<span class="ts">${UI.esc(ts)}</span>` : "") + `<span>${UI.esc(text)}</span>`;
    out.appendChild(d);
    while (out.children.length > 4000) out.firstChild.remove();
    if (stick) out.scrollTop = out.scrollHeight;
  }

  /* ── wiring ───────────────────────────────────────────────────────── */
  App.on("init", () => { diffShell(); monShell(); edShell(); termShell(); loadChanges(); pollMonitor(); });
  let chT = 0;
  App.on("change", () => { clearTimeout(chT); chT = setTimeout(loadChanges, 300); });
  App.on("files_changed", () => { clearTimeout(chT); chT = setTimeout(loadChanges, 300); if (E.path && !E.dirty) App.openFile(E.path, true); });
  App.on("diff", (e) => { /* keep the newest change selected while the agent writes */ D.sel = ""; });
  App.on("log", (e) => termLine(e.text, "agent " + (e.tag || ""), e.ts));
  App.on("term", (e) => termLine(e.text, "shell " + (e.kind || "")));
  App.on("term_done", (e) => { termLine(`exit ${e.code}`, "shell meta"); const s = $("#termStop"); if (s) s.hidden = true; });
})();
