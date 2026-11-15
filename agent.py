# -*- coding: utf-8 -*-
"""Tandem AI — upgraded UI — Layout-fixed version

Fixes applied:
- Input bar: 2-row stacked layout so controls aren't crammed on one line
- Terminal textbox gets row weight so it fills the tab properly
- Sidebar uses CTkScrollableFrame to prevent clipping at bottom
- Sparkline height reduced, telemetry labels get explicit text_color
- File tree auto-populates on launch
- Proper grid_columnconfigure weights for goal entry
"""

import os
import threading
import datetime
from pathlib import Path
from typing import List

import psutil
import customtkinter as ctk

import paths
import redact as _redact
from config import (MEMORY_ROOT, BRAINSTORMING_MODEL_NAME,
                    CODING_MODEL_NAME, WORKSPACE_ROOT, UIUX_SKILL_DIR)
from utils import strip_ansi
from memory import load_memory, save_memory, memory_file
from telemetry import cpu_power_estimate, gpu_stats, gpu_snapshot, cpu_temperature
import llm
import settings as _settings
from role_panel import RolePanel
from plan_panel import PlanSection
from diff_view import DiffPanel
from ui_kit import Badge, Collapsible, Sparkline, fmt_duration, fmt_tokens
from agent_core import (start_agent_thread, start_planning_thread, brief_summary,
                        fallback_plan)
from ai_output import StepFeed
import design_intel
from tools import parse_tool_call
import theme as T

# ── GUI Appearance ────────────────────────────────────────────────────────────
ctk.set_appearance_mode("Dark")
ctk.set_default_color_theme("blue")


