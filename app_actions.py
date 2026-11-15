"""Builds the menu/command registry for the main window. Every menu item and palette entry comes
from here; shortcuts are defined once, in this file."""
from __future__ import annotations

import os

from actions import Action, Registry, SEP

VIEW_KEYS = [("AI Agent Mode", "Ctrl+1"), ("Diff View", "Ctrl+2"), ("Model Monitor", "Ctrl+3"),
             ("Editor", "Ctrl+4"), ("Terminal", "Ctrl+5")]


def build_registry(app) -> Registry:
    r = Registry()
    ed = lambda: app.editor                                            # noqa: E731
    in_editor = lambda: app.current_view == "Editor" and app.editor.doc is not None   # noqa: E731
    editable = lambda: in_editor() and not app.editor.doc.readonly                     # noqa: E731
    running = lambda: bool(getattr(app, "_agent_running", False))                      # noqa: E731
    have_ws = lambda: os.path.isdir(app.current_workspace_path)                        # noqa: E731

    def add(id_, label, shortcut="", handler=None, enabled=None, why="", bind=True):
        return r.add(Action(id_, label, shortcut, handler, enabled, why, bind))

    def native(event):
        def go():
            w = app.focus_get()
            if w is not None:
                w.event_generate(event)
        return go

    # ── File ────────────────────────────────────────────────────────────────────────
    add("file.new", "New File", "Ctrl+N", app.new_file)
    add("file.open_folder", "Open Folder…", "Ctrl+K Ctrl+O", app.browse_workspace_folder)
    for i in range(6):
        add(f"file.recent.{i}", (lambda i=i: app.recent_label(i)), "", (lambda i=i: app.open_recent(i)),
            (lambda i=i: app.recent_label(i) != "(none)"), "No recent item")
    add("file.save", "Save", "Ctrl+S", lambda: ed().save(), editable, "No editable file is open")
    add("file.save_all", "Save All", "Ctrl+Alt+S", lambda: ed().save_all(),
        lambda: any(d.dirty for d in ed().docs.values()) or bool(ed().docs), "No files are open")
    add("file.close_editor", "Close Editor", "Ctrl+W", lambda: ed().close_file(), lambda: bool(ed().docs),
        "No file is open")
    add("file.close_workspace", "Close Workspace", "", app.close_workspace, have_ws, "No workspace")
    add("file.export", "Export Settings (no keys)", "", app.export_settings)
    add("file.import", "Import Settings", "", app.import_settings)
    add("file.exit", "Exit", "", app.on_close_request)
    r.menu("File", ["file.new", "file.open_folder", ("Open Recent", [f"file.recent.{i}" for i in range(6)]), SEP,
                    "file.save", "file.save_all", "file.close_editor", "file.close_workspace", SEP,
                    "file.export", "file.import", SEP, "file.exit"], "f")

    # ── Edit ────────────────────────────────────────────────────────────────────────
    add("edit.undo", "Undo", "Ctrl+Z", native("<<Undo>>"), None, "", bind=False)
    add("edit.redo", "Redo", "Ctrl+Y", native("<<Redo>>"), None, "", bind=False)
    add("edit.cut", "Cut", "Ctrl+X", native("<<Cut>>"), None, "", bind=False)
    add("edit.copy", "Copy", "Ctrl+C", native("<<Copy>>"), None, "", bind=False)
    add("edit.paste", "Paste", "Ctrl+V", native("<<Paste>>"), None, "", bind=False)
    add("edit.find", "Find", "Ctrl+F", lambda: ed().show_find(False), in_editor, "Open a file in the Editor first")
    add("edit.replace", "Replace", "Ctrl+H", lambda: ed().show_find(True), editable, "Open an editable file first")
    add("edit.find_files", "Find in Files", "Ctrl+Shift+F", app.find_in_files, have_ws, "No workspace")
    r.menu("Edit", ["edit.undo", "edit.redo", SEP, "edit.cut", "edit.copy", "edit.paste", SEP, "edit.find",
                    "edit.replace", "edit.find_files"], "e")

    # ── Selection ───────────────────────────────────────────────────────────────────
    add("sel.all", "Select All", "Ctrl+A", lambda: ed().select_all(), in_editor, "Open a file in the Editor first",
        bind=False)
    add("sel.expand", "Expand Selection", "Shift+Alt+Right", lambda: ed().expand_selection(), in_editor,
        "Open a file in the Editor first", bind=False)
    add("sel.cursor_above", "Add Cursor Above", "", None, None, "Multiple cursors are not supported by this editor")
    add("sel.cursor_below", "Add Cursor Below", "", None, None, "Multiple cursors are not supported by this editor")
    add("sel.next", "Select Next Occurrence", "Ctrl+D", lambda: ed().select_next_occurrence(), in_editor,
        "Open a file in the Editor first")
    r.menu("Selection", ["sel.all", "sel.expand", SEP, "sel.cursor_above", "sel.cursor_below", "sel.next"], "s")

    # ── View ────────────────────────────────────────────────────────────────────────
    for name, key in VIEW_KEYS:
        add(f"view.{name}", name, key, (lambda n=name: app.show_view(n)))
    add("view.agent_map", "Agent Map", "Ctrl+Shift+M", app.open_agent_map)
    add("view.palette", "Command Palette…", "Ctrl+Shift+P", lambda: app.open_palette("commands"))
    add("view.sidebar", "Toggle Sidebar", "Ctrl+B", app.toggle_sidebar)
    add("view.right_panel", "Toggle Right Panel", "", app.toggle_right_panel,
        lambda: app.current_view == "AI Agent Mode", "The right panel belongs to AI Agent Mode")
    add("view.zoom_in", "Zoom In", "Ctrl+=", lambda: app.zoom(+0.1))
    add("view.zoom_out", "Zoom Out", "Ctrl+-", lambda: app.zoom(-0.1))
    add("view.zoom_reset", "Reset Zoom", "Ctrl+0", lambda: app.zoom(0))
    add("view.wrap", "Toggle Word Wrap", "Alt+Z", lambda: ed().toggle_wrap(), in_editor, "Open a file first")
    add("view.minimap", "Toggle Minimap", "", lambda: ed().toggle_minimap(), in_editor, "Open a file first")
    r.menu("View", [f"view.{n}" for n, _ in VIEW_KEYS] + [SEP, "view.agent_map", "view.palette", SEP, "view.sidebar",
                    "view.right_panel", SEP, "view.zoom_in", "view.zoom_out", "view.zoom_reset", SEP, "view.wrap",
                    "view.minimap"], "v")

    # ── Go ──────────────────────────────────────────────────────────────────────────
    add("go.file", "Go to File…", "Ctrl+P", lambda: app.open_palette("files"), have_ws, "No workspace")
    add("go.line", "Go to Line…", "Ctrl+G", app.goto_line_dialog, in_editor, "Open a file in the Editor first")
    add("go.next", "Next Editor", "Ctrl+PageDown", lambda: ed().next_tab(1), lambda: len(ed().order) > 1,
        "Fewer than two files are open")
    add("go.prev", "Previous Editor", "Ctrl+PageUp", lambda: ed().next_tab(-1), lambda: len(ed().order) > 1,
        "Fewer than two files are open")
    add("go.agent", "Go to Agent…", "", app.open_agent_map)
    add("go.plan_step", "Go to Plan Step…", "", app.go_to_plan_step,
        lambda: bool(getattr(app, "plan", None)), "There is no plan yet")
    add("go.back", "Back", "Alt+Left", lambda: app.nav(-1), lambda: app.can_nav(-1), "Nothing to go back to")
    add("go.forward", "Forward", "Alt+Right", lambda: app.nav(+1), lambda: app.can_nav(+1), "Nothing to go forward to")
    r.menu("Go", ["go.file", "go.line", SEP, "go.next", "go.prev", SEP, "go.agent", "go.plan_step", SEP, "go.back",
                  "go.forward"], "g")

    # ── Run ─────────────────────────────────────────────────────────────────────────
    add("run.agent", "Run Agent", "Ctrl+Enter", lambda: app.start_agent_pipeline(source="agent_mode"),
        lambda: not running(), "An agent run is already in progress")
    add("run.approve", "Approve Plan", "", lambda: app.plan_section._approve(),
        lambda: bool(getattr(app.plan_section, "reviewing", False)), "No plan is waiting for approval")
    add("run.pause", "Pause", "", None, None, "Pausing a run is not supported yet")
    add("run.resume", "Resume", "", None, None, "Pausing a run is not supported yet")
    add("run.stop", "Stop", "Ctrl+Shift+.", app.request_stop, running, "No run is in progress")
    add("run.validators", "Run Validators", "", None, None,
        "Validators run inside a Team-engine run; a standalone trigger is not wired up yet")
    add("run.approve_each", "Toggle “Approve each command”", "", None, None,
        "Per-command approval does not exist yet (plans are approved as a whole)")
    add("run.rollback", "Rollback to Last Checkpoint", "", app.rollback_last_checkpoint,
        lambda: bool(app.checkpoints()) and not running(), "No checkpoint tags in this workspace (or a run is active)")
    r.menu("Run", ["run.agent", "run.approve", SEP, "run.pause", "run.resume", "run.stop", SEP, "run.validators",
                   "run.approve_each", SEP, "run.rollback"], "r")

    # ── Terminal ───────────────────────────────────────────────────────────────────
    add("term.new", "New Terminal", "", lambda: app.show_view("Terminal"))
    add("term.clear", "Clear", "", app.clear_log)
    add("term.kill", "Kill Terminal", "", app.kill_processes)
    add("term.split", "Split Terminal", "", None, None, "The Terminal is a single read-only log")
    r.menu("Terminal", ["term.new", "term.clear", "term.kill", "term.split"], "t")

    # ── Help ────────────────────────────────────────────────────────────────────────
    add("help.docs", "Documentation", "", app.open_docs)
    add("help.shortcuts", "Keyboard Shortcuts", "", app.show_shortcuts)
    add("help.debug", "Copy Debug Report (keys redacted)", "", app.copy_debug_report)
    add("help.logs", "Open Logs Folder", "", app.open_logs_folder)
    add("help.about", "About Tandem AI", "", app.show_about)
    r.menu("Help", ["help.docs", "help.shortcuts", SEP, "help.debug", "help.logs", SEP, "help.about"], "h")
    return r
