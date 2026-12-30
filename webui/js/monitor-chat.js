/* Model Monitor as a conversation: what each model was asked, what it answered, and what it did.
   Planner and Reviewer answer in JSON; MonChat.reply() turns that into steps, issues and sections (also while it is
   still streaming or was cut off). Everything is escaped before it reaches innerHTML. */
(function () {
  "use strict";
  const esc = UI.esc, icon = UI.icon;
  const NAMES = { planner: "Planner", coder: "Coder", reviewer: "Reviewer" };
  const FACE = { planner: "list-checks", coder: "code-xml", reviewer: "shield-check" };
  const short = (s, n = 140) => { s = String(s ?? ""); return s.length > n ? s.slice(0, n) + "…" : s; };
  const secs = (ms) => { const s = (ms || 0) / 1000; return s < 10 ? `${s.toFixed(1)} s` : s < 60 ? `${Math.round(s)} s` : `${Math.floor(s / 60)} min ${Math.round(s % 60)} s`; };
  const num = (n) => (n || 0).toLocaleString();
  const words = (k) => { k = String(k).replace(/([a-z])([A-Z])/g, "$1 $2").replace(/[_-]+/g, " ").trim(); return k.charAt(0).toUpperCase() + k.slice(1); };
  const isObj = (v) => v && typeof v === "object" && !Array.isArray(v);

  /* ── JSON that may be unfinished ───────────────────────────────────────────────────── */
  /** The value, or undefined when the text is not JSON. A half-written reply gives what is complete so far. */
  function parse(text) {
    let t = String(text || "").replace(/\n\.\.\. \[truncated in view\]$/, "").trim().replace(/^```(?:json)?\s*/i, "").replace(/\s*```$/, "");
    if (!/^[{[]/.test(t)) return undefined;
    try { return JSON.parse(t); } catch (e) { /* unfinished: repair below */ }
    if (!/^(?:\{\s*(?:"|$)|\[\s*(?:[{["\d]|$))/.test(t)) return undefined;
    const stack = [], cuts = [];                        // places where the text can end, with what is open there
    let str = false;
    for (let i = 0; i < t.length; i++) {
      const c = t[i];
      if (str) { if (c === "\\") i++; else if (c === '"') { str = false; cuts.push([i + 1, stack.join("")]); } continue; }
      if (c === '"') str = true;
      else if (c === "{" || c === "[") { stack.push(c === "{" ? "}" : "]"); cuts.push([i + 1, stack.join("")]); }
      else if (c === "}" || c === "]") { stack.pop(); cuts.push([i + 1, stack.join("")]); if (!stack.length) break; }
      else if (c === ",") cuts.push([i, stack.join("")]);
      if (cuts.length > 60) cuts.splice(0, 30);
    }
    const close = (s) => s.split("").reverse().join("");
    if (str) { try { return JSON.parse(t.replace(/\\(?:u[0-9a-f]{0,3})?$/i, "") + '"' + close(stack.join(""))); } catch (e) { /* the open string is a key */ } }
    for (let i = cuts.length - 1, n = 0; i >= 0 && n < 12; i--, n++) {
      try { return JSON.parse(t.slice(0, cuts[i][0]) + close(cuts[i][1])); } catch (e) { /* one place further back */ }
    }
    return undefined;
  }

  /* ── values as readable blocks ─────────────────────────────────────────────────────── */
  const chip = (s) => `<span class="mch-chip">${esc(s)}</span>`;
  const file = (s) => `<span class="mch-chip mono">${icon("file-code", "sm")}${esc(s)}</span>`;
  const section = (title, body, count = "", open = false) => body ? `<details class="mch-sec" ${open ? "open" : ""}><summary>${icon("chevron-right", "sm")}<span>${esc(title)}</span>${count !== "" ? `<i>${count}</i>` : ""}</summary><div class="mch-sec-b">${body}</div></details>` : "";
  function scalar(v) {
    if (v === true) return "Yes"; if (v === false) return "No"; if (v == null || v === "") return "–";
    const s = String(v);
    if (/^#[0-9a-f]{3,8}$/i.test(s)) return `<span class="mch-sw"><i style="background:${s}"></i>${esc(s)}</span>`;
    return s.includes("\n") || /`|\*\*/.test(s) ? UI.md(s) : esc(s);
  }
  function value(v, depth = 0) {
    if (Array.isArray(v)) {
      if (!v.length) return `<span class="text-3">None</span>`;
      if (v.every((x) => !x || typeof x !== "object")) {
        return v.every((x) => String(x).length <= 34) ? `<div class="mch-chips">${v.map((x) => chip(x)).join("")}</div>` : `<ul class="mch-list">${v.map((x) => `<li>${scalar(x)}</li>`).join("")}</ul>`;
      }
      return `<div class="mch-stack">${v.map((x) => isObj(x) ? card(x, depth) : `<div>${value(x, depth + 1)}</div>`).join("")}</div>`;
    }
    return isObj(v) ? fields(v, depth) : scalar(v);
  }
  function fields(o, depth) {
    return `<dl class="mch-dl">${Object.entries(o).map(([k, v]) => {
      const nested = v && typeof v === "object" && Object.keys(v).length;
      if (nested && depth >= 1) return `<div class="wide">${section(words(k), value(v, depth + 1), Object.keys(v).length)}</div>`;
      return `<div class="${nested || String(v).length > 60 ? "wide" : ""}"><dt>${esc(words(k))}</dt><dd>${value(v, depth + 1)}</dd></div>`;
    }).join("")}</dl>`;
  }
  function card(o, depth) {
    const tk = ["title", "heading", "name", "question", "label", "path", "file", "id"].find((k) => typeof o[k] === "string" && o[k]);
    const rest = Object.fromEntries(Object.entries(o).filter(([k]) => k !== tk));
    return `<div class="mch-item">${tk ? `<b class="${tk === "path" || tk === "file" ? "mono" : ""}">${esc(o[tk])}</b>` : ""}${Object.keys(rest).length ? fields(rest, depth + 1) : ""}</div>`;
  }

  const SECTION = { design_brief: "Design", image_needs: "Photos", content: "Page text", sections: "Page sections", file_map: "Files and links", ui_brief: "What the user needs", checks: "Checks" };
  function plan(d) {
    const steps = d.steps.filter(isObj);
    const files = new Set(steps.flatMap((s) => (Array.isArray(s.files) ? s.files : [])));
    return `<div class="mch-title">${icon("list-checks", "sm")}<b>Build plan</b><span class="mch-chip">${steps.length} step${steps.length === 1 ? "" : "s"}</span>
        ${files.size ? `<span class="mch-chip">${files.size} files</span>` : ""}${d.complexity ? `<span class="mch-chip">${esc(words(d.complexity))} complexity</span>` : ""}</div>
      ${d.reasoning ? `<p class="mch-lead">${esc(d.reasoning)}</p>` : ""}
      <ol class="mch-steps">${steps.map((s, i) => {
        const fs = Array.isArray(s.files) ? s.files.map(String) : [], more = Object.fromEntries(Object.entries(s).filter(([k, v]) => !["id", "title", "files", "instruction"].includes(k) && v != null && v !== "" && !(typeof v === "object" && !Object.keys(v).length)));
        const body = (s.instruction ? `<div class="mch-md">${UI.md(String(s.instruction))}</div>` : "") + (Object.keys(more).length ? fields(more, 1) : "");
        return `<li><span class="n">${i + 1}</span><div><b>${esc(s.title || s.id || "Step")}</b>
          ${fs.length ? `<div class="mch-chips">${fs.slice(0, 4).map(file).join("")}${fs.length > 4 ? `<span class="mch-chip" title="${esc(fs.slice(4).join("\n"))}">+${fs.length - 4} more</span>` : ""}</div>` : ""}
          ${section("Instructions", body)}</div></li>`; }).join("")}</ol>
      ${Object.entries(d).filter(([k, v]) => !["steps", "reasoning", "complexity"].includes(k) && v && (typeof v !== "object" || Object.keys(v).length)).map(([k, v]) => section(SECTION[k] || words(k), value(v), Array.isArray(v) ? v.length : "")).join("")}`;
  }
  const FEW = 6;
  const more = (title, items) => items.length ? section(title, `<div class="mch-stack">${items.join("")}</div>`, items.length) : "";
  function review(d, all, live) {
    const none = (p) => isObj(p) && /^no (change|action)s?( (is |are )?(needed|required|necessary))?[.\s]*$/i.test(String(p.fix || "").trim());   // the reviewer looked and found nothing wrong
    const list = all.filter((p) => !none(p)), fine = all.filter(none);
    const rest = Object.entries(d).filter(([k, v]) => !["problems", "issues", "findings"].includes(k) && typeof v !== "boolean" && v != null && v !== "");
    const head = list.length ? `${icon("circle-alert", "sm")}<b>${list.length} thing${list.length === 1 ? "" : "s"} to fix</b>`
      : live ? `${icon("search", "sm")}<b>Reviewing</b>` : d.ok === false ? `${icon("circle-alert", "sm")}<b>Not approved</b>` : `${icon("circle-check", "sm")}<b>Looks good, nothing to fix</b>`;
    return `<div class="mch-title ${list.length || d.ok === false ? "warn" : live ? "" : "good"}">${head}</div>
      ${((cards) => (cards.length ? `<div class="mch-stack">${cards.slice(0, FEW).join("")}</div>` : "") + more("Show the rest", cards.slice(FEW)) + more("Checked, no change needed", fine.map(issue)))(list.map(issue))}
      ${rest.length ? fields(Object.fromEntries(rest), 0) : ""}`;
  }
  function issue(p) {
        if (!isObj(p)) return `<div class="mch-issue"><p>${scalar(p)}</p></div>`;
        const what = p.problem || p.issue || p.message || p.description || p.title || "", where = p.file || p.path || "";
        const extra = Object.fromEntries(Object.entries(p).filter(([k, v]) => !["file", "path", "line", "quote", "fix", "severity"].includes(k) && v !== what && v !== "" && v != null));
        return `<div class="mch-issue">${where || p.severity ? `<div class="mch-chips">${where ? file(where + (p.line ? ":" + p.line : "")) : ""}${p.severity ? chip(words(p.severity)) : ""}</div>` : ""}
          <p>${esc(what)}</p>${p.quote ? `<pre class="mch-code">${esc(p.quote)}</pre>` : ""}
          ${p.fix ? `<p class="mch-fix">${icon("wrench", "sm")}<span>${esc(typeof p.fix === "string" ? p.fix : JSON.stringify(p.fix))}</span></p>` : ""}${Object.keys(extra).length ? fields(extra, 1) : ""}</div>`;
  }
  /** {html, json}: a reply as HTML; json says that the original looks different (the Raw button). */
  function reply(text, live) {
    const d = parse(text);
    if (d === undefined) return { html: `<div class="stream-text mch-md">${UI.md(text)}</div>`, json: false };
    if (live && isObj(d) && !Object.keys(d).length) return { html: "", json: true };
    if (isObj(d) && Array.isArray(d.steps) && (d.steps.some(isObj) || live)) return { html: plan(d), json: true };
    const list = isObj(d) && [d.problems, d.issues, d.findings].find(Array.isArray);
    if (list) return { html: review(d, list, live), json: true };
    return { html: isObj(d) && Object.keys(d).length === 1 && isObj(Object.values(d)[0]) ? `<div class="mch-title"><b>${esc(SECTION[Object.keys(d)[0]] || words(Object.keys(d)[0]))}</b></div>${value(Object.values(d)[0])}` : value(d), json: true };
  }

  /* ── what a tool did, in words ─────────────────────────────────────────────────────── */
  const VERB = { file_read: ["Read", "Reading", "file-text"], file_write: ["Wrote", "Writing", "file-plus"], file_edit: ["Edited", "Editing", "file-pen"], search: ["Searched", "Searching", "search"],
    command: ["Ran", "Running", "square-terminal"], task: ["Updated the task list", "Updating the task list", "list-checks"] };
  const KIND = { Read: "file_read", read_file: "file_read", Write: "file_write", write_file: "file_write", Edit: "file_edit", edit_file: "file_edit", replace_in_file: "file_edit", Glob: "search", Grep: "search", Bash: "command", run_command: "command", TodoWrite: "task" };
  function rel(p) {
    const w = String((window.App && App.state.workspace) || "").replace(/\\/g, "/").replace(/\/$/, ""); p = String(p).replace(/\\/g, "/");
    return w && p.toLowerCase().startsWith(w.toLowerCase() + "/") ? p.slice(w.length + 1) : p;
  }
  function tool(e, live) {
    let a = e.args; if (typeof a === "string") { const v = parse(a); a = isObj(v) ? v : { input: a }; } a = a || {};
    const kind = VERB[e.kind] ? e.kind : KIND[e.name], v = VERB[kind], p = a.file_path || a.notebook_path || a.path;
    const what = kind === "task" ? "" : kind === "command" ? a.description || a.command : p ? rel(p) : a.pattern || a.query || a.skill || a.description || "";
    const bad = !live && e.ok === false;
    const label = v ? v[live ? 1 : 0] : `${live ? "Using" : "Used"} ${String(e.name || "a tool").replace(/_/g, " ")}`;
    const at = p ? rel(p) : "", cut = at.lastIndexOf("/");
    const shown = p && kind !== "task" && kind !== "command" ? `<span class="mono">${esc(at.slice(cut + 1))}</span>${cut > 0 ? ` <span class="mono dir">${esc(at.slice(0, cut))}</span>` : ""}` : `<span class="${kind === "search" ? "mono" : ""}">${esc(short(what, 160))}</span>`;
    const big = kind === "file_write" && a.content != null;
    const args = Object.entries(a).filter(([k, x]) => x != null && x !== "" && !(k === "content" && big) && !(x === p));
    const body = `${args.length ? `<dl class="mch-dl">${args.map(([k, x]) => `<div class="wide"><dt>${esc(words(k))}</dt><dd>${typeof x === "string" && (kind === "command" && k === "command" || /string|code|content/.test(k)) ? `<pre class="mch-code">${esc(short(x, 3000))}</pre>` : value(x, 1)}</dd></div>`).join("")}</dl>` : ""}
      ${big ? `<div class="mch-cap">${num(String(a.content).split("\n").length)} lines</div><pre class="mch-code">${esc(short(a.content, 3000))}</pre>` : ""}
      ${!live && e.result ? `<div class="mch-cap">Result</div><pre class="mch-code">${esc(short(e.result, 3000))}</pre>` : ""}`;
    return `<details class="mch-tool ${live ? "live" : bad ? "bad" : ""}"><summary>${live ? `<span class="spinner"></span>` : icon(bad ? "circle-x" : v ? v[2] : "wrench", "sm")}
      <span class="what" title="${esc(short(at || what, 400))}"><b>${esc(label)}</b> ${shown}</span>
      ${bad ? `<span class="badge err">failed</span>` : ""}<span class="t">${live || !(e.duration_ms > 99) ? "" : secs(e.duration_ms)}</span>${icon("chevron-right", "sm")}</summary><div class="mch-tool-b">${body}</div></details>`;
  }

  const model = (id) => { const s = String(id || "model"), i = s.lastIndexOf("/"); return i < 0 ? s : s.slice(i + 1); };
  const clock = (t) => { const d = t ? new Date(t * 1000) : new Date(); return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }); };

  window.MonChat = { NAMES, FACE, short, secs, num, parse, reply, tool, model, clock };
})();
