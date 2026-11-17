import os
from pathlib import Path
from paths import DATA_DIR

OLLAMA_URL = "http://127.0.0.1:11434/api/generate"

# Two model roles. MODEL_NAME stays as the shared default/fallback so nothing
# that already imports it breaks.
MODEL_NAME = "qwen3:8b"
BRAINSTORMING_MODEL_NAME = "gpt-oss:120b-cloud"   # thinking / planning
CODING_MODEL_NAME = "qwen2.5-coder:14b"           # implementation / tools

# Prompt window handed to Ollama. The agent's prompt carries the plan, the
# workspace tree and the last tool result, so 8k was tight late in a run.
NUM_CTX = 16384

# ── Design intelligence ───────────────────────────────────────────────────
# The ui-ux-pro-max skill supplies the concrete design system (palette, font
# pairing, motion spec) for each build. It ships with the app (skills/ui-ux-pro-max, MIT, see BUNDLED.txt);
# a copy in ~/.claude/skills is used only if the bundled one is missing. On/off: Settings > Design.
UIUX_SKILL_BUNDLED = Path(__file__).resolve().parent / "skills" / "ui-ux-pro-max"
UIUX_SKILL_DIR = (UIUX_SKILL_BUNDLED if (UIUX_SKILL_BUNDLED / "scripts" / "search.py").is_file()
                  else Path.home() / ".claude" / "skills" / "ui-ux-pro-max")

# ── Workspace ─────────────────────────────────────────────────────────────
# Every launch gets its own empty build folder, so a run never starts on top
# of the last one and never writes into the agent's own source directory.
WORKSPACE_ROOT = Path.home() / "Documents" / "AI Agent Builds"

MEMORY_ROOT = DATA_DIR / "memories"
MEMORY_ROOT.mkdir(parents=True, exist_ok=True)