def new_build_workspace() -> Path:
    """An empty, timestamped build folder for this launch.

    Timestamped rather than wiped: the workspace is guaranteed empty at launch
    without ever deleting a previous build. Use "Browse Workspace Folder" to
    point the agent at an existing project instead.
    """
    WORKSPACE_ROOT.mkdir(parents=True, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    path = WORKSPACE_ROOT / f"build-{stamp}"
    suffix = 2
    while path.exists():                    # two launches in the same second
        path = WORKSPACE_ROOT / f"build-{stamp}-{suffix}"
        suffix += 1
    path.mkdir(parents=True)
    return path

SIDEBAR_W = 300                # left sidebar width
RIGHT_PANEL_W = 340            # fixed width of the plan / run-settings column
NARROW_BELOW = 1200            # below this window width the column becomes a drawer


# ╔══════════════════════════════════════════════════════════════════════════════
# ║  MAIN GUI
# ╚══════════════════════════════════════════════════════════════════════════════

class AgentGUI(ctk.CTk):
    def __init__(self):
        super().__init__()
        _redact.refresh()
        _redact.install_logging_filter()
        self.title("Tandem AI — Workspace")
        self.geometry("1500x900")
        self.resizable(True, True)

        # ── State ──────────────────────────────────────────────────────────
        # A fresh empty folder per launch. Using os.getcwd() meant every run
        # started on top of the agent's own source tree, so the workspace was
        # never empty and builds landed next to the .py files.
        self.current_workspace_path: str = str(new_build_workspace())
        self.session_history: List[str] = []
        self.current_turns: List[str] = []
        self.current_goal: str = ""
        self._agent_running: bool = False
        self._stop_requested: bool = False
        self._scroll_locked: bool = False
        self._active_tool: str = ""
        self._session_start = None
        self._token_counter: int = 0
        self._power_history: List[float] = []
        # Set by the tool layer; gates the 'complete' tool for web builds.
        self.verify_state: dict = {"ok": False, "rejections": 0, "errors": [], "built": False}
        self.require_verification: bool = False
        # Produced by the brainstorming model, consumed by the coding model.
        self.plan_brief: dict = {}
        # Brainstorming + approval cards already on the timeline, so the coding
        # steps can carry on numbering from where they left off.
        self._timeline_phase_steps: int = 0

        # ── Build ──────────────────────────────────────────────────────────
        self._build_layout()
        self.update_hardware_telemetry()
        self.refresh_memory_panel()
        self.refresh_file_tree()          # auto-populate on launch
        self.role_panel.probe_async()     # status dots + model lists, off the UI thread
        self._check_vram()

        self.log_terminal("=== Tandem AI — Console Initialized ===")
        for note in paths.migration_notes:
            self.log_terminal(f"Migration : {note}")
        self.log_terminal(f"Workspace : {self.current_workspace_path}  (new, empty)")
        self.log_terminal(f"Memory DB : {MEMORY_ROOT}")
        if design_intel.is_available():
            self.log_terminal("Design    : ui-ux-pro-max catalogue loaded "
                              "(palette, type pairing and motion per build)")
        # Optional skill: when absent the built-in design prompt is used, silently.
        self.log_terminal("Ready.\n")

        # ── Shortcuts ──────────────────────────────────────────────────────
        self.bind_all("<Control-Return>", lambda e: self.start_agent_pipeline())
        self.bind_all("<Escape>", lambda e: self.request_stop())
        self.bind_all("<Control-k>", lambda e: self.clear_log())

    # ══════════════════════════════════════════════════════════════════════
    #  LAYOUT
    # ══════════════════════════════════════════════════════════════════════
    def _build_layout(self):
        self.configure(fg_color=T.BG_APP)
        self.grid_columnconfigure(0, weight=0, minsize=SIDEBAR_W)   # sidebar
        self.grid_columnconfigure(1, weight=1)                      # centre tabs
        self.grid_rowconfigure(0, weight=0)                         # header
        self.grid_rowconfigure(1, weight=1)                         # work area
        self.grid_rowconfigure(2, weight=0)                         # footer

        self._build_header()
        self._build_sidebar()
        self._build_center_panel()
        self.center_tabs.set("AI Agent Mode")      # default page on launch
        self._build_footer()

    # ── Header bar ─────────────────────────────────────────────────────────
    def _build_header(self):
        wrap = ctk.CTkFrame(self, fg_color=T.BG_SIDE, corner_radius=0)
        wrap.grid(row=0, column=0, columnspan=2, sticky="ew")
        wrap.grid_columnconfigure(0, weight=1)
        hdr = ctk.CTkFrame(wrap, fg_color="transparent", height=52)
        hdr.grid(row=0, column=0, sticky="ew", padx=16)
        hdr.grid_propagate(False)
        hdr.grid_columnconfigure(1, weight=1)
        ctk.CTkFrame(wrap, height=1, fg_color=T.BORDER, corner_radius=0).grid(row=1, column=0, sticky="ew")

        logo = ctk.CTkFrame(hdr, fg_color="transparent")
        logo.grid(row=0, column=0, sticky="w", pady=10)
        ctk.CTkLabel(logo, text="\u2b22", text_color=T.BLUE,
                     font=ctk.CTkFont(size=22)).pack(side="left", padx=(0, 8))
        ctk.CTkLabel(logo, text="TANDEM AI", text_color=T.TEXT,
                     font=ctk.CTkFont(family=T.ui_family(), size=16, weight="bold")).pack(side="left")

        right = ctk.CTkFrame(hdr, fg_color="transparent")
        right.grid(row=0, column=2, sticky="e")
        self.hdr_state = Badge(right, "Idle", T.TEXT_TERT, dot=True)
        self.hdr_state.pack(side="left", padx=4)
        self.hdr_agents = Badge(right, "3 Agents Online", T.GREEN, dot=True)
        self.hdr_agents.pack(side="left", padx=4)
        self.hdr_workspace = Badge(right, "Workspace", T.BLUE)
        self.hdr_workspace.configure(cursor="hand2")
        self.hdr_workspace.bind("<Button-1>", lambda e: self.browse_workspace_folder())
        self.hdr_workspace.pack(side="left", padx=4)
        ctk.CTkButton(right, text="\u2699", width=34, height=30, corner_radius=8,
                      fg_color=T.BG_ELEV_2, hover_color=T.BG_HOVER, text_color=T.TEXT_SEC,
                      font=ctk.CTkFont(size=16), command=self.open_settings).pack(side="left", padx=(8, 0))
        self._refresh_header()

    def agents_online(self):
        """Agents whose provider is enabled and passed its last connection check."""
        cfgs = llm.configs()
        n = 0
        for role in _settings.ROLES:
            pid = llm.resolve_role(role)["provider"]
            c = cfgs.get(pid)
            if c and c.enabled and llm.status.get(pid, ("",))[0] == "ok":
                n += 1
        return n

    def _refresh_header(self):
        try:
            n = self.agents_online()
            self.hdr_agents.set(f"{n} Agent{'s' if n != 1 else ''} Online",
                                T.GREEN if n == len(_settings.ROLES) else (T.ORANGE if n else T.RED))
            self.hdr_workspace.set("Workspace \u00b7 " + os.path.basename(self.current_workspace_path), T.BLUE)
        except Exception:
            pass

    _STATUS_TO_STATE = {"Running": "running", "Planning": "running", "Preflight": "running",
                        "Awaiting approval": "awaiting", "Complete": "completed", "Failed": "failed",
                        "Stopped": "cancelled", "Blocked": "failed", "Not started": "idle",
                        "Idle": "idle"}

    # ── Sidebar ───────────────────────────────────────────────────────────
    def _build_sidebar(self):
        # Outer fixed-width container
        sb_outer = ctk.CTkFrame(self, width=SIDEBAR_W, corner_radius=0, fg_color=T.BG_SIDE)
        sb_outer.grid(row=1, column=0, rowspan=2, sticky="nsew")
        sb_outer.grid_propagate(False)
        sb_outer.grid_rowconfigure(0, weight=1)
        sb_outer.grid_columnconfigure(0, weight=1)

        # Inner scrollable frame so nothing gets clipped
        sb = ctk.CTkScrollableFrame(sb_outer, fg_color=T.BG_SIDE, scrollbar_button_color="#222230",
                                     scrollbar_button_hover_color="#333340")
        sb.grid(row=0, column=0, sticky="nsew")
        self.sidebar = sb

        # ── Branding ─────────────────────────────────────────────────────
        
        # ── Model configuration ──────────────────────────────────────────
        # Two independent roles: one model does the thinking, one does the work.
        ctk.CTkLabel(sb, text="AGENTS", font=ctk.CTkFont(family=T.ui_family(), size=10, weight="bold"),
                     text_color=T.TEXT_TERT).pack(anchor="w", padx=16, pady=(14, 2))

        self.role_panel = RolePanel(sb, on_warn=self._check_vram)
        self.role_panel.pack(fill="x")
        self.vram_warn_lbl = ctk.CTkLabel(sb, text="", justify="left", wraplength=240,
                                          font=ctk.CTkFont(size=10), text_color="#FF9F0A")
        self.vram_warn_lbl.pack(anchor="w", padx=14, pady=(2, 0))

        # Run control, always one click away
        self.stop_btn = ctk.CTkButton(sb, text="\u25a0  Stop agent", height=32,
                                      fg_color=T.BG_ELEV, hover_color="#3A1E22",
                                      border_width=1, border_color=T.BORDER_ERR, text_color=T.RED,
                                      font=ctk.CTkFont(family=T.ui_family(), size=12, weight="bold"),
                                      corner_radius=10, command=self.request_stop)
        self.stop_btn.pack(fill="x", padx=14, pady=(8, 4))

        # ── System performance ───────────────────────────────────────────
        perf = Collapsible(sb, "System performance", key="perf")
        perf.pack(fill="x", padx=12, pady=(10, 2))
        grid = ctk.CTkFrame(perf.body, fg_color="transparent")
        grid.pack(fill="x", pady=(4, 0))
        grid.grid_columnconfigure((0, 1), weight=1, uniform="m")
        self.metrics = {}
        for i, (key, title, colour) in enumerate((("cpu", "CPU", T.PLANNER), ("gpu", "GPU", T.CODER),
                                                  ("vram", "VRAM", T.ORANGE), ("ram", "RAM", T.REVIEWER))):
            card = ctk.CTkFrame(grid, fg_color=T.BG_ELEV, corner_radius=10, border_width=1,
                                border_color=T.BORDER)
            card.grid(row=i // 2, column=i % 2, sticky="ew", padx=3, pady=3)
            top = ctk.CTkFrame(card, fg_color="transparent")
            top.pack(fill="x", padx=8, pady=(6, 0))
            ctk.CTkLabel(top, text=title, text_color=T.TEXT_TERT,
                         font=ctk.CTkFont(family=T.ui_family(), size=10, weight="bold")).pack(side="left")
            val = ctk.CTkLabel(top, text="0%", text_color=T.TEXT,
                               font=ctk.CTkFont(family=T.mono_family(), size=12, weight="bold"))
            val.pack(side="right")
            bar = ctk.CTkProgressBar(card, height=4, progress_color=colour, fg_color=T.BG_ELEV_2)
            bar.set(0)
            bar.pack(fill="x", padx=8, pady=(4, 2))
            spark = Sparkline(card, colour=colour, height=24, fixed_max=100)
            spark.pack(fill="x", padx=8, pady=(0, 7))
            self.metrics[key] = {"val": val, "bar": bar, "spark": spark, "colour": colour}
        pw = ctk.CTkFrame(perf.body, fg_color=T.BG_ELEV, corner_radius=10, border_width=1,
                          border_color=T.BORDER)
        pw.pack(fill="x", padx=3, pady=(3, 4))
        row = ctk.CTkFrame(pw, fg_color="transparent")
        row.pack(fill="x", padx=8, pady=(6, 0))
        row.grid_columnconfigure((0, 1, 2), weight=1)
        self.temp_gpu_lbl = ctk.CTkLabel(row, text="GPU  --", text_color=T.TEXT_SEC, anchor="w",
                                         font=ctk.CTkFont(family=T.mono_family(), size=11))
        self.temp_gpu_lbl.grid(row=0, column=0, sticky="w")
        self.temp_cpu_lbl = ctk.CTkLabel(row, text="CPU  --", text_color=T.TEXT_SEC, anchor="w",
                                         font=ctk.CTkFont(family=T.mono_family(), size=11))
        self.temp_cpu_lbl.grid(row=0, column=1, sticky="w")
        self.power_lbl = ctk.CTkLabel(row, text="0.0 W", text_color=T.ORANGE, anchor="e",
                                      font=ctk.CTkFont(family=T.mono_family(), size=12, weight="bold"))
        self.power_lbl.grid(row=0, column=2, sticky="e")
        ctk.CTkLabel(pw, text="TEMPERATURE \u00b7 POWER", text_color=T.TEXT_TERT, anchor="w",
                     font=ctk.CTkFont(family=T.ui_family(), size=9, weight="bold")
                     ).pack(fill="x", padx=8)
        self.power_spark = Sparkline(pw, colour=T.ORANGE, height=26)
        self.power_spark.pack(fill="x", padx=8, pady=(2, 7))

        # ── Workspace files ───────────────────────────────────────────────
        def files_tools(parent):
            f = ctk.CTkFrame(parent, fg_color="transparent")
            for text, cmd in (("\u21bb", self.refresh_file_tree), ("\U0001F4C1", self.browse_workspace_folder)):
                ctk.CTkButton(f, text=text, width=26, height=22, corner_radius=6, fg_color="transparent",
                              hover_color=T.BG_HOVER, text_color=T.TEXT_SEC, font=ctk.CTkFont(size=12),
                              command=cmd).pack(side="left", padx=1)
            return f
        files = Collapsible(sb, "Workspace files", key="files", right=files_tools)
        files.pack(fill="x", padx=12, pady=(10, 2))
        self.workspace_lbl = ctk.CTkLabel(files.body, text=f"\u25a3 {os.path.basename(self.current_workspace_path)}",
                                          anchor="w", text_color=T.BLUE,
                                          font=ctk.CTkFont(family=T.ui_family(), size=12, weight="bold"))
        self.workspace_lbl.pack(fill="x", padx=4, pady=(4, 2))
        self.file_tree = ctk.CTkScrollableFrame(files.body, height=240, fg_color=T.BG_ELEV, corner_radius=10,
                                                border_width=1, border_color=T.BORDER,
                                                scrollbar_button_color="#222230",
                                                scrollbar_button_hover_color="#333340")
        self.file_tree.pack(fill="x", padx=2, pady=2)

        # ── Folder memory ─────────────────────────────────────────────────
        memory = Collapsible(sb, "Folder memory", key="memory", open_default=False)
        memory.pack(fill="x", padx=12, pady=(10, 2))
        mem_frame = ctk.CTkFrame(memory.body, fg_color=T.BG_ELEV, corner_radius=10,
                                 border_width=1, border_color=T.BORDER)
        mem_frame.pack(fill="x", padx=2, pady=(4, 2))
        mono = ctk.CTkFont(family=T.mono_family(), size=11)
        self.mem_sessions_lbl = ctk.CTkLabel(mem_frame, text="Sessions : 0", font=mono, text_color=T.PLANNER)
        self.mem_sessions_lbl.pack(anchor="w", padx=10, pady=(7, 1))
        self.mem_files_lbl = ctk.CTkLabel(mem_frame, text="Files logged: 0", font=mono, text_color=T.PLANNER)
        self.mem_files_lbl.pack(anchor="w", padx=10, pady=1)
        self.mem_facts_lbl = ctk.CTkLabel(mem_frame, text="Facts: 0", font=mono, text_color=T.REVIEWER)
        self.mem_facts_lbl.pack(anchor="w", padx=10, pady=(1, 2))
        self.mem_last_lbl = ctk.CTkLabel(mem_frame, text="Last goal: \u2014", font=ctk.CTkFont(size=10),
                                         text_color=T.TEXT_TERT, wraplength=240, justify="left")
        self.mem_last_lbl.pack(anchor="w", padx=10, pady=(2, 6))
        self.facts_container = ctk.CTkFrame(mem_frame, fg_color="transparent")
        self.facts_container.pack(fill="x", padx=6, pady=(0, 6))
        self._refresh_facts_ui()

        btn_row = ctk.CTkFrame(memory.body, fg_color="transparent")
        btn_row.pack(fill="x", padx=2, pady=4)
        btn_row.grid_columnconfigure((0, 1), weight=1)
        ctk.CTkButton(btn_row, text="Clear memory", height=28, fg_color=T.BG_ELEV, hover_color="#3A1E22",
                      border_width=1, border_color=T.BORDER_ERR, text_color=T.RED,
                      font=ctk.CTkFont(size=11), corner_radius=8,
                      command=self.clear_folder_memory).grid(row=0, column=0, padx=(0, 3), sticky="ew")
        ctk.CTkButton(btn_row, text="View sessions", height=28, fg_color=T.BG_ELEV_2, hover_color=T.BG_HOVER,
                      border_width=1, border_color=T.BORDER, text_color=T.TEXT_SEC,
                      font=ctk.CTkFont(size=11), corner_radius=8,
                      command=self.view_memory_sessions).grid(row=0, column=1, padx=(3, 0), sticky="ew")
        fact_row = ctk.CTkFrame(memory.body, fg_color="transparent")
        fact_row.pack(fill="x", padx=2, pady=(2, 4))
        fact_row.grid_columnconfigure(0, weight=1)
        self.fact_entry = ctk.CTkEntry(fact_row, placeholder_text="Add a memory fact\u2026", height=28,
                                       font=ctk.CTkFont(size=11), corner_radius=8,
                                       fg_color=T.BG_ELEV_2, border_color=T.BORDER)
        self.fact_entry.grid(row=0, column=0, sticky="ew", padx=(0, 4))
        self.fact_entry.bind("<Return>", lambda e: self.add_fact())
        ctk.CTkButton(fact_row, text="Add", width=40, height=28, font=ctk.CTkFont(size=11),
                      corner_radius=8, command=self.add_fact).grid(row=0, column=1)

        # ── Status ────────────────────────────────────────────────────────
        self.active_tool_lbl = ctk.CTkLabel(sb, text="", anchor="w", font=ctk.CTkFont(size=11),
                                            text_color=T.ORANGE)
        self.active_tool_lbl.pack(fill="x", padx=16, pady=(8, 0))
        self.status_lbl = ctk.CTkLabel(sb, text="\u25cf SYSTEM READY", anchor="w", text_color=T.GREEN,
                                       font=ctk.CTkFont(size=11, weight="bold"))
        self.status_lbl.pack(fill="x", padx=16, pady=(2, 14))

    def open_settings(self):
        """Settings window (providers, keys, models). Single instance."""
        win = getattr(self, "_settings_win", None)
        if win is not None and win.winfo_exists():
            win.focus_force()
            return
        from settings_ui import SettingsWindow
        self._settings_win = SettingsWindow(self, on_change=self._providers_changed)

    def _providers_changed(self):
        """Provider/model data changed in Settings: redraw the role panel."""
        self.role_panel.refresh()

    def _sep(self, parent):
        """Draw a thin horizontal separator."""
        ctk.CTkFrame(parent, height=1, fg_color="#21262d").pack(fill="x", padx=14, pady=6)

    # ══════════════════════════════════════════════════════════════════════
    #  MODEL ROLES
    #  The agent asks for a role, never for a specific model. The two roles
    #  are independent: changing one leaves the other alone.
    # ══════════════════════════════════════════════════════════════════════

    def get_brainstorming_model(self) -> str:
        """The model that analyses, brainstorms and plans."""
        return llm.resolve_role("planner")["model"] or BRAINSTORMING_MODEL_NAME

    def get_coding_model(self) -> str:
        """The model that writes files, runs commands and drives the browser."""
        return llm.resolve_role("coder")["model"] or CODING_MODEL_NAME

    # ── Centre tabbed panel ───────────────────────────────────────────────
    def _build_center_panel(self):
        center = ctk.CTkTabview(self, fg_color=T.BG_APP,
                                segmented_button_fg_color=T.BG_ELEV,
                                segmented_button_selected_color=T.BLUE,
                                segmented_button_selected_hover_color="#3B9BFF",
                                segmented_button_unselected_color=T.BG_ELEV,
                                segmented_button_unselected_hover_color=T.BG_HOVER,
                                text_color=T.TEXT, corner_radius=12)
        try:   # bigger, bolder tab buttons so navigation reads at a glance
            center._segmented_button.configure(height=34, font=ctk.CTkFont(
                family=T.ui_family(), size=12, weight="bold"))
        except Exception:
            pass
        center.grid(row=1, column=1, sticky="nsew", padx=(8, 12), pady=(8, 4))
        center.add("AI Agent Mode")      # default page
        center.add("Terminal")
        center.add("Editor")
        center.add("Diff View")
        self.center_tabs = center

        # ── Terminal Tab ─────────────────────────────────────────────────
        term_frame = center.tab("Terminal")
        term_frame.grid_columnconfigure(0, weight=1)
        # row 0 = input row 1 (goal type + goal entry)
        # row 1 = input row 2 (context + slider label + slider + execute)
        # row 2 = terminal header
        # row 3 = terminal box  ← gets weight
        term_frame.grid_rowconfigure(3, weight=1)

        # --- Input row 1: goal type + goal entry --------------------------
        inp1 = ctk.CTkFrame(term_frame, fg_color="transparent")
        inp1.grid(row=0, column=0, sticky="ew", pady=(0, 4))
        inp1.grid_columnconfigure(1, weight=1)   # goal entry stretches

        self.goal_type_var = ctk.StringVar(value="Write code")
        self.goal_type_menu = ctk.CTkOptionMenu(
            inp1, values=["Write code", "Fix bug", "Refactor", "Research", "Web Design"],
            variable=self.goal_type_var, width=130, height=38,
            font=ctk.CTkFont(family=T.ui_family(), size=12),
            fg_color=T.BG_ELEV_2, button_color=T.BG_ELEV_2,
            button_hover_color=T.BG_HOVER, text_color=T.TEXT,
            dropdown_fg_color=T.BG_ELEV_2, dropdown_text_color=T.TEXT,
            dropdown_hover_color=T.BG_HOVER, corner_radius=10)
        self.goal_type_menu.grid(row=0, column=0, padx=(0, 6), sticky="w")

        self.goal_input = ctk.CTkEntry(
            inp1, placeholder_text="Enter orchestration goal…",
            height=38, font=ctk.CTkFont(family=T.ui_family(), size=13),
            fg_color=T.BG_ELEV_2, border_color=T.BORDER, text_color=T.TEXT,
            placeholder_text_color=T.TEXT_TERT, corner_radius=10)
        self.goal_input.grid(row=0, column=1, sticky="ew", padx=(0, 6))
        self.goal_input.bind("<Return>", lambda e: self.start_agent_pipeline())

        self.run_btn = ctk.CTkButton(
            inp1, text="▶ EXECUTE", width=120, height=38,
            font=ctk.CTkFont(family=T.ui_family(), size=13, weight="bold"),
            fg_color=T.BLUE, hover_color="#3B9BFF",
            command=self.start_agent_pipeline,
            corner_radius=10)
        self.run_btn.grid(row=0, column=2, sticky="e")

        # --- Input row 2: context hints + steps slider --------------------
        inp2 = ctk.CTkFrame(term_frame, fg_color="transparent")
        inp2.grid(row=1, column=0, sticky="ew", pady=(0, 6))
        inp2.grid_columnconfigure(0, weight=1)

        self.context_hint_entry = ctk.CTkEntry(
            inp2, placeholder_text="Context hints (e.g. Python Flask, React, …)",
            height=32, font=ctk.CTkFont(family=T.ui_family(), size=12),
            fg_color=T.BG_ELEV_2, border_color=T.BORDER, text_color=T.TEXT,
            placeholder_text_color=T.TEXT_TERT, corner_radius=10)
        self.context_hint_entry.grid(row=0, column=0, sticky="ew", padx=(0, 8))

        self.tier_var = ctk.StringVar()
        self.tier_menu_term = self._tier_menu(inp2, width=120, height=32)
        self.tier_menu_term.grid(row=0, column=1, padx=(0, 4))
        self._mode_menu(inp2, width=170, height=32).grid(row=0, column=2, padx=(0, 4))

        # --- Terminal header row ------------------------------------------
        hdr = ctk.CTkFrame(term_frame, fg_color="transparent")
        hdr.grid(row=2, column=0, sticky="ew", pady=(2, 2))
        hdr.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(hdr, text="Terminal", text_color=T.TEXT,
                     font=ctk.CTkFont(family=T.ui_family(), size=14, weight="bold")
                     ).grid(row=0, column=0, sticky="w", padx=(2, 0))

        self.scroll_lock_btn = ctk.CTkButton(
            hdr, text="🔒 Auto-scroll", width=100, height=24,
            fg_color=T.BG_ELEV, hover_color=T.BG_HOVER, text_color=T.TEXT_SEC,
            border_width=1, border_color=T.BORDER,
            font=ctk.CTkFont(size=10),
            command=self.toggle_scroll_lock,
            corner_radius=8)
        self.scroll_lock_btn.grid(row=0, column=1, sticky="e", padx=(4, 0))

        ctk.CTkButton(hdr, text="Clear", width=60, height=24,
                      fg_color=T.BG_ELEV, hover_color=T.BG_HOVER, text_color=T.TEXT_SEC,
                      border_width=1, border_color=T.BORDER,
                      font=ctk.CTkFont(size=10),
                      command=self.clear_log,
                      corner_radius=8).grid(row=0, column=2, sticky="e", padx=(4, 0))

        # --- Terminal textbox (row 3, gets all the space) -----------------
        self.terminal_box = ctk.CTkTextbox(
            term_frame,
            font=ctk.CTkFont(family=T.mono_family(), size=12),
            text_color=T.TEXT, fg_color=T.BG_ELEV,
            border_color=T.BORDER, border_width=1,
            corner_radius=T.R_CARD)
        self.terminal_box.grid(row=3, column=0, sticky="nsew", pady=(2, 0))
        self._setup_terminal_tags()

        # ── Editor Tab ───────────────────────────────────────────────────
        editor_frame = center.tab("Editor")
        editor_frame.grid_rowconfigure(0, weight=1)
        editor_frame.grid_columnconfigure(0, weight=1)

        ehead = ctk.CTkFrame(editor_frame, fg_color="transparent")
        ehead.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        ehead.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(ehead, text="Editor", text_color=T.TEXT,
                     font=ctk.CTkFont(family=T.ui_family(), size=14, weight="bold")
                     ).grid(row=0, column=0, padx=(2, 12))
        self.editor_path_lbl = ctk.CTkLabel(ehead, text="No file open", anchor="w",
                                            font=ctk.CTkFont(family=T.mono_family(), size=11),
                                            text_color=T.TEXT_TERT)
        self.editor_path_lbl.grid(row=0, column=1, sticky="w")
        self.editor_dirty_lbl = Badge(ehead, "Unsaved", T.ORANGE, dot=True, size=10)
        self.editor_dirty_lbl.grid(row=0, column=2, padx=6)
        self.editor_dirty_lbl.grid_remove()
        save_btn = ctk.CTkButton(ehead, text="Save  (Ctrl+S)", width=120, height=28,
                                 fg_color=T.BLUE, hover_color="#3B9BFF",
                                 font=ctk.CTkFont(family=T.ui_family(), size=11, weight="bold"),
                                 command=self.save_editor_content, corner_radius=8)
        save_btn.grid(row=0, column=3, padx=(4, 2))

        self.editor_box = ctk.CTkTextbox(
            editor_frame,
            font=ctk.CTkFont(family=T.mono_family(), size=12),
            text_color=T.TEXT, fg_color=T.BG_ELEV,
            border_color=T.BORDER, border_width=1, wrap="none",
            corner_radius=T.R_CARD)
        self.editor_box.grid(row=1, column=0, sticky="nsew")
        editor_frame.grid_rowconfigure(1, weight=1)
        self._editor_loaded = ""
        self.editor_box._textbox.bind("<KeyRelease>", lambda e: self._editor_check_dirty(), add="+")
        self.editor_box._textbox.bind("<Control-s>", lambda e: (self.save_editor_content(), "break")[1])

        # ── AI Agent Mode Tab ────────────────────────────────────────────
        # Centre: chat feed with the composer docked under it. Right (340 px): the plan on
        # top, run settings below. Each pane scrolls on its own; the page itself never does.
        ai_frame = center.tab("AI Agent Mode")
        ai_frame.configure(fg_color=T.BG_APP)
        ai_frame.grid_rowconfigure(0, weight=1)
        ai_frame.grid_columnconfigure(0, weight=1)
        ai_frame.grid_columnconfigure(1, weight=0)
        self._ai_frame = ai_frame

        mid = ctk.CTkFrame(ai_frame, fg_color="transparent")
        mid.grid(row=0, column=0, sticky="nsew")
        mid.grid_rowconfigure(1, weight=1)
        mid.grid_columnconfigure(0, weight=1)

        # Toolbar: run status on the left, controls on the right.
        ai_bar = ctk.CTkFrame(mid, fg_color="transparent", height=38)
        ai_bar.grid(row=0, column=0, sticky="ew", padx=2, pady=(2, 8))
        ai_bar.grid_columnconfigure(2, weight=1)

        ctk.CTkLabel(ai_bar, text="Execution timeline", text_color=T.TEXT,
                     font=ctk.CTkFont(family=T.ui_family(), size=15, weight="bold")
                     ).grid(row=0, column=0, sticky="w", padx=(4, 14))
        self.ai_status_lbl = ctk.CTkLabel(
            ai_bar, text="Idle", anchor="w", text_color=T.TEXT_SEC,
            font=ctk.CTkFont(family=T.ui_family(), size=12, weight="bold"))
        self.ai_status_lbl.grid(row=0, column=1, sticky="w", padx=(0, 10))

        self.ai_meta_lbl = ctk.CTkLabel(
            ai_bar, text="", anchor="w", text_color=T.TEXT_TERT,
            font=ctk.CTkFont(family=T.ui_family(), size=11))
        self.ai_meta_lbl.grid(row=0, column=2, sticky="w")

        chips = ctk.CTkFrame(ai_bar, fg_color="transparent")
        chips.grid(row=0, column=3, columnspan=2, sticky="e")
        self.tl_changes = Badge(chips, "0 changes", T.TEXT_SEC, size=10)
        self.tl_changes.configure(cursor="hand2")
        self.tl_changes.bind("<Button-1>", lambda e: self.center_tabs.set("Diff View"))
        self.tl_changes.pack(side="left", padx=3)
        self.tl_tokens = Badge(chips, "0 tok", T.TEXT_SEC, size=10)
        self.tl_tokens.pack(side="left", padx=3)
        self.tl_time = Badge(chips, "0s", T.TEXT_SEC, size=10)
        self.tl_time.pack(side="left", padx=3)

        self.drawer_btn = ctk.CTkButton(
            ai_bar, text="Plan \u25b8", width=72, height=26, fg_color=T.BG_ELEV,
            hover_color=T.BG_HOVER, text_color=T.TEXT_SEC, border_width=1, border_color=T.BORDER,
            font=ctk.CTkFont(family=T.ui_family(), size=11), corner_radius=8,
            command=self.toggle_drawer)
        self.drawer_btn.grid(row=0, column=5, sticky="e", padx=4)
        self.drawer_btn.grid_remove()                       # only in the narrow layout

        ctk.CTkButton(ai_bar, text="Clear", width=72, height=26,
                      fg_color=T.BG_ELEV, hover_color=T.BG_HOVER,
                      text_color=T.TEXT_SEC, border_width=1, border_color=T.BORDER,
                      font=ctk.CTkFont(family=T.ui_family(), size=11),
                      command=self.clear_ai_output,
                      corner_radius=8).grid(row=0, column=6, sticky="e", padx=4)

        # A small requested height lets grid shrink the feed; weight=1 still
        # expands it to fill the tab. Without this, its content size pushes
        # the composer off the bottom of the window.
        self.ai_feed = StepFeed(mid, height=180)
        self.ai_feed.token_source = lambda: self._token_counter     # per-card token spend
        self.ai_feed.grid(row=1, column=0, sticky="nsew")
        self._build_composer(mid)

        # Right panel: fixed width, plan (about 60%) over run settings (about 40%).
        self.right_panel = ctk.CTkFrame(ai_frame, width=RIGHT_PANEL_W, fg_color="transparent")
        self.right_panel.grid(row=0, column=1, sticky="ns", padx=(8, 2))
        self.right_panel.grid_propagate(False)
        self.right_panel.grid_columnconfigure(0, weight=1)
        self.right_panel.grid_rowconfigure(0, weight=3)
        self.right_panel.grid_rowconfigure(1, weight=2, minsize=250)
        self.plan_section = PlanSection(self.right_panel, on_approve=self._on_plan_approve,
                                        on_cancel=self._on_plan_cancel,
                                        on_toggle=self._on_plan_toggle)
        self.plan_section.grid(row=0, column=0, sticky="nsew", pady=(0, 8))
        self.checklist = self.plan_section                  # older name, still used by callers/tests
        self._build_run_settings(self.right_panel)
        self._wide, self._drawer_open, self._layout_job = True, False, None
        self.bind("<Configure>", self._on_resize, add="+")

        # ── Diff View Tab ────────────────────────────────────────────────
        # Live diff of every file the agent writes, with Accept / Reject.
        diff_frame = center.tab("Diff View")
        diff_frame.configure(fg_color=T.BG_APP)
        diff_frame.grid_rowconfigure(0, weight=1)
        diff_frame.grid_columnconfigure(0, weight=1)
        self.diff_panel = DiffPanel(diff_frame, workspace=lambda: self.current_workspace_path,
                                    on_event=self._on_diff_event)
        self.diff_panel.grid(row=0, column=0, sticky="nsew")
        self.diff_box = self.diff_panel.box              # older name
        self.file_changes = self.diff_panel.changes

    # ══════════════════════════════════════════════════════════════════════
    #  AGENT MODE COMPOSER
    #  A single docked control for starting a run: goal, kind, depth, send.
    # ══════════════════════════════════════════════════════════════════════

    COMPOSER_PLACEHOLDER = "Enter instructions for your agents...  e.g. a premium landing page for a coffee shop"

    def _build_composer(self, parent):
        shell = ctk.CTkFrame(parent, fg_color=T.BG_ELEV, corner_radius=18,
                             border_width=1, border_color=T.BORDER_HI)
        shell.grid(row=2, column=0, sticky="ew", pady=(10, 2))
        self.composer_shell = shell
        shell.grid_columnconfigure(0, weight=1)

        # The goal being worked on, read-only, while a run is active.
        self.goal_chip = ctk.CTkLabel(
            shell, text="", anchor="w", justify="left", wraplength=620, height=24,
            fg_color=T.BG_ELEV_2, corner_radius=T.R_PILL, text_color=T.TEXT_SEC,
            font=ctk.CTkFont(family=T.ui_family(), size=11))
        self.goal_chip.grid(row=0, column=0, sticky="ew", padx=14, pady=(10, 0))
        self.goal_chip.grid_remove()

        # ── the prompt itself ─────────────────────────────────────────────
        self.agent_goal_box = ctk.CTkTextbox(
            shell, height=96, fg_color="transparent", border_width=0,
            wrap="word", text_color=T.TEXT,
            font=ctk.CTkFont(family=T.ui_family(), size=14),
            activate_scrollbars=True)
        self.agent_goal_box.grid(row=1, column=0, sticky="ew",
                                 padx=(16, 12), pady=(10, 4))
        self._composer_placeholder_on()
        self.agent_goal_box.bind("<FocusIn>", self._composer_placeholder_off)
        self.agent_goal_box.bind("<FocusOut>", lambda e: self._composer_placeholder_on())
        # the electric-blue ring tells you where you are typing
        self.agent_goal_box._textbox.bind(
            "<FocusIn>", lambda e: shell.configure(border_color=T.BLUE), add="+")
        self.agent_goal_box._textbox.bind(
            "<FocusOut>", lambda e: shell.configure(border_color=T.BORDER_HI), add="+")
        # Enter sends, Shift+Enter makes a new line.
        self.agent_goal_box.bind("<Return>", self._composer_return)
        self.agent_goal_box.bind("<Shift-Return>", lambda e: None)

        row = ctk.CTkFrame(shell, fg_color="transparent")
        row.grid(row=2, column=0, sticky="ew", padx=12, pady=(0, 10))
        row.grid_columnconfigure(0, weight=1)
        self.agent_hint_lbl = ctk.CTkLabel(
            row, text="Enter to run · Shift+Enter for a new line",
            text_color=T.TEXT_TERT, anchor="w",
            font=ctk.CTkFont(family=T.ui_family(), size=10))
        self.agent_hint_lbl.grid(row=0, column=0, sticky="w", padx=(6, 0))
        self.agent_send_btn = ctk.CTkButton(
            row, text="Run  \u25b6", width=92, height=32,
            font=ctk.CTkFont(family=T.ui_family(), size=12, weight="bold"),
            fg_color=T.BLUE, hover_color="#3B9BFF", text_color="#FFFFFF",
            corner_radius=10, command=self._send_or_stop)
        self.agent_send_btn.grid(row=0, column=1, sticky="e", padx=(0, 4))

    def _send_or_stop(self):
        if self._agent_running:
            self.request_stop()
        else:
            self.start_agent_pipeline(source="agent_mode")

    # ── run settings card (right panel, bottom) ──────────────────────────────

    def _build_run_settings(self, parent):
        card = ctk.CTkFrame(parent, fg_color=T.BG_ELEV, corner_radius=T.R_CARD,
                            border_width=1, border_color=T.BORDER)
        card.grid(row=1, column=0, sticky="nsew")
        card.grid_columnconfigure(0, weight=1)
        self.run_settings_card = card
        self._cfg_open = True
        cfg = Collapsible(card, "Run configuration", key="runcfg", on_toggle=self._on_cfg_toggle)
        cfg.grid(row=0, column=0, sticky="nsew", padx=12, pady=(10, 8))
        self._cfg = cfg
        self._cfg_open = cfg.open
        body = cfg.body
        body.grid_columnconfigure(1, weight=1)

        # which model each agent is using right now
        models = ctk.CTkFrame(body, fg_color=T.BG_ELEV_2, corner_radius=8)
        models.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(6, 6))
        models.grid_columnconfigure(2, weight=1)
        self.model_info = {}
        for i, role in enumerate(_settings.ROLES):
            ctk.CTkLabel(models, text="\u25cf", width=14, text_color=T.AGENT_COLOR[role],
                         font=ctk.CTkFont(size=10)).grid(row=i, column=0, padx=(8, 2), pady=2)
            ctk.CTkLabel(models, text=T.AGENT_LABEL[role], width=56, anchor="w", text_color=T.TEXT_SEC,
                         font=ctk.CTkFont(family=T.ui_family(), size=11, weight="bold")
                         ).grid(row=i, column=1, padx=(0, 6))
            v = ctk.CTkLabel(models, text="", anchor="w", text_color=T.TEXT,
                             font=ctk.CTkFont(family=T.mono_family(), size=10))
            v.grid(row=i, column=2, sticky="ew", padx=(0, 8))
            self.model_info[role] = v

        lab = dict(text_color=T.TEXT_SEC, anchor="w",
                   font=ctk.CTkFont(family=T.ui_family(), size=11))
        # Mode shares the Terminal tab's variable, so the two stay in sync.
        ctk.CTkLabel(body, text="Mode", **lab).grid(row=1, column=0, sticky="w", padx=(2, 8), pady=4)
        self.agent_type_menu = ctk.CTkOptionMenu(
            body, values=["Write code", "Fix bug", "Refactor", "Research", "Web Design"],
            variable=self.goal_type_var, width=190, height=30,
            font=ctk.CTkFont(family=T.ui_family(), size=12),
            dropdown_font=ctk.CTkFont(family=T.ui_family(), size=12),
            fg_color=T.BG_ELEV_2, button_color=T.BG_ELEV_2, button_hover_color=T.BG_HOVER,
            text_color=T.TEXT, dropdown_fg_color=T.BG_ELEV_2, dropdown_text_color=T.TEXT,
            dropdown_hover_color=T.BG_HOVER, corner_radius=10)
        self.agent_type_menu.grid(row=1, column=1, sticky="ew", pady=4)
        ctk.CTkLabel(body, text="Tier", **lab).grid(row=2, column=0, sticky="w", padx=(2, 8), pady=4)
        self.agent_tier_menu = self._tier_menu(body, width=190, height=30)
        self.agent_tier_menu.grid(row=2, column=1, sticky="ew", pady=4)
        ctk.CTkLabel(body, text="Run", **lab).grid(row=3, column=0, sticky="w", padx=(2, 8), pady=4)
        self.agent_mode_menu = self._mode_menu(body, width=190, height=30)
        self.agent_mode_menu.grid(row=3, column=1, sticky="ew", pady=4)
        ctk.CTkLabel(body, text="Context", **lab).grid(
            row=4, column=0, columnspan=2, sticky="w", padx=2, pady=(8, 2))
        self.agent_hint_entry = ctk.CTkEntry(
            body, placeholder_text="e.g. plain HTML/CSS/JS, brand colours...", height=30,
            border_width=1, border_color=T.BORDER, fg_color=T.BG_ELEV_2, text_color=T.TEXT,
            placeholder_text_color=T.TEXT_TERT, font=ctk.CTkFont(family=T.ui_family(), size=12),
            corner_radius=10)
        self.agent_hint_entry.grid(row=5, column=0, columnspan=2, sticky="ew", pady=(0, 4))
        self.agent_hint_entry.bind("<KeyRelease>", lambda e: self._on_hints_edit())
        self.agent_hint_note = ctk.CTkLabel(
            body, text="", anchor="w", justify="left", wraplength=290, text_color=T.TEXT_TERT,
            font=ctk.CTkFont(family=T.ui_family(), size=10))
        self.agent_hint_note.grid(row=6, column=0, columnspan=2, sticky="w", pady=(0, 6))
        self._run_setting_menus = [self.agent_type_menu, self.agent_tier_menu, self.agent_mode_menu]
        self._refresh_run_models()

    def _refresh_run_models(self):
        try:
            cfgs = llm.configs()
            for role, lbl in self.model_info.items():
                r = _settings.get().role(role)
                if role == "reviewer" and (r.get("use_planner") or not r.get("model")):
                    lbl.configure(text="Same as Planner")
                    continue
                name = cfgs[r["provider"]].name if r["provider"] in cfgs else r["provider"]
                text = f"{name} \u00b7 {r['model'] or 'no model'}"
                lbl.configure(text=text if len(text) <= 34 else text[:33] + "\u2026")
        except Exception:
            pass

    # the plan and the run configuration trade space when one is collapsed
    def _on_plan_toggle(self, _open):
        self._balance_right_panel()

    def _on_cfg_toggle(self, open_):
        self._cfg_open = open_
        self._balance_right_panel()

    def _balance_right_panel(self):
        rp = self.right_panel
        p, c = self.plan_section.open, self._cfg_open
        rp.grid_rowconfigure(0, weight=3 if p else 0, minsize=0 if p else 48)
        rp.grid_rowconfigure(1, weight=(2 if c else 0) if p else (1 if c else 0),
                             minsize=250 if c else 48)
        self.run_settings_card.grid_configure(sticky="nsew" if c else "new")

    def _on_hints_edit(self):
        """Hints stay editable during a run; the Planner sees the latest text at its next review."""
        self.live_hints = self.agent_hint_entry.get().strip()
        if self._agent_running:
            self.agent_hint_note.configure(text="Applies from the next plan review.")

    # ── responsive: below 1200 px the right panel becomes a drawer ──────────────

    def _on_resize(self, event):
        if event.widget is not self:
            return
        if self._layout_job:
            self.after_cancel(self._layout_job)
        self._layout_job = self.after(120, self._apply_layout)

    def _apply_layout(self):
        self._layout_job = None
        wide = self.winfo_width() >= NARROW_BELOW
        if wide == self._wide:
            return
        self._wide = wide
        if wide:
            self.drawer_btn.grid_remove()
            self.right_panel.place_forget()
            self.right_panel.grid(row=0, column=1, sticky="ns", padx=(8, 2))
            self._drawer_open = False
        else:
            self.right_panel.grid_remove()
            self.drawer_btn.grid()
            self.drawer_btn.configure(text="Plan \u25b8")
            self._drawer_open = False

    def toggle_drawer(self):
        if self._wide:
            return
        if self._drawer_open:
            self.right_panel.place_forget()
            self.drawer_btn.configure(text="Plan \u25b8")
        else:
            self.right_panel.place(relx=1.0, rely=0.0, anchor="ne", x=-2, relheight=1.0)
            self.right_panel.lift()
            self.drawer_btn.configure(text="Plan \u25c2")
        self._drawer_open = not self._drawer_open

    def _reveal_right_panel(self):
        if not self._wide and not self._drawer_open:
            self.toggle_drawer()

    # ── plan-size tier: a HINT to the Planner, never a limit ──────────────

    def _tier_menu(self, parent, width=110, height=30):
        labels = _settings.get().tier_labels()
        if not self.tier_var.get():
            self.tier_var.set(labels[_settings.get().tier])
        return ctk.CTkOptionMenu(
            parent, values=list(labels.values()), variable=self.tier_var,
            width=width, height=height, command=self._on_tier_change,
            font=ctk.CTkFont(family=T.ui_family(), size=12),
            dropdown_font=ctk.CTkFont(family=T.ui_family(), size=12),
            fg_color=T.BG_ELEV_2, button_color=T.BG_ELEV_2,
            button_hover_color=T.BG_HOVER, text_color=T.TEXT,
            dropdown_fg_color=T.BG_ELEV_2, dropdown_text_color=T.TEXT,
            dropdown_hover_color=T.BG_HOVER, corner_radius=10)

    RUN_MODES = {"review": "Review plan then run", "auto": "Auto-run"}

    def _mode_menu(self, parent, width=170, height=30):
        """Review plan then run (default) vs Auto-run. Shared by both tabs."""
        if not hasattr(self, "run_mode_var"):
            self.run_mode_var = ctk.StringVar(value=self.RUN_MODES[_settings.get().run_mode])
        return ctk.CTkOptionMenu(
            parent, values=list(self.RUN_MODES.values()), variable=self.run_mode_var,
            width=width, height=height, command=self._on_mode_change,
            font=ctk.CTkFont(family=T.ui_family(), size=12),
            dropdown_font=ctk.CTkFont(family=T.ui_family(), size=12),
            fg_color=T.BG_ELEV_2, button_color=T.BG_ELEV_2,
            button_hover_color=T.BG_HOVER, text_color=T.TEXT,
            dropdown_fg_color=T.BG_ELEV_2, dropdown_text_color=T.TEXT,
            dropdown_hover_color=T.BG_HOVER, corner_radius=10)

    def _on_mode_change(self, label):
        for mode, lab in self.RUN_MODES.items():
            if lab == label:
                _settings.get().set_ui(run_mode=mode)
                self.log_terminal(f"Run mode: {lab}")
                break

    def _on_tier_change(self, label):
        for tid, lab in _settings.get().tier_labels().items():
            if lab == label:
                _settings.get().set_ui(tier=tid)
                break

    # ── placeholder handling (CTkTextbox has none of its own) ─────────────

    def _composer_is_placeholder(self) -> bool:
        return getattr(self, "_composer_empty", False)

    def _composer_placeholder_on(self):
        if self.agent_goal_box.get("1.0", "end").strip():
            return
        self._composer_empty = True
        self.agent_goal_box.delete("1.0", "end")
        self.agent_goal_box.insert("1.0", self.COMPOSER_PLACEHOLDER)
        self.agent_goal_box.configure(text_color=T.TEXT_TERT)

    def _composer_placeholder_off(self, _event=None):
        if self._composer_is_placeholder():
            self._composer_empty = False
            self.agent_goal_box.delete("1.0", "end")
            self.agent_goal_box.configure(text_color=T.TEXT)

    def _composer_text(self) -> str:
        if self._composer_is_placeholder():
            return ""
        return self.agent_goal_box.get("1.0", "end").strip()

    def _composer_return(self, _event=None):
        self.start_agent_pipeline(source="agent_mode")
        return "break"          # swallow the newline Tk would insert

    # ── Footer ────────────────────────────────────────────────────────────
    def _build_footer(self):
        footer = ctk.CTkFrame(self, fg_color="#161b22", height=30, corner_radius=0)
        footer.grid(row=2, column=1, sticky="ew")
        footer.grid_columnconfigure(1, weight=1)

        self.session_timer_lbl = ctk.CTkLabel(footer, text="⏱ 00:00:00",
                     font=ctk.CTkFont(size=10), text_color="#6e7681")
        self.session_timer_lbl.grid(row=0, column=0, padx=(12, 8), pady=4)

        self.token_counter_lbl = ctk.CTkLabel(footer, text="Tokens: 0",
                     font=ctk.CTkFont(size=10), text_color="#6e7681")
        self.token_counter_lbl.grid(row=0, column=1, padx=8, pady=4, sticky="w")

        ctk.CTkLabel(footer, text="Created by ",
                     font=ctk.CTkFont(size=10), text_color="#444c56").grid(row=0, column=2, sticky="e", padx=12, pady=4)

    # ══════════════════════════════════════════════════════════════════════
    #  UI HELPERS
    # ══════════════════════════════════════════════════════════════════════

    def _setup_terminal_tags(self):
        self.terminal_box.tag_config("info", foreground="#56d4f5")
        self.terminal_box.tag_config("agent", foreground="#9d7cd8")
        self.terminal_box.tag_config("tool", foreground="#a8ff78")
        self.terminal_box.tag_config("error", foreground="#f87171")
        self.terminal_box.tag_config("debug", foreground="#6272a4")

    def toggle_scroll_lock(self):
        self._scroll_locked = not self._scroll_locked
        if self._scroll_locked:
            self.scroll_lock_btn.configure(text="🔓 Scroll free")
        else:
            self.scroll_lock_btn.configure(text="🔒 Auto-scroll")

    # ══════════════════════════════════════════════════════════════════════
    #  LOGGING
    # ══════════════════════════════════════════════════════════════════════

    def _timestamp(self) -> str:
        return datetime.datetime.now().strftime("[%H:%M:%S]")

    # ══════════════════════════════════════════════════════════════════════
    #  THREAD-SAFE UI DISPATCH
    #  The agent runs on a worker thread, but Tkinter widgets may only be
    #  touched from the main thread. Every method the worker calls goes
    #  through here and is marshalled back onto the Tk event loop.
    # ══════════════════════════════════════════════════════════════════════

    def _ui_call(self, fn, *args, **kwargs):
        if threading.current_thread() is threading.main_thread():
            fn(*args, **kwargs)
        else:
            try:
                self.after(0, lambda: fn(*args, **kwargs))
            except RuntimeError:
                pass  # window already destroyed

    def log_terminal(self, msg: str, tag: str = "info"):
        self._ui_call(self._log_terminal_impl, _redact.redact(msg), tag)

    def log_ai(self, msg: str):
        self._ui_call(self._log_ai_impl, _redact.redact(msg))

    def log_ai_step(self, index: int, total: int, tool_json: str, preamble: str = "",
                    attempt: int = 1):
        self._ui_call(self._log_ai_step_impl, index, total, _redact.redact(tool_json),
                      _redact.redact(preamble), attempt)

    def log_ai_role_step(self, kind: str, title: str, body: str = "",
                         role: str = "", prose: bool = True):
        """A phase card (brainstorming / approval) rather than a tool call."""
        self._ui_call(self._log_ai_role_step_impl, kind, _redact.redact(title),
                      _redact.redact(body), role, prose)

    def log_ai_result(self, ok: bool, result: str):
        self._ui_call(self._log_ai_result_impl, ok, _redact.redact(result))

    def log_ai_status(self, status: str, meta: str = ""):
        self._ui_call(self._log_ai_status_impl, status, _redact.redact(meta))

    def clear_ai_output(self):
        self.ai_feed.clear()
        self._timeline_phase_steps = 0
        self.ai_status_lbl.configure(text="Idle", text_color=T.TEXT_SEC)
        self.ai_meta_lbl.configure(text="")

    def log_tool_call(self, tool: str, detail: str):
        self._ui_call(self._log_tool_call_impl, tool, detail)

    def refresh_file_tree(self):
        self._ui_call(self._refresh_file_tree_impl)

    def _show_diff(self, filepath: str):
        self._ui_call(self._show_diff_impl, filepath)

    def _increment_tokens(self, count: int):
        self._ui_call(self._increment_tokens_impl, count)

    def set_running(self, running: bool):
        self._ui_call(self._set_running_impl, running)

    def _log_terminal_impl(self, msg: str, tag: str = "info"):
        ts_msg = f"{self._timestamp()} {msg}\n"
        clean = strip_ansi(ts_msg)
        self.terminal_box.insert("end", clean, tag)
        if not self._scroll_locked:
            self.terminal_box.see("end")

    def _log_ai_impl(self, msg: str):
        self.ai_feed.add_note(msg.strip(), timestamp=self._clock())

    def _clock(self) -> str:
        return datetime.datetime.now().strftime("%H:%M:%S")

    def _rel(self, path: str) -> str:
        """Show workspace-relative paths -- absolute ones swamp the header."""
        try:
            return str(Path(path).resolve().relative_to(
                Path(self.current_workspace_path).resolve())).replace(os.sep, "/")
        except (ValueError, OSError):
            return os.path.basename(path) or path

    def _log_ai_role_step_impl(self, kind: str, title: str, body: str = "",
                               role: str = "", prose: bool = True):
        """Number the brainstorming and approval cards on the same timeline as
        the coding steps, so the run reads 01, 02, 03, 04… top to bottom."""
        self._timeline_phase_steps += 1
        self.ai_feed.add_step(self._timeline_phase_steps, 0, kind, target=title,
                              timestamp=self._clock(), payload=body,
                              payload_label="Detail", prose=prose,
                              role=role or kind)

    def _log_ai_step_impl(self, index: int, total: int, tool_json: str, preamble: str = "",
                          attempt: int = 1):
        """Render one agent decision as a card instead of dumping raw JSON."""
        data = parse_tool_call(tool_json) if tool_json else {}
        tool = data.get("tool") or ""
        # Coding steps continue the numbering the brainstorming phase started.
        shown = index + self._timeline_phase_steps
        # A retried step keeps its number, so say which attempt this card is.
        suffix = f"  ·  attempt {attempt}" if attempt > 1 else ""

        if not tool:
            self.ai_feed.add_step(
                shown, total, "error",
                target=f"No tool call in the response{suffix}",
                timestamp=self._clock(), preamble=preamble,
                payload=(tool_json or "(empty response)").strip(),
                payload_label="Raw response", role=T.ROLE_CODING)
            self._log_ai_status_impl("Running", "\u00b7 retrying, reply had no tool call")
            return

        target, payload, label = "", "", ""
        if tool == "write_file":
            target = self._rel(data.get("path") or data.get("filepath")
                               or data.get("file") or "")
            payload = data.get("content") or data.get("code") or data.get("text") or ""
            label = "File contents"
        elif tool == "read_file":
            target = self._rel(data.get("path") or "")
        elif tool == "run_command":
            target = data.get("command") or data.get("cmd") or ""
        elif tool == "browser_action":
            action = data.get("action", "")
            where = data.get("url_or_path") or data.get("selector") or ""
            target = f"{action}  {where}".strip()
        elif tool == "complete":
            payload = data.get("message") or data.get("msg") or ""
            label = "Summary"

        self.ai_feed.add_step(shown, total, tool, target=target,
                              timestamp=self._clock(), preamble=preamble,
                              payload=payload, payload_label=label,
                              prose=(tool == "complete"), role=T.ROLE_CODING)
        self._log_ai_status_impl("Running", f"\u00b7 {tool}")

    #: Lines worth promoting to the headline when a step fails.
    _PROBLEM_MARKERS = ("PROBLEM:", "JS EXCEPTION", "CONSOLE ERROR", "FAILED",
                        "HTTP ERROR", "NOT ACCEPTED", "error", "Error")

    def _log_ai_result_impl(self, ok: bool, result: str):
        text = (result or "").strip()
        if not text:
            self.ai_feed.set_result(ok, "(no output)")
            return

        first, _, rest = text.partition("\n")
        rest = rest.strip()

        # On failure the first line is often bland ("Action 'navigate' done.");
        # lead with the line that actually explains what went wrong.
        summary = first
        if not ok and rest:
            for line in rest.splitlines():
                if any(m in line for m in self._PROBLEM_MARKERS):
                    summary = line.strip()
                    break

        # Anything multi-line goes to a collapsible block rather than the headline.
        self.ai_feed.set_result(ok, summary or "(no output)", rest)

    def _log_ai_status_impl(self, status: str, meta: str = ""):
        colours = {"Running": T.BLUE, "Complete": T.GREEN,
                   "Stopped": T.ORANGE, "Failed": T.RED, "Planning": T.YELLOW,
                   "Not started": T.ORANGE, "Awaiting approval": T.YELLOW}
        if status == "Running" and getattr(self, "_plan_snapshot", None):
            progress, title = self.plan_progress()
            extra = meta if meta.startswith("\u00b7") else ""
            meta = " ".join(x for x in (progress, ("\u00b7 " + title) if title else "", extra) if x)
        self.ai_status_lbl.configure(text=status,
                                     text_color=colours.get(status, T.TEXT_SEC))
        self.hdr_state.set_state(self._STATUS_TO_STATE.get(status, "idle"))
        busy = {"Planning": "planner", "Running": "coder", "Preflight": "planner"}.get(status)
        for role in _settings.ROLES:                      # presence badges in the sidebar cards
            self.role_panel.set_activity(role, "busy" if role == busy else None)
        self.ai_meta_lbl.configure(text=meta)

    def _log_tool_call_impl(self, tool: str, detail: str):
        icons = {"write_file": "🔧", "read_file": "📂", "run_command": "⚡",
                 "browser_action": "🌐", "complete": "🎉"}
        icon = icons.get(tool, "🔧")
        banner = f"╔{'═'*40}\n║ {icon} {tool:<14} → {detail}\n╚{'═'*40}\n"
        self.log_terminal(banner, tag="tool")
        self._active_tool = f"{icon} {tool} → {os.path.basename(detail) if detail else ''}"
        self.active_tool_lbl.configure(text=self._active_tool)

    def clear_log(self):
        self.terminal_box.delete("1.0", "end")

    # ══════════════════════════════════════════════════════════════════════
    #  FILE TREE
    # ══════════════════════════════════════════════════════════════════════

    _FILE_COLOURS = {".html": T.ORANGE, ".htm": T.ORANGE, ".css": T.PLANNER, ".scss": T.PLANNER,
                     ".js": T.YELLOW, ".jsx": T.YELLOW, ".ts": T.TEAL, ".tsx": T.TEAL, ".json": T.TEXT_SEC,
                     ".md": T.TEXT, ".py": T.GREEN, ".svg": T.PINK, ".png": T.PINK, ".jpg": T.PINK}

    def _refresh_file_tree_impl(self):
        for child in self.file_tree.winfo_children():
            child.destroy()
        base = Path(self.current_workspace_path)
        if not base.exists():
            ctk.CTkLabel(self.file_tree, text="(folder not found)", text_color=T.TEXT_TERT,
                         font=ctk.CTkFont(size=11)).pack(anchor="w", padx=8, pady=6)
            return
        # files the agent wrote or changed in this run get an amber dot
        touched = set((getattr(self, "written_files", None) or {}).keys()) | \
            {os.path.basename(p) for p in getattr(self, "file_changes", {})}
        count, max_items = 0, 150
        font = ctk.CTkFont(family=T.ui_family(), size=12)
        for root, dirs, files in os.walk(base):
            dirs[:] = [d for d in sorted(dirs) if not d.startswith(".") and d not in
                       ("node_modules", "__pycache__", ".git", "venv", ".venv", "dist-ssr")]
            rel = os.path.relpath(root, base)
            depth = 0 if rel == "." else len(Path(rel).parts)
            if rel != ".":
                ctk.CTkLabel(self.file_tree, text=("   " * (depth - 1)) + "\u25be " + os.path.basename(root),
                             text_color=T.TEXT_SEC, font=font, anchor="w").pack(fill="x", padx=6, pady=1)
                count += 1
            for fname in sorted(files):
                if count >= max_items:
                    ctk.CTkLabel(self.file_tree, text="\u2026 and more", text_color=T.TEXT_TERT,
                                 font=ctk.CTkFont(size=10)).pack(anchor="w", padx=8)
                    return
                full_path = Path(root) / fname
                ext = os.path.splitext(fname)[1].lower()
                row = ctk.CTkFrame(self.file_tree, fg_color="transparent", corner_radius=6, cursor="hand2")
                row.pack(fill="x", padx=2, pady=0)
                row.grid_columnconfigure(1, weight=1)
                ctk.CTkLabel(row, text=("   " * depth) + "\u25a0", width=14 + 18 * depth, anchor="e",
                             text_color=self._FILE_COLOURS.get(ext, T.TEXT_TERT),
                             font=ctk.CTkFont(size=8)).grid(row=0, column=0, padx=(2, 4))
                name = ctk.CTkLabel(row, text=fname, anchor="w", text_color=T.TEXT, font=font)
                name.grid(row=0, column=1, sticky="ew")
                if fname in touched:
                    ctk.CTkLabel(row, text="\u25cf", width=14, text_color=T.ORANGE,
                                 font=ctk.CTkFont(size=9)).grid(row=0, column=2, padx=(0, 6))
                for w in (row, name):
                    w.bind("<Button-1>", lambda e, fp=full_path: self.open_file_in_editor(fp))
                    w.bind("<Enter>", lambda e, r=row: r.configure(fg_color=T.BG_HOVER))
                    w.bind("<Leave>", lambda e, r=row: r.configure(fg_color="transparent"))
                count += 1
        if count == 0:
            ctk.CTkLabel(self.file_tree, text="(empty workspace)", text_color=T.TEXT_TERT,
                         font=ctk.CTkFont(size=11)).pack(anchor="w", padx=8, pady=6)

    def open_file_in_editor(self, path: Path):
        try:
            content = path.read_text(encoding="utf-8")
            self.editor_box.delete("1.0", "end")
            self.editor_box.insert("1.0", content)
            self._current_editor_path = str(path)
            self._editor_loaded = self.editor_box.get("1.0", "end-1c")
            self.editor_path_lbl.configure(text=str(path), text_color=T.TEXT_SEC)
            self.editor_dirty_lbl.grid_remove()
            self.center_tabs.set("Editor")
        except Exception as e:
            self.log_terminal(f"⚠️  Could not open {path}: {e}", tag="error")

    def _editor_check_dirty(self):
        if not getattr(self, "_current_editor_path", None):
            return
        dirty = self.editor_box.get("1.0", "end-1c") != self._editor_loaded
        if dirty:
            self.editor_dirty_lbl.grid()
        else:
            self.editor_dirty_lbl.grid_remove()

    def save_editor_content(self):
        path = getattr(self, '_current_editor_path', None)
        if not path:
            self.log_terminal("⚠️  No file open to save.", tag="error")
            return
        try:
            content = self.editor_box.get("1.0", "end-1c")
            Path(path).write_text(content, encoding="utf-8")
            self._editor_loaded = content
            self.editor_dirty_lbl.grid_remove()
            self.log_terminal(f"💾 Saved → {path}", tag="tool")
        except Exception as e:
            self.log_terminal(f"⚠️  Save error: {e}", tag="error")

    # ══════════════════════════════════════════════════════════════════════
    #  MEMORY FACTS UI
    # ══════════════════════════════════════════════════════════════════════

    def _refresh_facts_ui(self):
        for child in self.facts_container.winfo_children():
            child.destroy()
        mem = load_memory(self.current_workspace_path)
        facts = mem.get("facts", [])
        if not facts:
            return
        for idx, fact in enumerate(facts):
            row = ctk.CTkFrame(self.facts_container, fg_color="transparent")
            row.pack(fill="x", pady=1)
            row.grid_columnconfigure(0, weight=1)
            lbl = ctk.CTkLabel(row, text=f"• {fact}", font=ctk.CTkFont(size=11),
                               text_color="#c9d1d9", anchor="w", wraplength=170, justify="left")
            lbl.grid(row=0, column=0, sticky="w")
            ctk.CTkButton(row, text="🗑", width=24, height=20,
                          fg_color="transparent", hover_color="#5a2424",
                          font=ctk.CTkFont(size=10),
                          command=lambda i=idx: self._delete_fact(i)).grid(row=0, column=1, padx=2)

    def _add_fact(self, text: str):
        if not text.strip():
            return
        mem = load_memory(self.current_workspace_path)
        mem["facts"].append(text.strip())
        save_memory(self.current_workspace_path, mem)
        self._refresh_facts_ui()
        self.refresh_memory_panel()
        self.log_terminal(f"🧠 Fact saved: {text}", tag="info")

    def _delete_fact(self, idx: int):
        mem = load_memory(self.current_workspace_path)
        if 0 <= idx < len(mem.get("facts", [])):
            del mem["facts"][idx]
            save_memory(self.current_workspace_path, mem)
            self._refresh_facts_ui()
            self.refresh_memory_panel()
            self.log_terminal("🗑 Fact deleted", tag="info")

    # ══════════════════════════════════════════════════════════════════════
    #  TELEMETRY
    # ══════════════════════════════════════════════════════════════════════

    def _set_metric(self, key, text, pct):
        m = self.metrics[key]
        pct = max(0.0, min(100.0, float(pct)))
        colour = T.RED if pct >= 90 else (T.ORANGE if pct >= 75 else T.TEXT)
        m["val"].configure(text=text, text_color=colour)
        m["bar"].set(pct / 100)
        m["spark"].push(pct)

    def update_hardware_telemetry(self):
        try:
            cpu_pw, cpu_pct = cpu_power_estimate()
            g = gpu_snapshot()                      # one nvidia-smi call per tick
            ram = psutil.virtual_memory()
            self._set_metric("cpu", f"{cpu_pct:.0f}%", cpu_pct)
            self._set_metric("gpu", f"{g['util']}%", g["util"])
            if g["vram_total"] > 0:
                self._set_metric("vram", f"{g['vram_used'] / 1024:.1f}/{g['vram_total'] / 1024:.0f}G",
                                 100 * g["vram_used"] / g["vram_total"])
            else:
                self._set_metric("vram", "N/A", 0)
            self._set_metric("ram", f"{ram.percent:.0f}%", ram.percent)
            ct = cpu_temperature()
            self.temp_gpu_lbl.configure(text=f"GPU {g['temp']}\u00b0C" if g["temp"] is not None else "GPU --")
            self.temp_cpu_lbl.configure(text=f"CPU {ct}\u00b0C" if ct is not None else "CPU --")
            total_pw = round(cpu_pw + g["power"], 1)
            self.power_lbl.configure(text=f"{total_pw:.1f} W")
            self._power_history.append(total_pw)
            self._power_history = self._power_history[-30:]
            self.power_spark.push(total_pw)
        except Exception:
            pass
        self._refresh_header()
        self._refresh_run_models()
        self.after(1500, self.update_hardware_telemetry)

    # Hardware telemetry functions moved to telemetry.py

    # ══════════════════════════════════════════════════════════════════════
    #  MEMORY PANEL
    # ══════════════════════════════════════════════════════════════════════

    def refresh_memory_panel(self):
        mem = load_memory(self.current_workspace_path)
        self.mem_sessions_lbl.configure(text=f"Sessions : {len(mem['sessions'])}")
        self.mem_files_lbl.configure(text=f"Files logged: {len(mem['files_created'])}")
        self.mem_facts_lbl.configure(text=f"Facts: {len(mem['facts'])}")
        last = mem["sessions"][-1]["goal"] if mem["sessions"] else "—"
        if len(last) > 45:
            last = last[:45] + "…"
        self.mem_last_lbl.configure(text=f"Last goal: {last}")
        self._refresh_facts_ui()

    def clear_folder_memory(self):
        f = memory_file(self.current_workspace_path)
        if f.exists():
            f.unlink()
        self.log_terminal(f"🗑  Memory cleared for: {self.current_workspace_path}")
        self.refresh_memory_panel()

    def view_memory_sessions(self):
        mem = load_memory(self.current_workspace_path)
        self.log_terminal(f"\n{'═'*60}")
        self.log_terminal(f"📚  MEMORY — {self.current_workspace_path}")
        self.log_terminal(f"{'═'*60}")
        if not mem["sessions"]:
            self.log_terminal("  No sessions recorded yet.\n")
            return
        for i, s in enumerate(mem["sessions"], 1):
            self.log_terminal(f"  Session {i} [{s['ts']}]")
            self.log_terminal(f"  Goal: {s['goal']}")
        if mem["facts"]:
            self.log_terminal("\n  Remembered facts:")
            for f in mem["facts"]:
                self.log_terminal(f"    • {f}")
        if mem["files_created"]:
            self.log_terminal("\n  Files ever created:")
            for fp in mem["files_created"]:
                self.log_terminal(f"    • {fp}")
        self.log_terminal(f"{'═'*60}\n")

    def add_fact(self):
        text = self.fact_entry.get().strip()
        if not text:
            return
        mem = load_memory(self.current_workspace_path)
        mem["facts"].append(text)
        save_memory(self.current_workspace_path, mem)
        self.fact_entry.delete(0, "end")
        self.log_terminal(f"🧠 Fact saved: {text}")
        self.refresh_memory_panel()

    # ══════════════════════════════════════════════════════════════════════
    #  WORKSPACE BROWSER
    # ══════════════════════════════════════════════════════════════════════

    def browse_workspace_folder(self):
        d = ctk.filedialog.askdirectory(initialdir=self.current_workspace_path,
                                         title="Select Workspace Folder")
        if not d:
            return
        self.current_workspace_path = d
        self.workspace_lbl.configure(text=f"▣ {os.path.basename(d)}")
        self.refresh_file_tree()
        self.log_terminal(f"\n📁 Workspace → {d}\n")
        self.refresh_memory_panel()
        self.session_history.clear()
        self.goal_input.delete(0, "end")

    # ══════════════════════════════════════════════════════════════════════
    #  AGENT LIFECYCLE
    # ══════════════════════════════════════════════════════════════════════

    def _set_running_impl(self, running: bool):
        self._agent_running = running
        if running:
            self.status_lbl.configure(text="● AGENT PROCESSING", text_color="#f1c40f")
            self.run_btn.configure(state="disabled", text="RUNNING…")
            self.goal_input.configure(state="disabled")
            self.agent_send_btn.configure(state="normal", text="Stop \u25a0",
                                          fg_color=T.RED, hover_color="#FF6B62",
                                          text_color="#FFFFFF")
            self.agent_goal_box.configure(state="disabled")
            for m in self._run_setting_menus:          # settings are locked mid-run ...
                m.configure(state="disabled")          # ... except Context hints
            goal = " ".join((self.current_goal or "").split())
            self.goal_chip.configure(text="  Goal  \u00b7  " + (goal if len(goal) <= 200 else goal[:197] + "..."))
            self.goal_chip.grid()
            self._start_session_timer()
        else:
            self._stop_requested = False
            self.status_lbl.configure(text="● SYSTEM READY", text_color="#2ecc71")
            self.run_btn.configure(state="normal", text="▶ EXECUTE")
            self.goal_input.configure(state="normal")
            self.agent_send_btn.configure(state="normal", text="Run  \u25b6",
                                          fg_color=T.BLUE, hover_color="#3B9BFF",
                                          text_color="#FFFFFF")
            self.agent_goal_box.configure(state="normal")
            for m in self._run_setting_menus:
                m.configure(state="normal")
            self.goal_chip.grid_remove()
            self.agent_hint_note.configure(text="")
            self._stop_session_timer()
            self.refresh_memory_panel()
            self.active_tool_lbl.configure(text="")
            self._active_tool = ""

    def request_stop(self):
        if self._agent_running and self.plan_section.reviewing:
            self.plan_section._cancel()                 # nothing is running yet: just drop the plan
            return
        if self._agent_running:
            self._stop_requested = True
            self.status_lbl.configure(text="● STOPPING…", text_color="#f87171")
            self.log_terminal("\n⏹  Stop requested — will halt after current step.\n")

    def _start_session_timer(self):
        self._session_start = datetime.datetime.now()
        self._update_timer()

    def _stop_session_timer(self):
        self._session_start = None
        self.session_timer_lbl.configure(text="⏱ 00:00:00")

    def _update_timer(self):
        if self._session_start:
            delta = datetime.datetime.now() - self._session_start
            self.session_timer_lbl.configure(text=f"⏱ {str(delta).split('.')[0]}")
            self.tl_time.set(fmt_duration(delta.total_seconds()), T.TEXT_SEC)
            self.after(1000, self._update_timer)

    def _increment_tokens_impl(self, count: int):
        self._token_counter += count
        self.tl_tokens.set(fmt_tokens(self._token_counter), T.TEXT_SEC)
        self.token_counter_lbl.configure(text=f"Tokens: {self._token_counter}")

    # ══════════════════════════════════════════════════════════════════════
    #  AGENT PIPELINE
    # ══════════════════════════════════════════════════════════════════════

    def start_agent_pipeline(self, source: str = "terminal"):
        if self._agent_running:
            self._refuse_run("An agent run is already in progress.",
                             "Stop it first, or wait for it to finish.", source)
            return

        # Either input can launch a run; the goal type and step count are
        # shared state, so the two stay in agreement.
        if source == "agent_mode":
            goal = self._composer_text()
            context_hints = self.agent_hint_entry.get().strip()
        else:
            goal = self.goal_input.get().strip()
            context_hints = self.context_hint_entry.get().strip()

        if not goal:
            # Never fail silently: the button is on a different tab from the
            # terminal, so a bare return reads as a dead Run button.
            detail = "Type what you want built, then press Run."
            # The hints box sits next to Run and looks like the main input, so
            # a long hint with an empty prompt is almost always a mis-typed goal.
            if len(context_hints) > 40:
                detail = ("Your prompt looks like it went into the Context hints "
                          "box. Move it into the prompt box above and press Run.")
            self._refuse_run("Nothing to run — the prompt is empty.", detail, source)
            return

        self._stop_requested = False
        goal_type = self.goal_type_var.get()
        self.center_tabs.set("AI Agent Mode")   # watch the run where it renders
        if source == "agent_mode":
            # Clear before set_running() disables the box. The box is now empty,
            # so mark it as such -- leaving the flag False left _composer_text()
            # reporting an empty prompt with no placeholder to explain why.
            self.agent_goal_box.delete("1.0", "end")
            self._composer_empty = True

        self.current_goal = goal
        self.current_turns = []
        self.plan_brief = {}
        self.plan = None
        self._plan_card = None
        self.design_ctx = {}
        self.reactbits_installed = set()
        self.planner_calls = 0
        self.plan_section.clear()
        self._plan_snapshot = None
        self.live_hints = context_hints
        self.agent_hint_note.configure(text="")
        self._timeline_phase_steps = 0
        self.ai_feed.add_goal(goal, goal_type, context_hints, self._clock())
        self._log_ai_status_impl("Planning", "brainstorming model analysing the task")
        self.set_running(True)
        self.log_terminal(f"\n🚀 Goal [{goal_type}]: {goal}")
        if context_hints:
            self.log_terminal(f"🛈 Context hints: {context_hints}")
        self.log_terminal(f"🧠 Brainstorming model : {self.get_brainstorming_model()}")
        self.log_terminal(f"⌨  Coding model       : {self.get_coding_model()}")
        # Preflight: never start a run on a provider that is already known to fail.
        self.log_terminal("Preflight: checking Planner and Coder providers...")
        self._log_ai_status_impl("Preflight", "checking Planner and Coder providers")

        def preflight():
            results, seen = [], {}
            for role in ("planner", "coder"):
                r = llm.resolve_role(role)
                key = (r["provider"], r["model"], r.get("fallback_provider"),
                       r.get("fallback_model"))
                res = dict(seen[key], role=role) if key in seen else llm.preflight(role)
                seen[key] = res
                results.append(res)
            self._ui_call(self._after_preflight, results, goal, goal_type,
                          context_hints)
        threading.Thread(target=preflight, daemon=True).start()

    def _after_preflight(self, results, goal, goal_type, context_hints):
        bad = [r for r in results if not r["ok"]]
        for r in results:
            if r["ok"] and r["used_fallback"]:
                self.log_terminal(f"Preflight: {r['role']} - {r['reason']}", tag="error")
        if bad:
            lines = []
            for r in bad:
                lines += [f"{r['role'].title()} : {r['provider']} / {r['model'] or '(none)'}",
                          f"  {r['reason']}", ""]
            lines.append("Fix it in Settings (gear icon): check the key, test the connection, "
                         "pick another provider/model, or enable a fallback.")
            self._timeline_phase_steps += 1
            self.ai_feed.add_step(self._timeline_phase_steps, 0, "error",
                                  target="Run blocked: provider check failed",
                                  timestamp=self._clock(),
                                  payload=_redact.redact("\n".join(lines)),
                                  payload_label="Detail", prose=False, role="planner")
            summary = "; ".join(f"{r['role'].title()}: {r['reason']}" for r in bad)
            self.ai_feed.set_result(False, _redact.redact(f"Run blocked - {summary}"))
            self._log_ai_status_impl("Blocked", _redact.redact(summary))
            self.log_terminal(_redact.redact(f"Run blocked - {summary}"), tag="error")
            self.role_panel.refresh()
            self.set_running(False)
            return
        self.log_terminal("Preflight OK.")
        self.role_panel.refresh()
        self._begin_planning(goal, goal_type, context_hints)

    def _begin_planning(self, goal, goal_type, context_hints):
        # Brainstorming phase: analyse and plan on a worker thread; show_plan()
        # marshals the result back to the UI for the existing approval step.
        self._log_ai_status_impl("Planning", "brainstorming model analysing the task")
        self._log_ai_role_step_impl(
            "analyze", "Analyze task",
            f"Model · {self.get_brainstorming_model()}\n"
            "Understanding the request, deciding the approach, decomposing the work.",
            role=T.ROLE_BRAINSTORMING)
        start_planning_thread(self, goal, goal_type, context_hints)

    def _refuse_run(self, reason: str, detail: str = "", source: str = "terminal"):
        """Say why a Run did nothing, in the panel the user is actually looking at."""
        self.log_terminal(f"⚠️  {reason} {detail}".strip(), tag="error")
        self._log_ai_status_impl("Not started", f"{reason} {detail}".strip())
        if source == "agent_mode":
            # Put the caret where the prompt belongs so the fix is one keystroke.
            self._composer_placeholder_off()
            self.agent_goal_box.focus_set()
        else:
            self.goal_input.focus_set()

    def show_plan(self, plan, goal: str, goal_type: str,
                  context_hints: str = "", brief: dict = None):
        self._ui_call(self._plan_ready, plan, goal, goal_type, context_hints, brief)

    def _plan_ready(self, plan, goal, goal_type, context_hints, brief):
        """Auto-run starts at once; otherwise the plan waits for review in the right panel. A
        generic fallback plan is never auto-approved, whatever the mode."""
        if self._stop_requested:
            self.log_terminal("Stopped before the plan was ready.")
            self._log_ai_status_impl("Stopped", "stopped while planning")
            self.set_running(False)
            return
        if _settings.get().run_mode == "auto" and not getattr(plan, "generic", False):
            self._log_plan_card(plan, False)
            self.log_terminal("Auto-run: starting without review.")
            self.plan = plan
            self.update_checklist(plan)
            self._approve_plan(None, goal, goal_type, plan, context_hints, auto=True)
        else:
            self._show_plan_review(plan, goal, goal_type, context_hints, brief)

    def _log_plan_card(self, plan, generic: bool):
        headline = self.plan_headline(plan)
        if generic:
            self.ai_feed.set_result(False, f"GENERIC built-in plan \u00b7 {plan.live_count()} "
                                           "steps (Planner unavailable)")
        else:
            self.ai_feed.set_result(True, headline)
        titles = "\n".join(f"{i}. {s.title}" for i, s in enumerate(plan.steps, 1))
        self._log_ai_role_step_impl(
            "plan", headline, f"{plan.reasoning}\n\n{titles}", role=T.ROLE_BRAINSTORMING)

    @staticmethod
    def plan_headline(plan) -> str:
        n = plan.live_count()
        if getattr(plan, "edited", False):
            return f"{n} step{'s' if n != 1 else ''} \u00b7 edited by you"
        return f"Planner chose {n} step{'s' if n != 1 else ''} \u00b7 {plan.complexity} complexity"

    def _show_plan_review(self, plan, goal: str, goal_type: str, context_hints: str = "",
                          brief: dict = None, generic: bool = False):
        """Put the proposed plan in the right panel and wait for Approve & run / Edit / Cancel."""
        generic = generic or getattr(plan, "generic", False)
        self._log_plan_card(plan, generic)
        self.ai_feed.set_result(True, "Awaiting approval")
        self._plan_card = self.ai_feed._current
        if self._plan_card is not None:           # the same decision, inline in the timeline
            self._plan_card.add_actions([
                ("Approve & run", self.plan_section._approve, "primary"),
                ("Edit plan", self.plan_section.toggle_edit, "ghost"),
                ("Cancel", self.plan_section._cancel, "danger")])
        self._pending_run = (goal, goal_type)
        self.center_tabs.set("AI Agent Mode")
        self._reveal_right_panel()
        self.plan_section.show_review(plan, generic)
        self._log_ai_status_impl("Awaiting approval", "review the plan on the right, then Approve & run")

    def _on_plan_approve(self, plan):
        goal, goal_type = self._pending_run
        self._approve_plan(None, goal, goal_type, plan, getattr(self, "live_hints", ""))

    def _on_plan_cancel(self):
        self._cancel_plan(None)

    def _centre_on_parent(self, window, width: int, height: int):
        self.update_idletasks()
        x = self.winfo_rootx() + max((self.winfo_width() - width) // 2, 0)
        y = self.winfo_rooty() + max((self.winfo_height() - height) // 3, 0)
        window.geometry(f"{width}x{height}+{x}+{y}")

    def _approve_plan(self, modal, goal: str, goal_type: str,
                      plan=None, context_hints: str = "", auto: bool = False):
        if modal is not None:
            modal.destroy()
        self.plan_section.reviewing = False
        self._resolve_plan_card("completed")
        if plan.edited:
            plan.finalize_user_edits()
            if not plan.steps:
                self._log_ai_status_impl("Stopped", "the plan has no steps")
                self.set_running(False)
                return
            self._log_plan_change_impl("edit", f"Plan edited by you: {plan.live_count()} steps")
            self.update_checklist(plan)
        # Approval hands the run over: from here on the coding model executes.
        who = "Auto-run" if auto else "the user"
        self._log_ai_role_step_impl(
            "approval", "Approved" if not auto else "Auto-run",
            f"Handing the plan to the coding model · {self.get_coding_model()}",
            role="approval")
        self.ai_feed.set_result(True, "Plan accepted by Auto-run" if auto
                                else "Plan approved by the user")
        self.log_terminal(f"✅ Plan approved ({who}) — coding model takes over "
                          f"({self.get_coding_model()}).")
        self.plan = plan
        self.update_checklist(plan)                 # live checklist takes over from the review
        start_agent_thread(self, goal, goal_type, plan, context_hints)

    def _resolve_plan_card(self, state: str):
        card = getattr(self, "_plan_card", None)
        if card is not None:
            try:
                card.clear_actions()
                card.set_state(state)
            except Exception:
                pass
            self._plan_card = None

    def _cancel_plan(self, modal=None):
        self._resolve_plan_card("cancelled")
        if modal is not None:
            modal.destroy()
        self._log_ai_status_impl("Stopped", "plan cancelled before execution")
        self.log_terminal("⚠️  Plan cancelled by user.")
        self.set_running(False)

    # Agent core loops and tools were moved to agent_core.py and tools.py

    def _show_diff_impl(self, filepath: str):
        try:
            self.diff_panel.show(filepath)
        except Exception as e:
            self.log_terminal(f"⚠️  Diff error: {e}", tag="error")

    def record_change(self, path: str, before, after: str):
        """The agent wrote `path`. Called from the worker thread; the diff updates live."""
        self._ui_call(self.diff_panel.record, path, before, after)

    def _on_diff_event(self, kind: str, path: str, extra):
        if kind == "summary":
            n, add, rem, pend = extra
            self.tl_changes.set(f"{n} change{'s' if n != 1 else ''}" + (f" \u00b7 {pend} pending" if pend else ""),
                                T.ORANGE if pend else T.TEXT_SEC)
        elif kind in ("accepted", "rejected"):
            self.log_terminal(f"{'Accepted' if kind == 'accepted' else 'Rejected, restored'}: "
                              f"{self.diff_panel.rel(path)}", tag="info")
            self.refresh_file_tree()
        elif kind == "error":
            self.log_terminal(extra, tag="error")

    # Browser actions moved to browser.py
    # ── Planner failure: never silently replaced by a default plan ────────
    def show_planner_failure(self, data, reason, goal, goal_type, context_hints):
        self._ui_call(self._planner_failure_impl, data, reason, goal,
                      goal_type, context_hints)

    def _planner_failure_impl(self, data, reason, goal, goal_type, context_hints):
        card = data.get("error_card")
        if not card:
            r = llm.resolve_role("planner")
            card = {"role": "planner", "provider": r["provider"], "model": r["model"],
                    "kind": "no_plan" if "valid plan" in reason else "error",
                    "status": None, "attempts": 0, "tried": [],
                    "message": reason or data.get("error", "unknown error"),
                    "hint": "Retry, switch the Planner provider, or use the generic built-in plan."}
        self._show_llm_error_impl(card)
        self._log_ai_status_impl("Planner failed", "no plan was generated")
        self.log_terminal(f"Planner failed: {card['message']}", tag="error")

        dlg = ctk.CTkToplevel(self)
        dlg.title("Planner failed")
        dlg.configure(fg_color=T.BG_APP)
        dlg.transient(self)
        dlg.resizable(False, False)
        self._centre_on_parent(dlg, 560, 470)
        dlg.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(dlg, text="\u25b2  The Planner could not produce a plan", anchor="w",
                     text_color=T.RED, font=ctk.CTkFont(size=17, weight="bold")
                     ).grid(row=0, column=0, sticky="ew", padx=22, pady=(20, 8))
        status = f"HTTP {card['status']}" if card.get("status") else "-"
        info = (f"Provider : {card['provider']}\nModel    : {card['model'] or '(none)'}\n"
                f"Status   : {status}   ({card['kind']})")
        ctk.CTkLabel(dlg, text=info, anchor="w", justify="left", text_color=T.TEXT,
                     font=ctk.CTkFont(family=T.mono_family(), size=12)
                     ).grid(row=1, column=0, sticky="ew", padx=22)
        ctk.CTkLabel(dlg, text=_redact.redact(card["message"]), anchor="w", justify="left",
                     wraplength=510, text_color=T.TEXT_SEC, font=ctk.CTkFont(size=12)
                     ).grid(row=2, column=0, sticky="ew", padx=22, pady=(8, 2))
        ctk.CTkLabel(dlg, text=card["hint"], anchor="w", justify="left", wraplength=510,
                     text_color=T.ORANGE, font=ctk.CTkFont(size=12)
                     ).grid(row=3, column=0, sticky="ew", padx=22, pady=(2, 10))

        switch = ctk.CTkFrame(dlg, fg_color=T.BG_ELEV, corner_radius=10)
        cfgs = llm.configs()
        names = {c.name: pid for pid, c in cfgs.items() if c.enabled}
        prov_var = ctk.StringVar(value=cfgs[card["provider"]].name
                                 if card["provider"] in cfgs else next(iter(names), ""))
        ctk.CTkOptionMenu(switch, variable=prov_var, values=list(names) or [""],
                          width=200, height=28).grid(row=0, column=0, padx=10, pady=10)
        model_box = ctk.CTkComboBox(switch, values=[""], width=220, height=28)
        model_box.grid(row=0, column=1, padx=4)
        model_box.set(card["model"] or "")

        def on_prov(*_):
            pid = names.get(prov_var.get(), "")
            models = llm.models_for(pid)
            model_box.configure(values=models or [""])
            if models and model_box.get() not in models:
                model_box.set(models[0])
        prov_var.trace_add("write", on_prov)
        on_prov()

        def close():
            if dlg.winfo_exists():
                dlg.destroy()

        def retry():
            close()
            self.log_terminal("Retrying the Planner...")
            self._log_ai_status_impl("Planning", "retrying the Planner")
            start_planning_thread(self, goal, goal_type, context_hints)

        def apply_switch():
            pid, model = names.get(prov_var.get(), ""), model_box.get().strip()
            if not pid or not model:
                return
            _settings.get().set_role("planner", provider=pid, model=model, use_planner=False)
            self.role_panel.refresh()
            self.log_terminal(f"Planner switched to {cfgs[pid].name} / {model}")
            retry()

        ctk.CTkButton(switch, text="Apply & retry", width=100, height=28,
                      command=apply_switch).grid(row=0, column=2, padx=10)

        def toggle_switch():
            if switch.winfo_ismapped():
                switch.grid_remove()
            else:
                switch.grid(row=4, column=0, sticky="ew", padx=22, pady=(0, 8))

        def use_generic():
            close()
            plan = fallback_plan(goal, goal_type, context_hints)
            self.design_ctx = dict(self.design_ctx or {}, use_rb=False)   # a generic plan names no components
            self.log_terminal("Using the built-in GENERIC plan (Planner unavailable). "
                              "It is not tailored to your goal.", tag="error")
            self._show_plan_review(plan, goal, goal_type, context_hints, {}, generic=True)

        def cancel():
            close()
            self._log_ai_status_impl("Stopped", "run cancelled after Planner failure")
            self.set_running(False)

        foot = ctk.CTkFrame(dlg, fg_color="transparent")
        foot.grid(row=5, column=0, sticky="ew", padx=22, pady=(6, 18))
        ctk.CTkButton(foot, text="Retry", width=90, height=34, command=retry
                      ).pack(side="left")
        ctk.CTkButton(foot, text="Switch planner provider", width=170, height=34,
                      fg_color=T.BG_ELEV_2, hover_color=T.BG_HOVER, command=toggle_switch
                      ).pack(side="left", padx=8)
        ctk.CTkButton(foot, text="Use built-in plan (generic)", width=190, height=34,
                      fg_color=T.BG_ELEV_2, hover_color=T.BG_HOVER, text_color=T.ORANGE,
                      command=use_generic).pack(side="left")
        ctk.CTkButton(dlg, text="Cancel run", width=90, height=28, fg_color="transparent",
                      hover_color=T.BG_HOVER, text_color=T.TEXT_TERT, command=cancel
                      ).grid(row=6, column=0, pady=(0, 14))
        dlg.protocol("WM_DELETE_WINDOW", cancel)
        dlg.after(80, lambda: dlg.winfo_exists() and dlg.grab_set())

    # ── living plan hooks (called from the worker thread) ───────────────────
    def update_checklist(self, plan):
        snap = [(s.id, s.title, s.status) for s in plan.steps]
        self._ui_call(self._apply_checklist, snap, plan.complexity, plan.reasoning)

    def _apply_checklist(self, snap, complexity, reasoning):
        self._plan_snapshot = snap
        self.plan_section.update_plan(snap, complexity, reasoning)
        if self.ai_status_lbl.cget("text") == "Running":
            self._log_ai_status_impl("Running", "")       # step N of M follows the plan

    def plan_progress(self):
        """('step 4 of 12', active step title) from the live plan, or ('', '')."""
        snap = getattr(self, "_plan_snapshot", None)
        if not snap:
            return "", ""
        live = [s for s in snap if s[2] != "dropped"]
        done = sum(1 for s in live if s[2] == "done")
        active = next((s for s in live if s[2] == "active"), None)
        pos = live.index(active) + 1 if active else min(done + 1, len(live))
        return f"step {pos} of {len(live)}", (active[1] if active else "")

    def log_plan_change(self, kind: str, text: str):
        self._ui_call(self._log_plan_change_impl, kind, _redact.redact(text))

    def _log_plan_change_impl(self, kind: str, text: str):
        self._timeline_phase_steps += 1
        self.ai_feed.add_step(self._timeline_phase_steps, 0,
                              "note" if kind in ("rejected", "continue") else "plan",
                              target=text, timestamp=self._clock(), role=T.ROLE_BRAINSTORMING)
        self.log_terminal(text, tag="info")

    def ask_user(self, title: str, message: str, buttons) -> str:
        """Blocking prompt for worker threads. Returns the clicked button label; closing
        the dialog answers with the last button (the safe one: Stop / Skip)."""
        done, box = threading.Event(), {}
        self._ui_call(self._ask_user_impl, title, message, list(buttons), box, done)
        done.wait()
        return box.get("choice", buttons[-1])

    def _ask_user_impl(self, title, message, buttons, box, done):
        dlg = ctk.CTkToplevel(self)
        dlg.title(title)
        dlg.configure(fg_color=T.BG_APP)
        dlg.transient(self)
        dlg.resizable(False, False)
        self._centre_on_parent(dlg, 520, 240)
        dlg.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(dlg, text=title, anchor="w", text_color=T.ORANGE,
                     font=ctk.CTkFont(size=17, weight="bold")
                     ).grid(row=0, column=0, sticky="ew", padx=22, pady=(20, 6))
        ctk.CTkLabel(dlg, text=_redact.redact(message), anchor="w", justify="left", wraplength=470,
                     text_color=T.TEXT_SEC, font=ctk.CTkFont(size=12)
                     ).grid(row=1, column=0, sticky="ew", padx=22)

        def choose(label):
            if "choice" in box:
                return
            box["choice"] = label
            if dlg.winfo_exists():
                dlg.destroy()
            done.set()
        foot = ctk.CTkFrame(dlg, fg_color="transparent")
        foot.grid(row=2, column=0, sticky="w", padx=22, pady=(18, 18))
        for i, label in enumerate(buttons):
            primary = i == 0
            ctk.CTkButton(foot, text=label, width=130, height=34,
                          fg_color=T.BLUE if primary else T.BG_ELEV_2,
                          hover_color="#3B9BFF" if primary else T.BG_HOVER,
                          text_color="#FFFFFF" if primary else T.TEXT_SEC,
                          command=lambda l=label: choose(l)).pack(side="left", padx=(0, 8))
        dlg.protocol("WM_DELETE_WINDOW", lambda: choose(buttons[-1]))
        dlg.after(80, lambda: dlg.winfo_exists() and dlg.grab_set())

    def show_llm_error(self, data: dict):
        """Final provider failure (after retries/fallback): one clear error card."""
        card = data.get("error_card")
        if card:
            self._ui_call(self._show_llm_error_impl, card)

    def _show_llm_error_impl(self, c: dict):
        self.role_panel.set_activity(c.get("role", ""), "error")
        lines = [f"Provider : {c['provider']}", f"Model    : {c['model'] or '(none)'}",
                 f"Error    : {c['kind']}" + (f" (HTTP {c['status']})" if c.get("status") else ""),
                 f"Attempts : {c['attempts']}" + (f"   tried: {', '.join(c['tried'])}"
                                                   if len(c.get("tried", [])) > 1 else ""),
                 "", c["message"], "", c["hint"]]
        self._timeline_phase_steps += 1
        self.ai_feed.add_step(self._timeline_phase_steps, 0, "error",
                              target=f"{c['role'].title()} model failed",
                              timestamp=self._clock(), payload=_redact.redact("\n".join(lines)),
                              payload_label="Detail", prose=False, role=c["role"])
        self.ai_feed.set_result(False, f"{c['role'].title()} call failed: {c['kind']}")

    def _check_vram(self):
        """Non-blocking VRAM warning for local models that probably won't fit."""
        import vram
        from telemetry import gpu_stats
        try:
            total_mb = gpu_stats()[2]
        except Exception:
            total_mb = 0
        limit = round(total_mb / 1024, 1) if total_mb else 8.0
        msgs = []
        cfgs = llm.configs()
        for role in _settings.ROLES:
            r = llm.resolve_role(role)
            cfg = cfgs.get(r["provider"])
            if cfg and cfg.local:
                w = vram.warning(r["model"], r.get("num_ctx") or 0, limit)
                if w and w not in msgs:
                    msgs.append(w)
        text = "\n".join("⚠ " + m for m in msgs)
        self.vram_warn_lbl.configure(text=text)
        if text and text != getattr(self, "_last_vram_msg", ""):
            self.log_terminal(text, tag="error")
        self._last_vram_msg = text


# ── Entry point ───────────────────────────────────────────────────────────────
if __name__ == "__main__":
    app = AgentGUI()
    app.mainloop()