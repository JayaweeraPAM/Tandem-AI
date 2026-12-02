"""Main-window shell behaviour (title bar, menus, view switching, editor hooks, persistence).
Mixed into AgentGUI so agent.py only needs a few lines of wiring."""
from __future__ import annotations

import json
import os
import platform
import re
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from typing import List, Optional

import customtkinter as ctk

import branding
import editor_model as em
import llm
import paths
import redact as _redact
import settings as _settings
import theme as T
from app_actions import build_registry
from agent_map import AgentMap
from code_editor import CodeEditor
from palette import FindInFiles, Palette
from titlebar import MIN_H, MIN_W, VIEWS, TitleBar, WindowChrome

APP_VERSION = "1.0.0"
VIEW_NAMES = [n for n, _ in VIEWS]


class AppShell:
    # ── construction (called from AgentGUI._build_layout) ───────────────────────────────────
    def _build_titlebar(self):
        self.chrome = WindowChrome(self)
        self.registry = build_registry(self)
        self.chrome.enable()
        self.titlebar = TitleBar(self, self.registry, self.chrome, on_view=self.show_view,
                                 on_settings=self.open_settings)
        self.titlebar.grid(row=0, column=0, columnspan=3, sticky="ew")
        ctk.CTkFrame(self, height=1, fg_color=T.BORDER, corner_radius=0).grid(row=0, column=0, columnspan=3,
                                                                              sticky="sew")
        self.minsize(MIN_W, MIN_H)
        return self.titlebar

    def _build_editor_view(self, frame):
        """Replace the old text box in the Editor tab with the real editor."""
        frame.configure(fg_color=T.BG_APP)
        frame.grid_rowconfigure(0, weight=1)
        frame.grid_columnconfigure(0, weight=1)
        self.editor = CodeEditor(frame, self, workspace=lambda: self.current_workspace_path,
                                 recent=lambda: _settings.get().data["ui"].get("recent_files", []),
                                 owners=self.agent_owned_paths, branch=lambda: self._branch,
                                 on_status=self._shell_status)
        self.editor.grid(row=0, column=0, sticky="nsew", padx=0, pady=0)

    def _install_shell(self):
        """After the whole layout exists: shortcuts, view tracking, restore saved state."""
        self._branch = ""
        self._nav: List[tuple] = []
        self._nav_i = -1
        self._zoom = 1.0
        self._saved_geo = ""
        seg = getattr(self.center_tabs, "_segmented_button", None)
        if seg is not None:
            seg.grid_remove()                      # the title-bar switcher replaces the tab row
        ct = self.center_tabs
        orig_grid = ct._configure_grid

        def flat_grid():                    # the hidden tab row must not reserve any height
            orig_grid()
            for r in (0, 1, 2):
                ct.grid_rowconfigure(r, minsize=0)
        ct._configure_grid = flat_grid
        flat_grid()
        try:
            ct.grid_configure(pady=(0, 4), padx=(8, 12))
        except Exception:
            pass
        orig_set = self.center_tabs.set

        def set_view(name):
            orig_set(name)
            self._view_changed(name)
        self.center_tabs.set = set_view
        self.registry.install_shortcuts(self, on_blocked=lambda a, why: self.log_terminal(
            f"⛔ {a.text()}: {why}", tag="info"))
        for title, letter in self.registry.mnemonics.items():
            self.bind_all(f"<Alt-{letter}>", lambda e, l=letter: (self.titlebar.alt_open(l), "break")[1])
        self.protocol("WM_DELETE_WINDOW", self.on_close_request)
        self.agent_map = AgentMap(self)
        self.team = None
        self.after(200, self._restore_state)
        self.after(300, self._refresh_branch)

    # ── views ───────────────────────────────────────────────────────────────────────────
    @property
    def current_view(self) -> str:
        try:
            return self.center_tabs.get()
        except Exception:
            return "AI Agent Mode"

    def show_view(self, name: str) -> None:
        if name in VIEW_NAMES:
            self.center_tabs.set(name)

    def _view_changed(self, name: str):
        self.titlebar.set_active(name)
        if name == "Editor":
            self.editor.text.focus_set()
        if name == "Visual QA":
            try:
                self.visual_qa.refresh()       # pick up whatever the last verify round recorded
            except Exception:
                pass
        try:
            _settings.get().set_ui(view=name)
        except Exception:
            pass

    def run_action(self, aid: str) -> bool:
        return self.registry.run(aid)

    # ── window state ───────────────────────────────────────────────────────────────────
    def _restore_state(self):
        ui = _settings.get().data["ui"]
        geo = ui.get("geometry", "")
        m = re.match(r"^(\d+)x(\d+)([+-]\d+)([+-]\d+)$", geo or "")
        if m:
            w, h, x, y = int(m[1]), int(m[2]), int(m[3]), int(m[4])
            sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
            w, h = max(MIN_W, min(w, sw)), max(MIN_H, min(h, sh))
            x, y = max(-w // 2, min(x, sw - 100)), max(0, min(y, sh - 80))
            self.geometry(f"{w}x{h}+{x}+{y}")
        z = float(ui.get("zoom", 1.0) or 1.0)
        if abs(z - 1.0) > 0.01:
            self.zoom(0, absolute=z)
        view = ui.get("view", "AI Agent Mode")
        self.show_view(view if view in VIEW_NAMES else "AI Agent Mode")
        if ui.get("maximized") and self.chrome.custom:
            self.after(150, self.chrome.toggle_maximize)
        elif ui.get("maximized"):
            self.after(150, lambda: self.state("zoomed"))
        self.titlebar.relayout()
        self.titlebar.set_active(self.current_view)

    def _save_state(self):
        try:
            maximized = self.chrome.is_maximized()
            fields = {"view": self.current_view, "maximized": bool(maximized), "zoom": self._zoom}
            geo = self.chrome._normal if (self.chrome.custom and maximized and self.chrome._normal) else self.geometry()
            if geo:
                fields["geometry"] = geo
            _settings.get().set_ui(**fields)
        except Exception:
            pass

    def on_close_request(self):
        try:
            if self.editor.has_dirty() and not self.editor.close_all():
                return                                   # the user cancelled
        except Exception:
            pass
        self._save_state()
        try:
            from orchestrator import procs
            procs.kill_all()
        except Exception:
            pass
        self.destroy()

    def zoom(self, delta: float, absolute: Optional[float] = None):
        z = absolute if absolute else (1.0 if delta == 0 else round(max(0.7, min(1.6, self._zoom + delta)), 2))
        self._zoom = z
        ctk.set_widget_scaling(z)
        ctk.set_window_scaling(z)
        _settings.get().set_ui(zoom=z)
        self.after(100, self.titlebar.relayout)

    def toggle_sidebar(self):
        if self.sb_outer.winfo_ismapped():
            self.sb_outer.grid_remove()
        else:
            self.sb_outer.grid()

    def toggle_right_panel(self):
        if getattr(self, "_wide", True):
            if self.right_panel.winfo_ismapped():
                self.right_panel.grid_remove()
            else:
                self.right_panel.grid()
        else:
            self.toggle_drawer()

    # ── status pills (live in the bottom status bar) ───────────────────────────────────────
    def _shell_status(self):
        pass

    def open_agent_map(self):
        self.agent_map.open()

    # ── team engine hooks ─────────────────────────────────────────────────────────────────
    def ask_text_now(self, title: str, message: str, default: str = ""):
        """Blocking text prompt (UI thread). None when cancelled."""
        return ctk.CTkInputDialog(text=message, title=title).get_input()

    def review_json(self, title: str, data: dict):
        """Editable JSON approval dialog (UI thread). Returns the edited dict, or None on cancel."""
        dlg = ctk.CTkToplevel(self)
        dlg.title(title)
        dlg.geometry("720x560")
        dlg.configure(fg_color=T.BG_APP)
        dlg.transient(self)
        box = ctk.CTkTextbox(dlg, fg_color=T.BG_ELEV, font=ctk.CTkFont(family=T.mono_family(), size=12))
        box.pack(fill="both", expand=True, padx=12, pady=(12, 6))
        box.insert("1.0", json.dumps(data, indent=2, ensure_ascii=False))
        err = ctk.CTkLabel(dlg, text="", text_color=T.RED, anchor="w")
        err.pack(fill="x", padx=14)
        out = {"v": None}

        def ok():
            try:
                out["v"] = json.loads(box.get("1.0", "end"))
            except ValueError as e:
                err.configure(text=f"Not valid JSON: {e}")
                return
            dlg.destroy()
        row = ctk.CTkFrame(dlg, fg_color="transparent")
        row.pack(fill="x", padx=12, pady=10)
        ctk.CTkButton(row, text="Approve", width=110, fg_color=T.BLUE, command=ok).pack(side="right", padx=4)
        ctk.CTkButton(row, text="Cancel", width=90, fg_color=T.BG_ELEV_2, command=dlg.destroy).pack(side="right")
        dlg.protocol("WM_DELETE_WINDOW", dlg.destroy)
        dlg.after(100, lambda: dlg.winfo_exists() and dlg.grab_set())
        self.wait_window(dlg)
        return out["v"]

    def team_stage(self, stage: str, detail: str = ""):
        titles = {"enhance": "Enhancing the request", "analyze": "Planning the team", "execute": "Agents are working",
                  "final": "Checking the acceptance criteria", "done": "Done", "stopped": "Stopped",
                  "failed": "Failed", "not_done": "Finished with open items", "resume": "Resuming"}
        self.log_ai_status(titles.get(stage, stage).split(" ")[0], detail[:80])
        self.ai_feed.add_note(titles.get(stage, stage), detail, kind="note", timestamp=self._clock())

    def team_finished(self, res: dict):
        self.set_running(False)
        self.refresh_file_tree()
        body = res.get("detail", "")
        if res.get("report"):
            body += f"\n\nReport: {res['report']}"
        self.ai_feed.add_note("Team run " + res.get("status", ""), body, kind="note", timestamp=self._clock(),
                              prose=True)
        self.log_terminal(f"Team run {res.get('status')}: {res.get('detail', '')[:200]}")

    def start_team(self, goal: str, hints: str):
        import team_run
        self.agent_goal_box.delete("1.0", "end")
        self._composer_empty = True
        self.current_goal = goal
        self.ai_feed.add_goal(goal, "Team", hints, self._clock())
        self.set_running(True)
        self.log_terminal(f"\n\U0001F680 Team goal: {goal}")
        team_run.start(self, goal, hints)

    # ── editor integration ──────────────────────────────────────────────────────────────
    def open_file_in_editor(self, path, line: Optional[int] = None, preview: bool = False):
        path = str(path)
        self.show_view("Editor")
        self.editor.open_file(path, line, preview)
        self._push_nav(path, line)
        self._remember_file(path)

    def _remember_file(self, path: str):
        ui = _settings.get().data["ui"]
        rec = [p for p in ui.get("recent_files", []) if p != path]
        _settings.get().set_ui(recent_files=([path] + rec)[:12])

    def recent_label(self, i: int) -> str:
        rec = [p for p in _settings.get().data["ui"].get("recent_files", []) if os.path.isfile(p)]
        return os.path.basename(rec[i]) if i < len(rec) else "(none)"

    def open_recent(self, i: int):
        rec = [p for p in _settings.get().data["ui"].get("recent_files", []) if os.path.isfile(p)]
        if i < len(rec):
            self.open_file_in_editor(rec[i])

    def new_file(self):
        from tkinter import filedialog
        p = filedialog.asksaveasfilename(initialdir=self.current_workspace_path, title="New File",
                                         parent=self)
        if not p:
            return
        try:
            Path(p).parent.mkdir(parents=True, exist_ok=True)
            Path(p).touch()
        except OSError as e:
            self.log_terminal(f"⚠️  Could not create {p}: {e}", tag="error")
            return
        self.refresh_file_tree()
        self.open_file_in_editor(p)

    def close_workspace(self):
        if not self.editor.close_all():
            return
        self.current_workspace_path = str(paths.new_build_workspace()) if hasattr(paths, "new_build_workspace") \
            else self.current_workspace_path
        self.refresh_file_tree()
        self.refresh_memory_panel()
        self._refresh_header()

    def find_in_files(self):
        FindInFiles(self)

    def goto_line_dialog(self):
        dlg = ctk.CTkInputDialog(text="Line number:", title="Go to Line")
        v = dlg.get_input()
        if v and v.strip().isdigit():
            self.editor.goto_line(int(v.strip()))

    def open_palette(self, mode: str = "commands"):
        Palette(self, self.registry, mode)

    def agent_owned_paths(self) -> dict:
        g = Path(self.current_workspace_path) / ".tandem" / "graph.json"
        try:
            return {a["id"]: a.get("owned_paths", []) for a in json.loads(g.read_text(encoding="utf-8"))["agents"]}
        except (OSError, ValueError, KeyError):
            return {}

    def _refresh_branch(self):
        ws = self.current_workspace_path

        def work():
            try:
                out = subprocess.run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=ws, capture_output=True,
                                     text=True, timeout=5).stdout.strip()
            except Exception:
                out = ""
            self._branch = out if out and "fatal" not in out else ""
        threading.Thread(target=work, daemon=True).start()
        self.after(15000, self._refresh_branch)

    # navigation history (Go > Back / Forward)
    def _push_nav(self, path, line):
        if getattr(self, "_navigating", False):
            return
        self._nav = self._nav[: self._nav_i + 1] + [(path, line)]
        self._nav_i = len(self._nav) - 1

    def can_nav(self, d: int) -> bool:
        return 0 <= self._nav_i + d < len(self._nav)

    def nav(self, d: int):
        if self.can_nav(d):
            self._nav_i += d
            self._navigating = True
            try:
                p, line = self._nav[self._nav_i]
                self.show_view("Editor")
                self.editor.open_file(p, line)
            finally:
                self._navigating = False

    def go_to_plan_step(self):
        plan = getattr(self, "plan", None)
        if not plan:
            return
        win = ctk.CTkToplevel(self)
        win.title("Plan steps")
        win.geometry("620x420")
        win.configure(fg_color=T.BG_APP)
        box = ctk.CTkTextbox(win, fg_color=T.BG_ELEV, font=ctk.CTkFont(size=12))
        box.pack(fill="both", expand=True, padx=10, pady=10)
        for s in plan.steps:
            box.insert("end", f"[{s.status}] {s.id}  {s.title}\n    {s.instruction[:300]}\n\n")
        box.configure(state="disabled")

    # ── agent awareness hooks (called from agent.py) ──────────────────────────────────────
    def editor_agent_lock(self, path: str):
        self._ui_call(self.editor.agent_lock, path)

    def editor_agent_wrote(self, path: str, before, after: str):
        self._ui_call(self.editor.agent_wrote, path, before, after)

    def ask_agent_about(self, context: str):
        roles = list(_settings.ROLES)
        dlg = ctk.CTkToplevel(self)
        dlg.title("Ask agent")
        dlg.geometry("560x330")
        dlg.configure(fg_color=T.BG_APP)
        dlg.transient(self)
        role_var = tk.StringVar(value=roles[0])
        ctk.CTkOptionMenu(dlg, values=roles, variable=role_var, width=160).pack(anchor="w", padx=14, pady=(14, 6))
        q = ctk.CTkTextbox(dlg, height=90, fg_color=T.BG_ELEV)
        q.pack(fill="x", padx=14)
        q.insert("1.0", "Explain what this does and point out any bugs.")
        out = ctk.CTkTextbox(dlg, fg_color=T.BG_ELEV, font=ctk.CTkFont(size=12))
        out.pack(fill="both", expand=True, padx=14, pady=8)

        def ask():
            prompt = _redact.redact(f"{q.get('1.0', 'end').strip()}\n\n{context}")
            out.delete("1.0", "end")
            out.insert("1.0", "Asking…")

            def work():
                data = llm.call_role(role_var.get(), prompt, notify=lambda m: None)
                text = data.get("response") or ("Error: " + str(data.get("error")))
                dlg.after(0, lambda: (out.delete("1.0", "end"), out.insert("1.0", _redact.redact(text))))
            threading.Thread(target=work, daemon=True).start()
        ctk.CTkButton(dlg, text="Ask", width=90, command=ask).pack(anchor="e", padx=14, pady=(0, 10))

    def add_hint(self, context: str):
        try:
            cur = self.agent_hint_entry.get().strip()
            snippet = " ".join(context.split())[:240]
            self.agent_hint_entry.delete(0, "end")
            self.agent_hint_entry.insert(0, (cur + " | " if cur else "") + snippet)
            self.show_view("AI Agent Mode")
        except Exception:
            pass

    # ── checkpoints / processes ────────────────────────────────────────────────────────
    def checkpoints(self) -> List[str]:
        try:
            out = subprocess.run(["git", "tag", "--list", "checkpoint-*", "--sort=creatordate"],
                                 cwd=self.current_workspace_path, capture_output=True, text=True, timeout=5).stdout
            return [t for t in out.split() if t]
        except Exception:
            return []

    def rollback_last_checkpoint(self):
        tags = self.checkpoints()
        if not tags:
            return
        choice = self.ask_user("Roll back?", f"Reset the workspace branch to {tags[-1]}? Later commits are "
                                             "discarded (their branches stay).", ["Roll back", "Cancel"])
        if choice == "Roll back":
            from orchestrator.worktrees import Repo
            repo = Repo(self.current_workspace_path)
            repo.base = subprocess.run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=self.current_workspace_path,
                                       capture_output=True, text=True).stdout.strip() or "main"
            repo.rollback(tags[-1])
            self.refresh_file_tree()
            self.log_terminal(f"↩ Rolled back to {tags[-1]}")

    def kill_processes(self):
        try:
            from orchestrator import procs
            n = procs.kill_all()
            self.log_terminal(f"Killed {n} process tree(s) started by the agent.")
        except Exception as e:
            self.log_terminal(f"Kill failed: {e}", tag="error")

    # ── Help ────────────────────────────────────────────────────────────────────────────
    def open_docs(self):
        d = Path(__file__).resolve().parent / "docs"
        target = d if d.is_dir() else Path(__file__).resolve().parent / "README.md"
        try:
            os.startfile(str(target)) if sys.platform == "win32" else subprocess.Popen(["xdg-open", str(target)])
        except Exception as e:
            self.log_terminal(f"Could not open {target}: {e}", tag="error")

    def show_shortcuts(self):
        win = ctk.CTkToplevel(self)
        win.title("Keyboard Shortcuts")
        win.geometry("520x560")
        win.configure(fg_color=T.BG_APP)
        box = ctk.CTkTextbox(win, fg_color=T.BG_ELEV, font=ctk.CTkFont(family=T.mono_family(), size=12))
        box.pack(fill="both", expand=True, padx=10, pady=10)
        for a in self.registry.palette():
            if a.shortcut:
                box.insert("end", f"{a.shortcut:<18} {a.text()}\n")
        box.configure(state="disabled")

    def copy_debug_report(self):
        cfgs = llm.configs()
        lines = [f"Tandem AI {APP_VERSION}", f"Python {sys.version.split()[0]} on {platform.platform()}",
                 f"Workspace: {self.current_workspace_path}", f"View: {self.current_view}", ""]
        for role in _settings.ROLES:
            r = llm.resolve_role(role)
            lines.append(f"{role}: {r['provider']} / {r['model']}  status={llm.status.get(r['provider'], ('?',))[0]}")
        lines.append("providers: " + ", ".join(f"{k}({'on' if c.enabled else 'off'})" for k, c in cfgs.items()))
        try:
            lines += ["", "--- terminal (last 60 lines) ---"] + self.terminal_box.get("1.0", "end").splitlines()[-60:]
        except Exception:
            pass
        text = _redact.redact("\n".join(lines))
        self.clipboard_clear()
        self.clipboard_append(text)
        self.log_terminal("Debug report copied to the clipboard (API keys redacted).")

    def open_logs_folder(self):
        p = paths.DATA_DIR
        p.mkdir(parents=True, exist_ok=True)
        try:
            os.startfile(str(p)) if sys.platform == "win32" else subprocess.Popen(["xdg-open", str(p)])
        except Exception as e:
            self.log_terminal(f"Could not open {p}: {e}", tag="error")

    def show_about(self):
        win = ctk.CTkToplevel(self)
        win.title("About Tandem AI")
        win.geometry("380x330")
        win.configure(fg_color=T.BG_APP)
        win.resizable(False, False)
        win.transient(self)
        img = branding.logo(96)
        if img:
            ctk.CTkLabel(win, text="", image=img).pack(pady=(26, 8))
        ctk.CTkLabel(win, text="TANDEM AI", text_color=T.TEXT,
                     font=ctk.CTkFont(family=T.ui_family(), size=20, weight="bold")).pack()
        ctk.CTkLabel(win, text=f"Version {APP_VERSION}", text_color=T.TEXT_SEC).pack(pady=(2, 10))
        ctk.CTkLabel(win, text="Local + cloud multi-model coding agent.\nCreated by ",
                     text_color=T.TEXT_SEC, justify="center").pack()
        ctk.CTkButton(win, text="OK", width=90, command=win.destroy).pack(pady=18)
        branding.apply_window_icon(win)

    def export_settings(self):
        self.open_settings()
        try:
            self._settings_win._export()
        except Exception:
            pass

    def import_settings(self):
        self.open_settings()
        try:
            self._settings_win._import()
        except Exception:
            pass
