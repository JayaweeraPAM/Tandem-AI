/* Presets and recommendations for the Agents panel. Everything you may want to tune is in this one object.

   presets[].roles[role]:  { kind: "local" | "cloud" }  -> the first enabled provider of that kind in providerOrder,
                           { kind, provider, model }    -> exactly that model
                           "same"                       -> Reviewer only: use the Planner's model.
   free: true              -> only free models (OpenRouter ":free"), the best first by freeRanking[role].
   The model for a role is the first available one that matches modelPrefs[role] (and fits VRAM for local
   providers), else the first available model.
   recommended[role]: patterns for the "Recommended" section at the top of the model picker. */
window.AgentConfig = {
  presets: [
    { id: "default", label: "Default", icon: "star", roles: {      // exact models: the same as DEFAULT_MODELS in settings.py
      planner: { kind: "cloud", provider: "openrouter", model: "nvidia/nemotron-3.5-lightning:free" },
      coder: { kind: "cloud", provider: "freepi", model: "deepseek-v4.1-flash" },
      reviewer: { kind: "cloud", provider: "openrouter", model: "nvidia/nemotron-3.5-super-vl:free" } } },
    { id: "local", label: "Local", icon: "hard-drive", roles: { planner: { kind: "local" }, coder: { kind: "local" }, reviewer: "same" } },
    { id: "cloud", label: "Cloud", icon: "cloud", roles: { planner: { kind: "cloud", free: true }, coder: { kind: "cloud", free: true }, reviewer: "same" } },
    { id: "hybrid", label: "Hybrid", icon: "layers", roles: { planner: { kind: "cloud", free: true }, coder: { kind: "local" }, reviewer: "same" } },
  ],
  providerOrder: {
    local: ["llamacpp", "ollama", "lmstudio", "openai_compat"],
    cloud: ["openrouter", "orcarouter", "nvidia", "groq", "gemini", "openai", "anthropic"],
  },
  modelPrefs: {
    planner: [/gpt-oss-120b|llama-3\.3-70b|qwen3-235b|deepseek-r1|claude|gemini-2\.5|gpt-4\.1|gpt-5/i, /70b|32b|instruct/i],
    coder: [/qwen2\.5-coder|qwen3-coder|devstral|codestral|deepseek-coder/i, /coder|code/i],
    reviewer: [/gpt-oss-120b|llama-3\.3-70b|claude|gemini-2\.5|gpt-4\.1|gpt-5/i],
  },
  /* Best free models first. A model matching an earlier pattern beats a later one; the rest are ordered by size,
     then context length. Free lists change often, so this ranks families, not exact ids. The Coder runs through
     Claude Code, which needs tool calling: strong tool-capable coders come first. */
  freeRanking: {
    planner: [/nemotron-3\.5.*(ultra|super)|deepseek-v4|deepseek-r1(?!-distill)|deepseek-v3|qwen3-235b|gpt-oss-120b|kimi-k2|glm-4\.[5-9]|llama-3\.3-70b/i, /qwen3-(next|32b|30b)|gemini|mistral-(large|medium)|nemotron.*(ultra|super)|gpt-oss-20b/i, /70b|72b|32b/i],
    coder: [/deepseek-v4|qwen3-coder|devstral|kimi-k2|glm-4\.[5-9]/i, /qwen-?2\.5-coder|codestral|gpt-oss-120b|deepseek-(chat|v3)/i, /gpt-oss|qwen3|llama-3\.3-70b/i],
  },
  recommended: {
    planner: [/nemotron-3\.5.*super|deepseek-v4|gpt-oss-120b|llama-3\.3-70b|qwen3-235b|claude-(sonnet|opus)|gemini-2\.5-pro|gpt-4\.1|gpt-5/i],
    coder: [/deepseek-v4|qwen2\.5-coder|qwen3-coder|devstral|codestral/i],
    reviewer: [/nemotron-3\.5.*super|deepseek-v4|gpt-oss-120b|llama-3\.3-70b|claude-(sonnet|opus)|gemini-2\.5-pro|gpt-4\.1|gpt-5/i],
  },
  /* the local Coder Tandem suggests when the current one will not fit (must match RECOMMENDED_CODER in webbridge.py) */
  recommendedCoder: "qwen2.5-coder:7b-instruct-q4_K_M",
};
