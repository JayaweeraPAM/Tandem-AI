/* parseModelId / estimateFit / tags / formatting. Run: node tests/test_model_utils.js */
const assert = require("assert");
const M = require("../webui/js/model-utils.js");

let p = M.parseModelId("particle-ai/particle-1:free");
assert.deepStrictEqual([p.vendor, p.name, p.variant], ["particle-ai", "particle-1", "free"]);

p = M.parseModelId("qwen2.5-coder:7b-instruct-q4_K_M");
assert.strictEqual(p.vendor, "Qwen");
assert.strictEqual(p.name, "qwen2.5-coder");
assert.strictEqual(p.variant, "");                       // size/quant are detail, not a badge
assert.strictEqual(p.pretty, "Qwen2.5-Coder 7B Q4");

p = M.parseModelId("anthropic/claude-sonnet-4.5");
assert.deepStrictEqual([p.vendor, p.name, p.variant], ["anthropic", "claude-sonnet-4.5", ""]);

assert.strictEqual(M.parseModelId("").name, "");
assert.strictEqual(M.parseModelId(null).id, "");

// fit: the big GGUF from the screenshot cannot fit 8 GB; the recommended 7B Q4 does; unknown stays unknown
let f = M.estimateFit("Qwen3-Coder-Next-80B", { vramGb: 8 });
assert.strictEqual(f.level, "too_large");
assert.ok(f.need > 50 && f.need < 60, "about 54 GB, got " + f.need);
assert.strictEqual(M.estimateFit("qwen2.5-coder:7b-instruct-q4_K_M", { vramGb: 8 }).level, "fits");
assert.strictEqual(M.estimateFit("gpt-oss:20b", { vramGb: 24 }).level, "fits");
assert.strictEqual(M.estimateFit("gpt-oss:20b", { vramGb: 16 }).level, "tight");
assert.strictEqual(M.estimateFit("some-cloud-model", { vramGb: 8 }).level, "unknown");
assert.strictEqual(M.estimateFit("llama3.1:8b", { vramGb: null }).level, "unknown");
assert.strictEqual(M.estimateFit("whatever", { vramGb: 8, sizeGb: 40 }).level, "too_large");   // server-reported size wins

// same numbers as vram.estimate_gb (python): 7B q4 at 16384 ctx
assert.strictEqual(M.estimateGb("qwen2.5-coder:7b-instruct-q4_K_M", 16384), 5.2);

// tags
assert.deepStrictEqual(M.tagsFor({ id: "meta/llama-3.3-70b:free" }), { free: true, code: false, reasoning: false });
assert.strictEqual(M.tagsFor({ id: "mistralai/devstral-small" }).code, true);
assert.strictEqual(M.tagsFor({ id: "deepseek/deepseek-r1" }).reasoning, true);
assert.strictEqual(M.tagsFor({ id: "x/y", price_in: 0, price_out: 0 }).free, true);

// formatting
assert.strictEqual(M.fmtCtx(131072), "131K");
assert.strictEqual(M.fmtCtx(1048576), "1M");
assert.strictEqual(M.fmtCtx(null), "");
assert.strictEqual(M.fmtPrice(2e-7, 8e-7), "$0.2/0.8");
assert.strictEqual(M.fmtPrice(null, null), "");

// prefs: recents are most-recent-first, de-duplicated, per provider; dismissals toggle
const P = M.Prefs;
P._save = () => {};
P.pushRecent("ollama", "a"); P.pushRecent("ollama", "b"); P.pushRecent("groq", "c"); P.pushRecent("ollama", "a");
assert.deepStrictEqual(P.recentFor("ollama"), ["a", "b"]);
P.dismiss("ollama", "a");
assert.ok(P.isDismissed("ollama", "a") && !P.isDismissed("ollama", "b"));
P.undismiss("ollama", "a");
assert.ok(!P.isDismissed("ollama", "a"));

console.log("model-utils tests passed");
