/* Presets and recommendations for the Agents panel. Everything you may want to tune is in this one object.

   presets[].roles[role]:  { kind: "local" | "cloud" }  -> the first enabled provider of that kind in providerOrder,
                           "same"                       -> Reviewer only: use the Planner's model.
   The model for a role is the first available one that matches modelPrefs[role] (and fits VRAM for local
   providers), else the first available model.
   recommended[role]: patterns for the "Recommended" section at the top of the model picker. */
window.AgentConfig = {
  presets: [
    { id: "local", label: "Local only", icon: "hard-drive", roles: { planner: { kind: "local" }, coder: { kind: "local" }, reviewer: "same" } },
    { id: "cloud", label: "Cloud only", icon: "cloud", roles: { planner: { kind: "cloud" }, coder: { kind: "cloud" }, reviewer: "same" } },
    { id: "hybrid", label: "Hybrid", icon: "layers", roles: { planner: { kind: "cloud" }, coder: { kind: "local" }, reviewer: "same" } },
  ],
  providerOrder: {
    local: ["llamacpp", "ollama", "lmstudio", "openai_compat"],
    cloud: ["openrouter", "nvidia", "groq", "gemini", "openai", "anthropic"],
  },
  modelPrefs: {
    planner: [/gpt-oss-120b|llama-3\.3-70b|qwen3-235b|deepseek-r1|claude|gemini-2\.5|gpt-4\.1|gpt-5/i, /70b|32b|instruct/i],
    coder: [/qwen2\.5-coder|qwen3-coder|devstral|codestral|deepseek-coder/i, /coder|code/i],
    reviewer: [/gpt-oss-120b|llama-3\.3-70b|claude|gemini-2\.5|gpt-4\.1|gpt-5/i],
  },
  recommended: {
    planner: [/gpt-oss-120b|llama-3\.3-70b|qwen3-235b|claude-(sonnet|opus)|gemini-2\.5-pro|gpt-4\.1|gpt-5/i],
    coder: [/qwen2\.5-coder|qwen3-coder|devstral|codestral/i],
    reviewer: [/gpt-oss-120b|llama-3\.3-70b|claude-(sonnet|opus)|gemini-2\.5-pro|gpt-4\.1|gpt-5/i],
  },
  /* the local Coder Tandem suggests when the current one will not fit (must match RECOMMENDED_CODER in webbridge.py) */
  recommendedCoder: "qwen2.5-coder:7b-instruct-q4_K_M",
};
