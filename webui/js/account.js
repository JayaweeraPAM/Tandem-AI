/* OpenRouter account in the title bar, between the Settings gear and the window controls.
   Signed out: a "Sign in" button that starts the browser sign-in (OAuth PKCE, in Python) and shows a spinner
   until the callback arrives. Signed in: an avatar with a green dot; its popover shows the masked key, the
   credit left and a Sign out button. The key itself never reaches this page. */
(function () {
  "use strict";
  const esc = (s) => UI.esc(String(s ?? ""));
  let acct = { signed_in: false, masked: "" };     // last known state, merged from "account" events
  let pending = false;                              // waiting for the browser
  let details = null;                               // credit info from /auth/key (null = loading)

  const slot = () => document.getElementById("accountSlot");
  const initial = () => {
    const l = String(details && details.label || "").trim();
    return /^[A-Za-z0-9]/.test(l) && !/^sk-/.test(l) ? l[0].toUpperCase() : "OR";
  };
  const money = (v) => (typeof v === "number" ? "$" + v.toFixed(v < 10 ? 2 : 0) : "–");

  function render() {
    const el = slot();
    if (!el) return;
    if (acct.signed_in) {
      el.innerHTML = `<button class="account-avatar" id="accountBtn" aria-label="OpenRouter account"
        aria-haspopup="menu"><span class="account-initial">${esc(initial())}</span><span class="dot ok account-dot"></span></button>`;
      el.querySelector("button").onclick = openPopover;
    } else if (pending) {
      el.innerHTML = `<button class="btn account-btn is-pending" id="accountBtn" aria-busy="true"
        data-tip="Finish signing in in your browser. Click to cancel."><span class="spinner"></span><span>Waiting for browser…</span></button>`;
      el.querySelector("button").onclick = () => Bridge.call("openrouter_cancel_sign_in");
    } else {
      el.innerHTML = `<button class="btn account-btn" id="accountBtn" data-tip="Sign in with OpenRouter (Google or any OpenRouter login)">
        ${UI.icon("user", "sm")}<span>Sign in</span></button>`;
      el.querySelector("button").onclick = signIn;
    }
  }

  async function signIn() {
    pending = true; render();
    const r = await Bridge.call("openrouter_sign_in");
    if (!r || !r.ok) {
      pending = false; render();
      UI.toast((r && r.error) || "Could not start sign-in", "err");
    }
  }

  // small amounts need cents ($0.0952 spent shows as $0.10, not $0)
  const usd = (v) => {
    if (typeof v !== "number") return "–";
    const a = Math.abs(v);
    return (v < 0 ? "-$" : "$") + (a > 0 && a < 0.01 ? a.toFixed(4) : a.toFixed(2));
  };
  const untilUtcMidnight = () => {
    const now = new Date(), next = Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate() + 1);
    const m = Math.round((next - now) / 60000);
    return m >= 60 ? `${Math.floor(m / 60)} h ${m % 60} min` : `${m} min`;
  };

  function freeRequestsHtml(fr) {
    if (!fr || typeof fr.limit !== "number" || fr.limit <= 0) return "";
    const used = Math.max(0, fr.used || 0), left = Math.max(0, fr.remaining ?? fr.limit - used);
    const pct = Math.min(100, Math.round((used / fr.limit) * 100));
    const tone = left === 0 ? "err" : pct >= 80 ? "warn" : "ok";
    return `<div class="acct-sec">
        <div class="acct-sec-head"><span>Free models today</span><span class="acct-${tone}">${used} / ${fr.limit} requests</span></div>
        <div class="acct-bar" role="progressbar" aria-valuemin="0" aria-valuemax="${fr.limit}" aria-valuenow="${Math.min(used, fr.limit)}"
          aria-label="Free model requests used today"><i class="acct-${tone}" style="width:${pct}%"></i></div>
        <div class="t-caption ${left === 0 ? "err-text" : "text-3"}">${left === 0
          ? `Daily limit reached: free models answer "rate limited" until it resets in ${untilUtcMidnight()} (00:00 UTC). Adding credit raises the limit.`
          : `${left} left<br>Resets in ${untilUtcMidnight()} (00:00 UTC)`}</div></div>`;
  }

  function popoverHtml() {
    const d = details;
    let body;
    if (!d) body = `<div class="account-loading t-callout text-3"><span class="spinner"></span>Loading usage…</div>`;
    else if (d.error) body = `<div class="t-callout err-text">${esc(d.error)}</div>`;
    else {
      const cr = d.credits;
      const balance = cr && typeof cr.total === "number" ? cr.total - (cr.used || 0) : null;
      body = `${freeRequestsHtml(d.free_requests)}
        <div class="acct-sec"><div class="acct-sec-head"><span>Spend</span></div>
          <div class="acct-grid">
            <div><span class="t-caption text-3">Today</span><b>${usd(d.usage_daily)}</b></div>
            <div><span class="t-caption text-3">This week</span><b>${usd(d.usage_weekly)}</b></div>
            <div><span class="t-caption text-3">This month</span><b>${usd(d.usage_monthly)}</b></div>
            <div><span class="t-caption text-3">All time</span><b>${usd(cr ? cr.used : d.usage)}</b></div>
          </div></div>
        <div class="kv">
          ${balance != null ? `<span>Credit balance</span><span class="${balance < 0 ? "err-text" : ""}">${usd(balance)}${cr.total ? ` of ${usd(cr.total)}` : ""}</span>` : ""}
          <span>Key limit</span><span>${d.limit == null ? "No limit" : `${usd(d.limit_remaining)} left of ${usd(d.limit)}${d.limit_reset ? ` (${esc(d.limit_reset)})` : ""}`}</span>
        </div>`;
    }
    const name = d && d.label ? d.label : "OpenRouter account";
    return `<div class="info-body">
      <div class="account-head"><span class="account-avatar lg"><span class="account-initial">${esc(initial())}</span></span>
        <div class="acct-id"><div style="font:var(--t-body-strong)">${esc(name)}</div>
        <div class="t-callout account-status"><span class="dot ok"></span>Connected via OpenRouter
          ${d && d.is_free_tier ? `<span class="badge warn">Free tier</span>` : d && d.ok ? `<span class="badge ok">Paid</span>` : ""}</div></div></div>
      <div class="kv"><span>API key</span><span class="mono">${esc(acct.masked || (d && d.masked) || "sk-or-v1-…")}</span></div>
      ${body}
      <div class="account-actions">
        <button class="btn" id="acctManage">${UI.icon("external-link", "sm")}<span>Manage keys</span></button>
        <button class="btn account-signout" id="acctSignOut">${UI.icon("log-out", "sm")}<span>Sign out</span></button>
      </div></div>`;
  }

  function keepOnScreen(pop) {                        // the usage view is wider than the menu it opens as
    // layout box (offset*), not getBoundingClientRect: the open animation scales the popover to 96%
    const right = (parseFloat(pop.style.left) || pop.offsetLeft) + pop.offsetWidth;
    const over = right - (window.innerWidth - 8);
    if (over > 0) pop.style.left = Math.max(8, right - pop.offsetWidth - over) + "px";
  }

  function fillPopover(pop) {
    pop.innerHTML = popoverHtml();
    requestAnimationFrame(() => keepOnScreen(pop));
    setTimeout(() => keepOnScreen(pop), 50);         // after UI.menu's own placement pass
    pop.querySelector("#acctManage").onclick = () => { UI.closePopover(); Bridge.call("open_openrouter_keys"); };
    pop.querySelector("#acctSignOut").onclick = async () => {
      UI.closePopover();
      await Bridge.call("openrouter_sign_out");
      acct = { signed_in: false, masked: "" }; details = null; pending = false; render();
      UI.toast("Signed out of OpenRouter", "ok");
    };
  }

  let pop = null;
  function openPopover() {
    pop = UI.menu([], document.getElementById("accountBtn"));
    pop.classList.add("info-pop", "account-pop");
    details = null;
    fillPopover(pop);
    Bridge.call("account_status").then((r) => { if (r && !r.signed_in) { acct = r; render(); } });
  }

  App.on("account", (e) => {
    if (e.state === "waiting") { pending = true; render(); return; }
    if (e.state === "exchanging") return;
    if (e.state === "error") { pending = false; render(); UI.toast(e.error || "Sign-in failed", "err", 5000); return; }
    if (e.state === "cancelled") { pending = false; render(); return; }
    if (e.state === "signed_in") { pending = false; acct = { signed_in: true, masked: acct.masked }; render(); UI.toast("Signed in to OpenRouter", "ok"); return; }
    pending = false;
    acct = { signed_in: !!e.signed_in, masked: e.masked || "" };
    if ("ok" in e) details = e;                    // a full /auth/key answer
    if (!acct.signed_in) details = null;
    render();
    if (pop && pop.isConnected && acct.signed_in) fillPopover(pop);
  });

  App.on("init", (e) => {
    acct = (e.state && e.state.account) || acct;
    render();
    if (acct.signed_in) Bridge.call("account_status");   // fills the avatar initial from the key label
  });
})();
