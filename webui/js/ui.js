/* Component behaviours: icons, segmented thumb, popover selects, menus, tooltips, toasts, switches, sliders,
   overlay scrollbars. No framework; every component is plain DOM + the classes in components.css. */
(function () {
  "use strict";
  const UI = (window.UI = {});
  const SPRITE = "assets/icons/lucide-sprite.svg";

  UI.icon = function (name, cls = "") {
    return `<svg class="icon ${cls}" aria-hidden="true"><use href="${SPRITE}#${name}"></use></svg>`;
  };
  UI.esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  /* Model text as markdown: headings, lists, tables, code, bold/italic, links. Everything is escaped FIRST, so a
     reply can never inject HTML; only the markup built here reaches innerHTML. Works on a half-streamed reply. */
  UI.md = (src) => {
    const inline = (t) => UI.esc(t)
      .replace(/`([^`]+)`/g, "<code>$1</code>")
      .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
      .replace(/(^|[^*\w])\*([^*\n]+)\*(?!\w)/g, "$1<em>$2</em>")
      .replace(/\[([^\]]+)\]\((https?:[^)\s]+)\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>');
    const cells = (row) => row.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
    const lines = String(src ?? "").replace(/\r/g, "").split("\n");
    const out = [];
    let i = 0;
    while (i < lines.length) {
      const ln = lines[i];
      if (/^\s*```/.test(ln)) {                                         // code fence (may still be open)
        const body = [];
        i++;
        while (i < lines.length && !/^\s*```/.test(lines[i])) body.push(lines[i++]);
        i++;
        out.push(`<pre class="md-code"><code>${UI.esc(body.join("\n"))}</code></pre>`);
        continue;
      }
      const h = ln.match(/^(#{1,4})\s+(.*)$/);
      if (h) { out.push(`<div class="md-h md-h${h[1].length}">${inline(h[2])}</div>`); i++; continue; }
      if (/^\s*\|.*\|\s*$/.test(ln) && i + 1 < lines.length && /^\s*\|?\s*:?-{2,}/.test(lines[i + 1])) {
        const head = cells(ln);
        i += 2;
        const rows = [];
        while (i < lines.length && /^\s*\|.*\|\s*$/.test(lines[i])) rows.push(cells(lines[i++]));
        out.push(`<div class="md-table-wrap"><table class="md-table"><thead><tr>${head.map((c) => `<th>${inline(c)}</th>`).join("")}</tr></thead>`
          + `<tbody>${rows.map((r) => `<tr>${r.map((c) => `<td>${inline(c)}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`);
        continue;
      }
      const li = ln.match(/^\s*(?:[-*+]|(\d+)[.)])\s+(.*)$/);
      if (li) {
        const ordered = !!li[1];
        const items = [];
        while (i < lines.length) {
          const m = lines[i].match(/^\s*(?:[-*+]|(\d+)[.)])\s+(.*)$/);
          if (m && !!m[1] === ordered) { items.push(m[2]); i++; continue; }
          if (lines[i].trim() && /^\s{2,}\S/.test(lines[i]) && items.length) { items[items.length - 1] += " " + lines[i].trim(); i++; continue; }
          break;
        }
        const tag = ordered ? "ol" : "ul";
        out.push(`<${tag} class="md-list"${ordered && li[1] !== "1" ? ` start="${+li[1]}"` : ""}>${items.map((t) => `<li>${inline(t)}</li>`).join("")}</${tag}>`);
        continue;
      }
      if (/^\s*(---|\*\*\*)\s*$/.test(ln)) { out.push("<hr class=\"md-hr\">"); i++; continue; }
      if (!ln.trim()) { i++; continue; }
      const para = [];
      while (i < lines.length && lines[i].trim() && !/^\s*(```|#{1,4}\s|[-*+]\s|\d+[.)]\s|\|)/.test(lines[i])) para.push(lines[i++]);
      if (!para.length) para.push(lines[i++]);
      out.push(`<p class="md-p">${para.map(inline).join("<br>")}</p>`);
    }
    return out.join("");
  };

  /* ── segmented control with a sliding thumb ──────────────────────────────────────── */
  UI.segmented = function (el, onChange) {
    let thumb = el.querySelector(".thumb");
    if (!thumb) { thumb = document.createElement("span"); thumb.className = "thumb"; el.prepend(thumb); }
    const btns = [...el.querySelectorAll("button")];
    el.setAttribute("role", "tablist");
    const place = () => {
      const sel = btns.find((b) => b.getAttribute("aria-selected") === "true") || btns[0];
      if (!sel) return;
      thumb.style.left = sel.offsetLeft + "px";
      thumb.style.width = sel.offsetWidth + "px";
    };
    const select = (b, fire = true) => {
      btns.forEach((x) => { x.setAttribute("aria-selected", String(x === b)); x.tabIndex = x === b ? 0 : -1; });
      place();
      if (fire && onChange) onChange(b.dataset.value, b);
    };
    btns.forEach((b, i) => {
      b.setAttribute("role", "tab");
      b.addEventListener("click", () => select(b));
      b.addEventListener("keydown", (e) => {
        const d = e.key === "ArrowRight" ? 1 : e.key === "ArrowLeft" ? -1 : 0;
        if (d) { const n = btns[(i + d + btns.length) % btns.length]; n.focus(); select(n); e.preventDefault(); }
      });
    });
    new ResizeObserver(place).observe(el);
    if (document.fonts) document.fonts.ready.then(place);
    requestAnimationFrame(place);
    return { select: (v) => { const b = btns.find((x) => x.dataset.value === v); if (b) select(b, false); }, place };
  };

  /* ── popovers ───────────────────────────────────────────────────────────────────── */
  let openPop = null;
  UI.closePopover = function () { if (openPop) { openPop.classList.remove("open"); openPop.remove(); openPop = null; } };
  document.addEventListener("mousedown", (e) => { if (openPop && !openPop.contains(e.target)) UI.closePopover(); }, true);
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") UI.closePopover(); });
  window.addEventListener("blur", UI.closePopover);

  UI.menu = function (items, at, opts = {}) {
    /* items: [{label, value, icon, hint, checked, danger, sep}] ; at: {x,y} or an element */
    UI.closePopover();
    const pop = document.createElement("div");
    pop.className = "popover mat-thick";
    pop.setAttribute("role", "menu");
    const searchable = opts.search ?? items.filter((i) => !i.sep).length > 10;   // long lists: a search box
    let input = null;
    if (searchable) {
      pop.classList.add("has-search");
      pop.insertAdjacentHTML("beforeend", `<div class="menu-search">${UI.icon("search", "sm")}<input type="text"
        placeholder="${UI.esc(opts.searchPlaceholder || "Search")}" aria-label="Search" spellcheck="false" autocomplete="off">
        <span class="menu-count t-caption text-3"></span></div>`);
      input = pop.querySelector("input");
    }
    const list = document.createElement("div");
    list.className = "menu-list";
    pop.appendChild(list);
    items.forEach((it) => {
      if (it.sep) { list.insertAdjacentHTML("beforeend", '<div class="menu-sep"></div>'); return; }
      const b = document.createElement("button");
      b.className = "menu-item";
      b.setAttribute("role", opts.checkable ? "menuitemradio" : "menuitem");
      if (opts.checkable) b.setAttribute("aria-checked", String(!!it.checked));
      b.innerHTML = (opts.checkable ? UI.icon("check", "check") : (it.icon ? UI.icon(it.icon) : "")) +
        `<span class="menu-label">${UI.esc(it.label)}</span>` + (it.hint ? `<span class="hint">${UI.esc(it.hint)}</span>` : "");
      // searchable words: "anthropic/claude-opus-4.5" -> anthropic claude opus 4.5 (and the whole name)
      const text = `${it.label} ${it.hint || ""} ${it.value ?? ""}`.toLowerCase();
      b.dataset.q = " " + [text, ...text.split(/[^a-z0-9.]+/)].join(" ");
      b.tabIndex = -1;
      if (it.danger) b.style.color = "color-mix(in srgb, var(--red) 80%, white)";
      b.addEventListener("click", () => { UI.closePopover(); (it.onSelect || opts.onSelect || (() => {}))(it.value, it); });
      list.appendChild(b);
    });
    const empty = document.createElement("div");
    empty.className = "menu-empty t-callout text-3"; empty.textContent = "No matches"; empty.hidden = true;
    list.appendChild(empty);
    document.body.appendChild(pop);
    pop.classList.add("open");
    const r = at instanceof Element ? at.getBoundingClientRect() : { left: at.x, bottom: at.y, top: at.y, width: 0 };
    pop.style.minWidth = Math.max(pop.offsetWidth, at instanceof Element ? r.width : 0, searchable ? 300 : 0) + "px";
    const place = () => {   // also re-run after callers fill custom content into the popover
      // the list scrolls inside whichever side has more room, never past the window edge
      const below = innerHeight - r.bottom - 12, above = r.top - 12;
      const room = Math.max(160, Math.min(460, Math.max(below, above)));
      list.style.maxHeight = (room - (input ? 44 : 0) - 10) + "px";
      const pw = pop.offsetWidth;
      let x = r.left, y = r.bottom + 4;
      if (x + pw > innerWidth - 8) x = innerWidth - pw - 8;
      if (y + pop.offsetHeight > innerHeight - 8) y = Math.max(8, r.top - pop.offsetHeight - 4);
      pop.style.left = Math.max(8, x) + "px"; pop.style.top = y + "px";
    };
    place();
    requestAnimationFrame(place);
    const all = [...list.querySelectorAll(".menu-item")];
    let btns = all.slice();
    let k = Math.max(0, btns.findIndex((b) => b.getAttribute("aria-checked") === "true"));
    const focus = (takeFocus = !input) => {
      btns.forEach((b, i) => b.classList.toggle("active", i === k));
      const cur = btns[k];
      if (cur) { cur.scrollIntoView({ block: "nearest" }); if (takeFocus) cur.focus({ preventScroll: true }); }
    };
    const filter = () => {
      const words = input.value.toLowerCase().split(/\s+/).filter(Boolean);
      // every typed word must START a word of the name ("op" finds opus, not anthrOPic); a word with / or - can
      // match anywhere in the full name
      all.forEach((b) => { b.hidden = !words.every((w) => /[\/:-]/.test(w) ? b.dataset.q.includes(w)
        : b.dataset.q.includes(" " + w)); });
      list.querySelectorAll(".menu-sep").forEach((s) => (s.hidden = words.length > 0));
      btns = all.filter((b) => !b.hidden);
      empty.hidden = btns.length > 0;
      pop.querySelector(".menu-count").textContent = words.length ? `${btns.length} of ${all.length}` : `${all.length}`;
      k = 0; focus(false);
    };
    if (input) {
      input.addEventListener("input", filter);
      pop.querySelector(".menu-count").textContent = `${all.length}`;
    }
    pop.addEventListener("keydown", (e) => {
      if (e.key === "ArrowDown") { k = (k + 1) % Math.max(1, btns.length); focus(); e.preventDefault(); }
      if (e.key === "ArrowUp") { k = (k - 1 + btns.length) % Math.max(1, btns.length); focus(); e.preventDefault(); }
      if (e.key === "Enter" && e.target === input && btns[k]) { btns[k].click(); e.preventDefault(); }
      if (e.key === "Escape" && input && input.value) { input.value = ""; filter(); e.stopPropagation(); e.preventDefault(); }
    });
    requestAnimationFrame(() => { focus(); if (input) input.focus(); });
    openPop = pop;
    return pop;
  };

  /* a select = button + glass popover with check marks (never a native dropdown) */
  UI.select = function (btn, options, value, onChange) {
    const state = { value };
    const render = () => {
      const cur = options.find((o) => o.value === state.value) || options[0];
      btn.innerHTML = `<span>${UI.esc(cur ? cur.label : "")}</span>` + UI.icon("chevrons-up-down", "sm");
    };
    btn.setAttribute("aria-haspopup", "menu");
    btn.addEventListener("click", () => UI.menu(options.map((o) => ({ ...o, checked: o.value === state.value })), btn,
      { checkable: true, onSelect: (v) => { state.value = v; render(); onChange && onChange(v); } }));
    render();
    return { set(v) { state.value = v; render(); }, get: () => state.value, setOptions(o) { options = o; render(); } };
  };

  UI.contextMenu = function (el, items) {
    el.addEventListener("contextmenu", (e) => { e.preventDefault(); UI.menu(typeof items === "function" ? items(e) : items, { x: e.clientX, y: e.clientY }); });
  };

  /* ── tooltips: glass, 150 ms delay, from aria-label or data-tip ─────────────────────── */
  const tip = document.createElement("div");
  tip.className = "tooltip mat-thick";
  tip.setAttribute("role", "tooltip");
  let tipTimer = null;
  document.addEventListener("mouseover", (e) => {
    const t = e.target.closest("[data-tip]");
    clearTimeout(tipTimer);
    tip.classList.remove("show");
    if (!t) return;
    tipTimer = setTimeout(() => {
      if (!tip.isConnected) document.body.appendChild(tip);
      tip.textContent = t.dataset.tip;
      const r = t.getBoundingClientRect();
      let x = r.left + r.width / 2 - tip.offsetWidth / 2, y = r.bottom + 6;
      x = Math.max(8, Math.min(x, innerWidth - tip.offsetWidth - 8));
      if (y + tip.offsetHeight > innerHeight - 8) y = r.top - tip.offsetHeight - 6;
      tip.style.left = x + "px"; tip.style.top = y + "px";
      tip.classList.add("show");
    }, 150);
  });
  document.addEventListener("mousedown", () => { clearTimeout(tipTimer); tip.classList.remove("show"); });

  /* ── toasts ───────────────────────────────────────────────────────────────────────── */
  UI.toast = function (text, kind = "", ms = 3200) {
    let host = document.querySelector(".toast-host");
    if (!host) { host = document.createElement("div"); host.className = "toast-host"; host.setAttribute("aria-live", "polite"); document.body.appendChild(host); }
    const t = document.createElement("div");
    t.className = "toast mat-thick";
    const ic = { ok: "circle-check", warn: "triangle-alert", err: "circle-x" }[kind] || "info";
    const col = { ok: "var(--green)", warn: "var(--orange)", err: "var(--red)" }[kind] || "var(--text-2)";
    t.innerHTML = `<span style="color:${col};display:flex">${UI.icon(ic)}</span><span>${UI.esc(text)}</span>`;
    host.appendChild(t);
    setTimeout(() => { t.style.transition = "opacity var(--d-state) var(--ease)"; t.style.opacity = "0"; setTimeout(() => t.remove(), 260); }, ms);
  };

  /* ── switches & sliders ───────────────────────────────────────────────────────────── */
  UI.switch = function (el, on, onChange) {
    el.setAttribute("role", "switch");
    el.setAttribute("aria-checked", String(!!on));
    el.addEventListener("click", () => { const v = el.getAttribute("aria-checked") !== "true"; el.setAttribute("aria-checked", String(v)); onChange && onChange(v); });
    return { set: (v) => el.setAttribute("aria-checked", String(!!v)) };
  };
  /* ── auto-scroll: keeps a list at its newest entry ─────────────────────────────────────────────────────
     Scrolling up pauses it; coming back to the end resumes it. The switch turns it off for good (saved per `key`). */
  UI.autoscroll = function (box, sw, key) {
    let want = true, paused = false, top = 0, height = 0, raf = 0;
    const on = () => want && !paused;
    const paint = () => {
      ctl.set(on());
      sw.dataset.tip = on() ? "Following new messages. Scroll up to pause" : paused ? "Paused because you scrolled. Turn on to jump to the newest" : "Auto-scroll is off";
      box.style.overflowAnchor = on() ? "none" : "";
    };
    const mark = () => { top = box.scrollTop; height = box.scrollHeight; };
    const start = box.querySelector(".agent-empty");               // the start screen is read from its top
    const go = () => { raf = 0; if (on() && box.clientHeight && !(start && start.offsetParent)) { box.scrollTop = box.scrollHeight; mark(); } };
    const queue = () => { if (on() && !raf) raf = requestAnimationFrame(go); };
    const pause = () => { if (on()) { paused = true; paint(); } };
    const ctl = UI.switch(sw, true, (v) => {
      want = v; paused = false; paint(); queue();
      Bridge.call("pref_get", "autoscroll").then((s) => { let o = {}; try { o = JSON.parse(s || "{}"); } catch (e) { /* start over */ }
        o[key] = v; return Bridge.call("pref_set", "autoscroll", JSON.stringify(o)); });
    });
    box.addEventListener("scroll", () => {
      if (!box.clientHeight) return;                       // another view is open
      const up = box.scrollTop < top - 3 && box.scrollHeight >= height, end = box.scrollHeight - box.scrollTop - box.clientHeight < 12;
      if (up && !end) pause();
      else if (end && paused) { paused = false; paint(); }
      mark();
    }, { passive: true });
    box.addEventListener("wheel", (e) => { if (e.deltaY < 0 && box.scrollTop > 0 && !e.ctrlKey && !inner(e.target, e.deltaY)) pause(); }, { passive: true });
    const inner = (el, dy) => { for (; el && el !== box; el = el.parentElement) if (el.scrollTop > 0 && /auto|scroll/.test(getComputedStyle(el).overflowY)) return true; return false; };
    /* opening something to read it must not be pulled away by the next message */
    box.addEventListener("click", (e) => { const s = e.target.closest("summary, .tl-more"); if (s && box.scrollHeight > box.clientHeight + 12) pause(); });
    new MutationObserver(queue).observe(box, { childList: true, subtree: true, characterData: true });
    new ResizeObserver(queue).observe(box);                // also when its view is opened again
    Bridge.call("pref_get", "autoscroll").then((s) => { try { if (JSON.parse(s || "{}")[key] === false) { want = false; } } catch (e) { /* on */ } paint(); });
    paint();
    return { get on() { return on(); }, poke: queue, start() { if (want) { paused = false; paint(); queue(); } } };
  };
  UI.slider = function (wrap, fmt, onInput) {
    const input = wrap.querySelector("input"), out = wrap.querySelector("output");
    const upd = () => {
      const p = ((input.value - input.min) / (input.max - input.min)) * 100;
      input.style.setProperty("--pct", p + "%");
      if (out) out.textContent = fmt ? fmt(+input.value) : input.value;
    };
    input.addEventListener("input", () => { upd(); onInput && onInput(+input.value); });
    upd();
    return { set: (v) => { input.value = v; upd(); } };
  };

  /* ── overlay scrollbars: visible while scrolling ───────────────────────────────────── */
  document.addEventListener("scroll", (e) => {
    const el = e.target;
    if (!(el instanceof Element)) return;
    el.classList.add("scrolling");
    clearTimeout(el._scrollT);
    el._scrollT = setTimeout(() => el.classList.remove("scrolling"), 900);
  }, true);
})();
