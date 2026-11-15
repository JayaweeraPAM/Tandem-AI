import re
from pathlib import Path

file_path = r"c:\Users\ASUS\Documents\local ai agent\agent.py"
content = Path(file_path).read_text(encoding="utf-8")

# 1. Replace imports and config/memory functions
header_pattern = re.compile(r"import os.*?# ── GUI Appearance ────────────────────────────────────────────────────────────\nctk\.set_appearance_mode\(\"Dark\"\)", re.DOTALL)
new_header = """import os
import threading
import datetime
from pathlib import Path
from typing import List, Tuple

import psutil
import customtkinter as ctk

from config import MODEL_NAME, MEMORY_ROOT
from utils import strip_ansi
from memory import load_memory, save_memory, memory_file
from telemetry import cpu_power_estimate, gpu_stats
from api_client import fetch_ollama_models_sync
from agent_core import start_agent_thread

# ── GUI Appearance ────────────────────────────────────────────────────────────
ctk.set_appearance_mode("Dark")"""
content = header_pattern.sub(new_header, content)

# Remove the memory and dom helpers
clean_dom_pattern = re.compile(r"# ──────────────────────────────────────────────────────────────────────────────\n#  Configuration.*?# ── DOM cleaner ───────────────────────────────────────────────────────────────\ndef _clean_dom.*?return html\n", re.DOTALL)
content = clean_dom_pattern.sub("", content)

# 2. Update telemetry calls
content = content.replace("self._cpu_power_estimate()", "cpu_power_estimate()")
content = content.replace("self._gpu_stats()", "gpu_stats()")

# Remove telemetry implementations
telem_pattern = re.compile(r"def _cpu_power_estimate\(self\).*?return 0, 0, 0, 0\.0", re.DOTALL)
content = telem_pattern.sub("# Hardware telemetry moved to telemetry.py", content)

# 3. Update Pipeline
pipeline_pattern = re.compile(r"def start_agent_pipeline\(self\):.*?def _cancel_plan\(self, modal\):\n        modal\.destroy\(\)\n        self\.log_terminal\(\"⚠️  Plan cancelled by user\.\"\)\n        self\.set_running\(False\)", re.DOTALL)
new_pipeline = """def start_agent_pipeline(self):
        goal = self.goal_input.get().strip()
        if not goal:
            return
        goal_type = self.goal_type_var.get()
        context_hints = self.context_hint_entry.get().strip()
        max_steps = int(self.max_steps_slider.get())
        self.current_goal = goal
        self.current_turns = []
        self.set_running(True)
        self.log_terminal(f"\\n🚀 Goal [{goal_type}]: {goal}")
        if context_hints:
            self.log_terminal(f"🛈 Context hints: {context_hints}")
        plan = [f"Step {i+1}: placeholder action" for i in range(max_steps)]
        self._show_plan_modal(plan, goal, max_steps, goal_type)

    def _show_plan_modal(self, plan: List[str], goal: str, max_steps: int, goal_type: str):
        modal = ctk.CTkToplevel(self)
        modal.title("Agent Plan Approval")
        modal.geometry("520x420")
        modal.transient(self)
        modal.grab_set()

        ctk.CTkLabel(modal, text="📋 Proposed Execution Plan",
                     font=ctk.CTkFont(size=15, weight="bold")).pack(pady=(12, 4))
        ctk.CTkLabel(modal, text=f"Goal: {goal[:80]}",
                     font=ctk.CTkFont(size=11), text_color="#8b949e").pack(pady=(0, 8))

        txt = ctk.CTkTextbox(modal, width=480, height=260,
                             font=ctk.CTkFont(family="Courier New", size=11),
                             corner_radius=12)
        txt.pack(padx=16, pady=4)
        for line in plan:
            txt.insert("end", line + "\\n")
        txt.configure(state="disabled")

        btn_frame = ctk.CTkFrame(modal, fg_color="transparent")
        btn_frame.pack(pady=10)

        ctk.CTkButton(btn_frame, text="✅ Approve & Run", width=140,
                      fg_color="#238636", hover_color="#2ea043",
                      command=lambda: self._approve_plan(modal, goal, max_steps, goal_type),
                      corner_radius=10).grid(row=0, column=0, padx=8)
        ctk.CTkButton(btn_frame, text="❌ Cancel", width=140,
                      fg_color="#da3633", hover_color="#f85149",
                      command=lambda: self._cancel_plan(modal),
                      corner_radius=10).grid(row=0, column=1, padx=8)

    def _approve_plan(self, modal, goal: str, max_steps: int, goal_type: str):
        modal.destroy()
        start_agent_thread(self, goal, max_steps, goal_type)

    def _cancel_plan(self, modal):
        modal.destroy()
        self.log_terminal("⚠️  Plan cancelled by user.")
        self.set_running(False)"""
content = pipeline_pattern.sub(new_pipeline, content)

# 4. Remove agent core implementations
core_impl_pattern = re.compile(r"def _build_system_prompt\(self\):.*?def _show_diff\(self, filepath: str\):", re.DOTALL)
content = core_impl_pattern.sub("def _show_diff(self, filepath: str):", content)

# 5. Remove browser action
browser_impl_pattern = re.compile(r"def _browser_action\(self, data: dict\) -> str:.*?def fetch_ollama_models\(self\):", re.DOTALL)
content = browser_impl_pattern.sub("def fetch_ollama_models(self):", content)

# 6. Update fetch models
fetch_pattern = re.compile(r"def fetch_ollama_models\(self\):.*?threading\.Thread\(target=task, daemon=True\)\.start\(\)", re.DOTALL)
new_fetch = """def fetch_ollama_models(self):
        def task():
            models = fetch_ollama_models_sync(timeout=2)
            if not models:
                models = [
                    "qwen3:8b",
                    "deepseek-coder:6.7b",
                    "qwen2.5vl:7b",
                    "llama3.1:8b-instruct-q5_K_M",
                    "qwen3.5:latest",
                    "qwen3.5:9b",
                    "deepseek-coder-v2:16b-lite-base-q3_K_S",
                    "deepseek-r1:8b-0528-qwen3-q4_K_M"
                ]
            self.after(0, lambda: self._update_model_menu(models))

        threading.Thread(target=task, daemon=True).start()"""
content = fetch_pattern.sub(new_fetch, content)

Path(file_path).write_text(content, encoding="utf-8")
print("Refactoring complete.")
