/* Images panel (sidebar): where the photos of a build come from, and the model that looks at each photo before it is
   used. One accordion row in the style of the agent rows; the model picker is ModelCombobox.
   Backend calls: image_settings, set_image_source, set_image_check, image_models, test_image_check, providers. */
(function () {
  "use strict";
  const MU = window.ModelUtils, esc = (s) => UI.esc(s);
  const S = { el: null, d: null, open: false, msg: null, testing: false };

  function apply(r) {
    if (r && r.images) S.d = r.images;
    if (r && r.ok === false) UI.toast(r.error || "Could not save", r.needs_key ? "warn" : "err", 6000);
    if (r && r.needs_key) App.openSettings("design");
    render();
    return r;
  }
  const nameOf = (id) => { const p = MU.parseModelId(id); return p.name + (p.detail ? ":" + p.detail : ""); };
  function checkText(c) {
    if (c.provider === "off") return "Photo check off";
    if (c.provider && !c.model) return "Photo check: choose a model";
    return "Photo check: " + (c.model ? nameOf(c.model) : c.auto_model ? nameOf(c.auto_model) : "Automatic");
  }
  function status() {
    const c = S.d.check, src = S.d.sources.find((s) => s.id === S.d.source);
    if (src && (!src.enabled || (src.needs_key && !src.has_key))) return ["warn", "triangle-alert", src.enabled ? "No key" : "Source off"];
    if (!c.online) return ["warn", "server-off", "Provider off"];
    if (c.provider && c.provider !== "off" && !c.model) return ["warn", "circle-dashed", "No model"];
    return null;
  }

  function render() {
    if (!S.el || !S.d) return;
    const d = S.d, c = d.check, src = d.sources.find((s) => s.id === d.source), st = status();
    S.el.innerHTML = `<div class="group agent-list"><div class="agent-row${S.open ? " open" : ""}">
      <button class="agent-head" id="imgHead" aria-expanded="${S.open}" aria-controls="imgEdit">
        <span class="role-bar images" aria-hidden="true"></span>
        <span class="agent-main">
          <span class="agent-line"><span class="agent-name">${src ? esc(src.name) : "All photo sources"}</span>
            ${st ? `<span class="status-chip ${st[0]}">${UI.icon(st[1], "sm")}${st[2]}</span>` : ""}</span>
          <span class="agent-sub"><span class="agent-prov" title="${esc(c.model || c.auto_model || "")}">${esc(checkText(c))}</span></span></span>
        <span class="chev" aria-hidden="true">${UI.icon("chevron-down", "sm")}</span></button>
      <div class="agent-edit" id="imgEdit" role="region" aria-labelledby="imgHead">${S.open ? `<div class="ed"><div class="ed-fields">
        <div class="ed-field"><span class="ed-label" id="imgSrcL">Photo source</span><button class="select ed-select" id="imgSrc" aria-labelledby="imgSrcL"></button>
          <span class="t-caption text-3">${src ? "Searched first. The other sources fill in when it has no match." : "Searches every source you have switched on."}</span></div>
        <div class="ed-field"><span class="ed-label" id="imgProvL">Photo check provider</span><button class="select ed-select" id="imgProv" aria-labelledby="imgProvL"></button>
          ${c.provider ? "" : `<span class="t-caption text-3">Uses a free OpenRouter model that can read images.</span>`}
          ${c.provider === "off" ? `<span class="t-caption text-3">Photos are picked from their titles only, and page screenshots get no visual review.</span>` : ""}</div>
        ${c.provider && c.provider !== "off" ? `<div class="ed-field"><span class="ed-label" id="imgModL">Photo check model</span>
          <button class="select ed-select model-btn" id="imgMod" aria-haspopup="dialog" aria-labelledby="imgModL" title="${esc(c.model)}"><span class="mb-main"><b class="mname img-mname">${esc(c.model ? nameOf(c.model) : "Choose a model")}</b></span>${UI.icon("chevrons-up-down", "sm")}</button></div>` : ""}
      </div>
      ${c.provider !== "off" && (!c.provider || c.model) ? `<button class="btn img-test" id="imgTest" ${S.testing ? "disabled" : ""}>${S.testing ? "Testing…" : "Test photo check"}</button>` : ""}
      <div class="t-caption img-msg ${S.msg ? (S.msg.ok ? "add" : "err-text") : ""}" role="status">${S.msg ? esc(S.msg.text) : ""}</div></div>` : ""}</div></div></div>`;
    const $ = (s) => S.el.querySelector(s);
    $("#imgHead").addEventListener("click", () => { S.open = !S.open; S.msg = null; render(); if (S.open) { S.el.scrollIntoView({ block: "nearest" }); load(); } });
    if (S.open) wire($, d, c);
  }

  async function wire($, d, c) {
    UI.select($("#imgSrc"), [{ label: "Automatic (all sources)", value: "" }].concat(d.sources.map((s) => ({
      label: s.name, value: s.id, hint: s.needs_key ? (s.has_key ? "Key saved" : "Needs key") : "No key needed" }))), d.source,
      async (v) => apply(await Bridge.call("set_image_source", v)));
    const test = $("#imgTest");
    if (test) test.addEventListener("click", async () => {
      S.testing = true; S.msg = null; render();
      let r; try { r = await Bridge.call("test_image_check"); } catch (e) { r = { ok: false, message: String(e) }; }
      S.testing = false;
      if (r && r.images) S.d = r.images;
      S.msg = { ok: !!(r && r.ok), text: r && r.ok ? "Works: this model can read images." : (r && r.message) || "Test failed" };
      render();
    });
    const provBtn = $("#imgProv"), mod = $("#imgMod");
    const provs = (await Bridge.call("providers")) || [];
    if (!provBtn.isConnected) return;
    const list = [{ label: "Automatic (free)", value: "" }, { label: "Off", value: "off" }].concat(provs.map((p) => ({ label: p.name, value: p.id })));
    if (c.provider && !list.some((x) => x.value === c.provider)) list.push({ label: c.provider_name || c.provider, value: c.provider });
    UI.select(provBtn, list, c.provider, async (v) => { S.msg = null; apply(await Bridge.call("set_image_check", v, v === c.provider ? c.model : "")); });
    if (mod) mod.addEventListener("click", () => ModelCombobox.open({
      anchor: mod, role: "photo check", provider: provs.find((p) => p.id === c.provider) || { id: c.provider, name: c.provider_name }, current: c.model,
      load: (refresh) => Bridge.call("image_models", c.provider, refresh),
      onSelect: async (id) => { S.msg = null; apply(await Bridge.call("set_image_check", c.provider, id)); },
    }));
  }

  async function load() { const d = await Bridge.call("image_settings"); if (d && d.sources) { S.d = d; render(); } }
  window.ImagesPanel = { mount(el) { S.el = el; load(); }, load };
})();
