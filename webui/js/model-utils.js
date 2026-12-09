/* Pure helpers for the Agents panel: parseModelId(), estimateFit(), formatting, id-based tags, and Prefs (small UI
   preferences). No DOM except midEllipsis' measuring canvas, so the rest can be tested on its own
   (tests/test_model_utils.js). */
(function (root) {
  "use strict";

  /* ── parseModelId: "vendor/model:variant" -> parts ─────────────────────────────────────────────────────── */
  const FAMILY_VENDOR = [
    [/^(qwen|qwq)/i, "Qwen"], [/^(llama|codellama)/i, "Meta"], [/^gpt|^o[134]\b/i, "OpenAI"], [/^deepseek/i, "DeepSeek"],
    [/^(mistral|mixtral|codestral|devstral|magistral|ministral)/i, "Mistral"], [/^(gemma|gemini)/i, "Google"],
    [/^phi/i, "Microsoft"], [/^claude/i, "Anthropic"], [/^nemotron/i, "NVIDIA"], [/^granite/i, "IBM"], [/^glm/i, "Z.ai"],
    [/^(kimi|moonshot)/i, "Moonshot"], [/^starcoder/i, "BigCode"],
  ];
  const QUANTS = [["fp32", 4.0, "FP32"], ["fp16", 2.0, "FP16"], ["f16", 2.0, "F16"], ["bf16", 2.0, "BF16"], ["q8", 1.06, "Q8"],
                  ["q6", 0.82, "Q6"], ["q5", 0.70, "Q5"], ["q4", 0.60, "Q4"], ["q3", 0.48, "Q3"], ["q2", 0.36, "Q2"]];
  const SIZE_RX = /(?<![a-z0-9])(\d+(?:\.\d+)?)b(?![a-z])/i;
  const round1 = (v) => Math.round(v * 10) / 10;

  function parseModelId(id) {
    const raw = String(id == null ? "" : id);
    let vendor = "", rest = raw;
    const slash = raw.indexOf("/");
    if (slash > 0) { vendor = raw.slice(0, slash); rest = raw.slice(slash + 1); }
    let name = rest, variant = "";
    const colon = rest.lastIndexOf(":");
    if (colon > 0) { name = rest.slice(0, colon); variant = rest.slice(colon + 1); }
    /* local tags ("qwen2.5-coder:7b-instruct-q4_K_M") carry size/quant in the variant: that is detail, not a
       badge-worthy variant like ":free" */
    const sizeM = SIZE_RX.exec(variant) || SIZE_RX.exec(name);
    const lower = raw.toLowerCase();
    const q = QUANTS.find((x) => lower.includes(x[0]));
    const badgeVariant = /^(free|beta|preview|thinking|nitro|extended|exacto|floor|online)$/i.test(variant);
    if (!vendor) { const f = FAMILY_VENDOR.find((x) => x[0].test(name)); vendor = f ? f[1] : ""; }
    const base = name.replace(/-gguf$/i, "");
    const pretty = base.split("-").map((p) => (/^[a-z]/.test(p) ? p[0].toUpperCase() + p.slice(1) : p)).join("-")
      + (sizeM && !SIZE_RX.test(name) ? ` ${sizeM[1]}B` : "") + (q ? ` ${q[2]}` : "");
    return { id: raw, vendor, name, variant: badgeVariant ? variant : "", detail: badgeVariant ? "" : variant,
             size: sizeM ? parseFloat(sizeM[1]) : null, quant: q ? q[2] : "", pretty };
  }

  /* ── estimateFit: same arithmetic as vram.py (weights by quant + a crude KV-cache allowance) ──────────────── */
  function estimateGb(model, numCtx, sizeGb) {
    const name = String(model || "").toLowerCase();
    if (!name || name.includes("cloud")) return null;
    const ctx = numCtx || 16384;
    if (typeof sizeGb === "number" && sizeGb > 0) return round1(sizeGb + 0.25 * (ctx / 8192) + 0.5);   // the server reported the file size
    const m = SIZE_RX.exec(name);
    if (!m) return null;
    const params = parseFloat(m[1]);
    const q = QUANTS.find((x) => name.includes(x[0]));
    const per = q ? q[1] : 0.60;
    const kv = 0.25 * (ctx / 8192) * Math.max(1, params / 7);
    return round1(params * per + kv + 0.5);
  }

  /* -> {level: "fits" | "tight" | "too_large" | "unknown", need, vram, ratio}. "unknown" = size or VRAM not known. */
  function estimateFit(model, opts) {
    const o = opts || {};
    const need = estimateGb(model, o.numCtx, o.sizeGb);
    const vram = o.vramGb > 0 ? o.vramGb : null;
    if (need == null || vram == null) return { level: "unknown", need, vram, ratio: null };
    const ratio = need / vram;
    return { level: ratio > 1 ? "too_large" : ratio > 0.85 ? "tight" : "fits", need, vram, ratio };
  }

  /* ── tags: metadata first, id heuristics otherwise ─────────────────────────────────────────────────────── */
  const CODE_RX = /coder|codestral|devstral|starcoder|codellama|codegemma|\bcode\b|-code-/i;
  const REASON_RX = /qwen3|qwq|deepseek-r1|magistral|phi4-reasoning|thinking|-r1\b|\br1\b|reasoning|gpt-oss|\bo[134](-|$)/i;
  function tagsFor(info) {
    const id = String(info.id || "");
    const free = info.free === true || /:free$/i.test(id) || (info.price_in === 0 && info.price_out === 0);
    return { free, code: CODE_RX.test(id), reasoning: REASON_RX.test(id) };
  }

  /* Order models best-first: the earliest matching pattern wins, then bigger parameter count, then longer context.
     `patterns` is an array of RegExp (best first); models matching none come last. Pure: returns a new array. */
  function rankModels(models, patterns) {
    const score = (m) => { const i = (patterns || []).findIndex((rx) => rx.test(m.id)); return i < 0 ? 99 : i; };
    return [...models].sort((a, b) => score(a) - score(b)
      || (parseModelId(b.id).size || 0) - (parseModelId(a.id).size || 0)
      || (b.context || 0) - (a.context || 0) || a.id.localeCompare(b.id));
  }

  /* ── formatting ────────────────────────────────────────────────────────────────────────────────────────── */
  function fmtCtx(n) {
    if (!n) return "";
    if (n >= 1048576) return `${round1(n / 1048576)}M`;
    return n >= 1000 ? `${Math.round(n / 1000)}K` : String(n);
  }
  /* per-token prices from the API -> "$0.2/0.8" per million tokens (input/output) */
  function fmtPrice(inp, out) {
    if (inp == null && out == null) return "";
    const perM = (v) => { const x = (v || 0) * 1e6; return String(x >= 10 ? Math.round(x) : round1(x)); };
    return `$${perM(inp)}/${perM(out)}`;
  }

  /* ── Prefs: recent models + dismissed fit warnings. Python keeps them (the app's page runs in a throw-away
        browser profile, so localStorage alone would forget them on the next launch); localStorage mirrors them
        for the browser mock and as a fallback. ─────────────────────────────────────────────────────────────── */
  const Prefs = {
    recents: [], dismissed: [], _bridge: null,
    async load(bridge) {
      this._bridge = bridge || null;
      for (const key of ["model_recents", "fit_dismissed"]) {
        let v = "";
        try { if (this._bridge) v = await this._bridge.call("pref_get", key); } catch (e) { /* use the mirror */ }
        if (!v) { try { v = localStorage.getItem("tandem." + key) || ""; } catch (e) { /* storage blocked */ } }
        let a = [];
        try { a = JSON.parse(v || "[]"); } catch (e) { /* corrupt: start empty */ }
        this[key === "model_recents" ? "recents" : "dismissed"] = Array.isArray(a) ? a : [];
      }
    },
    _save(key, arr) {
      const s = JSON.stringify(arr);
      try { localStorage.setItem("tandem." + key, s); } catch (e) { /* storage blocked */ }
      if (this._bridge) this._bridge.call("pref_set", key, s);
    },
    key: (pid, model) => `${pid}|${model}`,
    pushRecent(pid, model) {
      const k = this.key(pid, model);
      this.recents = [k, ...this.recents.filter((x) => x !== k)].slice(0, 12);
      this._save("model_recents", this.recents);
    },
    recentFor(pid) { return this.recents.filter((k) => k.startsWith(pid + "|")).map((k) => k.slice(pid.length + 1)); },
    isDismissed(pid, model) { return this.dismissed.includes(this.key(pid, model)); },
    dismiss(pid, model) {
      const k = this.key(pid, model);
      if (!this.dismissed.includes(k)) this.dismissed.push(k);
      this._save("fit_dismissed", this.dismissed);
    },
    undismiss(pid, model) {
      this.dismissed = this.dismissed.filter((x) => x !== this.key(pid, model));
      this._save("fit_dismissed", this.dismissed);
    },
  };

  /* middle-ellipsis: "particle-ai/particle-1:free" -> "particle-ai/pa…rticle-1:free", fitted to `maxPx` */
  let _ctx = null;
  function midEllipsis(text, maxPx, font) {
    if (!_ctx) _ctx = document.createElement("canvas").getContext("2d");
    _ctx.font = font;
    if (_ctx.measureText(text).width <= maxPx) return text;
    const make = (n) => { const a = Math.ceil(n / 2), b = Math.floor(n / 2); return text.slice(0, a) + "…" + (b ? text.slice(-b) : ""); };
    let lo = 1, hi = text.length;
    while (lo < hi) { const mid = (lo + hi + 1) >> 1; if (_ctx.measureText(make(mid)).width <= maxPx) lo = mid; else hi = mid - 1; }
    return make(lo);
  }

  root.ModelUtils = { rankModels, parseModelId, estimateFit, estimateGb, tagsFor, fmtCtx, fmtPrice, Prefs, midEllipsis };
  if (typeof module !== "undefined" && module.exports) module.exports = root.ModelUtils;
})(typeof window !== "undefined" ? window : globalThis);
