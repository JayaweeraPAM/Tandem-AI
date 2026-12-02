"""Custom VS Code-style title bar: app icon + menu bar (left), centred logo, view switcher +
settings + window controls (right). On Windows the native caption is removed (frameless) while
keeping the taskbar entry, native drag with Aero Snap, and native edge resizing."""
from __future__ import annotations

import sys
import tkinter as tk
from typing import Callable, Dict, List, Optional

import customtkinter as ctk

import branding
import theme as T
from actions import Registry, SEP

VIEWS = [("AI Agent Mode", "✦"), ("Diff View", "±"), ("Visual QA", "◉"), ("Model Monitor", "◔"),
         ("Editor", "✎"), ("Terminal", ">_")]
BAR_H = 40
MIN_W, MIN_H = 900, 600
HAMBURGER_BELOW = 1100


class Tooltip:
    def __init__(self, widget, text: str):
        self.w, self.text, self.tip = widget, text, None
        widget.bind("<Enter>", self._show, add="+")
        widget.bind("<Leave>", self._hide, add="+")

    def _show(self, _e=None):
        if self.tip or not self.text:
            return
        text = self.text() if callable(self.text) else self.text
        if not text:
            return
        self.tip = tk.Toplevel(self.w)
        self.tip.wm_overrideredirect(True)
        self.tip.wm_geometry(f"+{self.w.winfo_rootx()}+{self.w.winfo_rooty() + self.w.winfo_height() + 4}")
        tk.Label(self.tip, text=text, bg=T.BG_ELEV_2, fg=T.TEXT, padx=8, pady=3, bd=1, relief="solid",
                 font=(T.ui_family(), 9)).pack()

    def _hide(self, _e=None):
        if self.tip:
            self.tip.destroy()
            self.tip = None


class WindowChrome:
    """Frameless window on Windows. Everywhere else (or on failure) the native frame stays."""

    def __init__(self, win):
        self.win = win
        self.custom = False
        self.maximized = False
        self._normal = None
        self.hwnd = 0

    def _api(self):
        import ctypes
        return ctypes.windll.user32

    def enable(self) -> bool:
        if sys.platform != "win32":
            return False
        try:
            self.win.update_idletasks()
            self.win.overrideredirect(True)
            self.win.update_idletasks()
            u = self._api()
            self.hwnd = u.GetAncestor(self.win.winfo_id(), 2) or self.win.winfo_id()
            GWL_STYLE, GWL_EXSTYLE = -16, -20
            WS_THICKFRAME, WS_MINIMIZEBOX, WS_MAXIMIZEBOX, WS_SYSMENU = 0x40000, 0x20000, 0x10000, 0x80000
            WS_EX_APPWINDOW, WS_EX_TOOLWINDOW = 0x40000, 0x80
            st = u.GetWindowLongW(self.hwnd, GWL_STYLE)
            u.SetWindowLongW(self.hwnd, GWL_STYLE, st | WS_THICKFRAME | WS_MINIMIZEBOX | WS_MAXIMIZEBOX | WS_SYSMENU)
            ex = u.GetWindowLongW(self.hwnd, GWL_EXSTYLE)
            u.SetWindowLongW(self.hwnd, GWL_EXSTYLE, (ex & ~WS_EX_TOOLWINDOW) | WS_EX_APPWINDOW)
            # SWP_NOMOVE|NOSIZE|NOZORDER|FRAMECHANGED
            u.SetWindowPos(self.hwnd, 0, 0, 0, 0, 0, 0x0002 | 0x0001 | 0x0004 | 0x0020)
            self.custom = True
            # a taskbar button needs the window re-mapped once the style changed
            self.win.withdraw()
            self.win.after(30, self.win.deiconify)
        except Exception:
            self.custom = False
            try:
                self.win.overrideredirect(False)
            except Exception:
                pass
        return self.custom

    def start_move(self, event=None):
        if not self.custom:
            return
        if self.maximized:                       # dragging a maximised window restores it under the cursor
            self.toggle_maximize()
        try:
            u = self._api()
            u.ReleaseCapture()
            u.SendMessageW(self.hwnd, 0x00A1, 2, 0)          # WM_NCLBUTTONDOWN, HTCAPTION: native drag + Aero Snap
        except Exception:
            pass

    def _work_area(self):
        import ctypes
        from ctypes import wintypes
        u = self._api()

        class MI(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("rc", wintypes.RECT), ("wa", wintypes.RECT), ("fl", wintypes.DWORD)]
        mon = u.MonitorFromWindow(self.hwnd, 2)
        mi = MI()
        mi.cb = ctypes.sizeof(MI)
        u.GetMonitorInfoW(mon, ctypes.byref(mi))
        return mi.wa.left, mi.wa.top, mi.wa.right - mi.wa.left, mi.wa.bottom - mi.wa.top

    def toggle_maximize(self):
        if not self.custom:
            try:
                self.win.state("normal" if self.win.state() == "zoomed" else "zoomed")
            except tk.TclError:
                pass
            return
        if self.maximized:
            if self._normal:
                self.win.geometry(self._normal)
            self.maximized = False
        else:
            self._normal = self.win.geometry()
            x, y, w, h = self._work_area()
            self.win.geometry(f"{w}x{h}+{x}+{y}")
            self.maximized = True

    def minimize(self):
        if self.custom:
            try:
                self._api().ShowWindow(self.hwnd, 6)
                return
            except Exception:
                pass
        self.win.iconify()

    def is_maximized(self) -> bool:
        return self.maximized if self.custom else self.win.state() == "zoomed"


class TitleBar(ctk.CTkFrame):
    """The single custom row. `registry` supplies the menus; `on_view(name)` switches views."""

    def __init__(self, app, registry: Registry, chrome: WindowChrome, on_view: Callable[[str], None],
                 on_settings: Callable[[], None]):
        super().__init__(app, fg_color=T.BG_SIDE, corner_radius=0, height=BAR_H)
        self.app, self.reg, self.chrome, self.on_view = app, registry, chrome, on_view
        self.active = "AI Agent Mode"
        self.stage = "full"                        # full | icons | hamburger
        self.menu_widgets: Dict[str, tk.Menu] = {}
        self.menu_buttons: Dict[str, ctk.CTkButton] = {}
        self.view_buttons: Dict[str, ctk.CTkButton] = {}
        self.grid_propagate(False)
        self.pack_propagate(False)

        self.left = ctk.CTkFrame(self, fg_color="transparent")
        self.left.pack(side="left", fill="y")
        self.right = ctk.CTkFrame(self, fg_color="transparent")
        self.right.pack(side="right", fill="y")
        # centred by place(): independent of how wide the left and right clusters are
        self.logo = ctk.CTkFrame(self, fg_color="transparent")
        self.logo.place(relx=0.5, rely=0.5, anchor="center")
        img = branding.logo(22)
        self.logo_icon = ctk.CTkLabel(self.logo, text="" if img else "⬢", image=img, text_color=T.BLUE,
                                      font=ctk.CTkFont(size=18))
        self.logo_icon.pack(side="left", padx=(0, 6))
        self.logo_text = ctk.CTkLabel(self.logo, text="TANDEM AI", text_color=T.TEXT,
                                      font=ctk.CTkFont(family=T.ui_family(), size=13, weight="bold"))
        self.logo_text.pack(side="left")

        img20 = branding.logo(20)
        self.app_icon = ctk.CTkLabel(self.left, text="" if img20 else "⬢", image=img20, text_color=T.BLUE,
                                     width=40, font=ctk.CTkFont(size=18))
        self.app_icon.pack(side="left")
        self.menubar = ctk.CTkFrame(self.left, fg_color="transparent")
        self.menubar.pack(side="left")
        self.hamburger = ctk.CTkButton(self.left, text="☰", width=36, height=28, corner_radius=6,
                                       fg_color="transparent", hover_color=T.BG_HOVER, text_color=T.TEXT_SEC,
                                       font=ctk.CTkFont(size=16), command=self._open_hamburger)
        self._build_menus()
        self._build_right(on_settings)

        # drag region: every inert part of the bar
        for w in (self, self.left, self.right, self.logo, self.logo_icon, self.logo_text, self.app_icon):
            w.bind("<Button-1>", self._press, add="+")
            w.bind("<Double-Button-1>", lambda e: self.chrome.toggle_maximize(), add="+")
        self.bind("<Configure>", lambda e: self.after_idle(self.relayout), add="+")

    # ── menus ─────────────────────────────────────────────────────────────────────────
    def _new_menu(self, parent=None) -> tk.Menu:
        return tk.Menu(parent or self, tearoff=0, bg=T.BG_ELEV_2, fg=T.TEXT, activebackground=T.BLUE,
                       activeforeground="#FFFFFF", disabledforeground=T.TEXT_TERT, bd=0, relief="flat",
                       font=(T.ui_family(), 10))

    def _fill(self, menu: tk.Menu, items: list) -> None:
        menu.delete(0, "end")
        for it in items:
            if it == SEP:
                menu.add_separator()
            elif isinstance(it, tuple):
                title, ids = it
                sub = self._new_menu(menu)
                menu.add_cascade(label=title, menu=sub)
                sub.configure(postcommand=lambda s=sub, ids=ids: self._fill(s, list(ids)))
                self._fill(sub, list(ids))
            else:
                a = self.reg.get(it)
                ok, why = a.available()
                label = a.text()
                menu.add_command(label=label, accelerator=a.shortcut, state="normal" if ok else "disabled",
                                 command=lambda aid=it: self.reg.run(aid))

    def _build_menus(self):
        for title, items in self.reg.menus.items():
            m = self._new_menu()
            m.configure(postcommand=lambda m=m, items=items: self._fill(m, items))
            self._fill(m, items)
            self.menu_widgets[title] = m
            b = ctk.CTkButton(self.menubar, text=title, width=10, height=28, corner_radius=6,
                              fg_color="transparent", hover_color=T.BG_HOVER, text_color=T.TEXT_SEC,
                              font=ctk.CTkFont(family=T.ui_family(), size=12),
                              command=lambda t=title: self.open_menu(t))
            b.pack(side="left", padx=1)
            b.bind("<Enter>", lambda e, t=title: self._hover_switch(t), add="+")
            self.menu_buttons[title] = b

    def open_menu(self, title: str):
        self._open_title = title
        if self.stage == "hamburger":
            return self._open_hamburger()
        b = self.menu_buttons[title]
        m = self.menu_widgets[title]
        try:
            m.tk_popup(b.winfo_rootx(), b.winfo_rooty() + b.winfo_height())
        finally:
            m.grab_release()

    def _hover_switch(self, title):
        pass                                   # native menus are modal; Alt+letter and arrows cover navigation

    def alt_open(self, letter: str) -> bool:
        for title, mn in self.reg.mnemonics.items():
            if mn == letter.lower():
                self.open_menu(title)
                return True
        return False

    def _open_hamburger(self):
        m = self._new_menu()
        for title, items in self.reg.menus.items():
            sub = self._new_menu(m)
            self._fill(sub, items)
            m.add_cascade(label=title, menu=sub)
        self._ham_menu = m
        try:
            m.tk_popup(self.hamburger.winfo_rootx(), self.hamburger.winfo_rooty() + self.hamburger.winfo_height())
        finally:
            m.grab_release()

    # ── right cluster ───────────────────────────────────────────────────────────────────
    def _build_right(self, on_settings):
        self.switcher = ctk.CTkFrame(self.right, fg_color=T.BG_ELEV, corner_radius=8, border_width=1,
                                     border_color=T.BORDER)
        self.switcher.pack(side="left", padx=(0, 8), pady=5)
        for name, icon in VIEWS:
            b = ctk.CTkButton(self.switcher, text=f"{icon}  {name}", width=len(name) * 7 + 44, height=26,
                              corner_radius=6,
                              fg_color="transparent", hover_color=T.BG_HOVER, text_color=T.TEXT_SEC,
                              font=ctk.CTkFont(family=T.ui_family(), size=12),
                              command=lambda n=name: self.on_view(n))
            b.pack(side="left", padx=2, pady=2)
            Tooltip(b, name)
            self.view_buttons[name] = b
        self.gear = ctk.CTkButton(self.right, text="⚙", width=32, height=28, corner_radius=6,
                                  fg_color="transparent", hover_color=T.BG_HOVER, text_color=T.TEXT_SEC,
                                  font=ctk.CTkFont(size=16), command=on_settings)
        self.gear.pack(side="left", padx=(0, 6))
        Tooltip(self.gear, "Settings")
        self.controls = ctk.CTkFrame(self.right, fg_color="transparent")
        self.controls.pack(side="left")
        for sym, tip, cmd, hover in (("─", "Minimize", self.chrome.minimize, T.BG_HOVER),
                                     ("▢", "Maximize / Restore", self.chrome.toggle_maximize, T.BG_HOVER),
                                     ("✕", "Close", self.app.on_close_request, "#C42B1C")):
            ctk.CTkButton(self.controls, text=sym, width=46, height=BAR_H, corner_radius=0, fg_color="transparent",
                          hover_color=hover, text_color=T.TEXT_SEC, font=ctk.CTkFont(size=13),
                          command=cmd).pack(side="left")
        if not self.chrome.custom:
            self.controls.pack_forget()

    def refresh_controls(self):
        if self.chrome.custom and not self.controls.winfo_ismapped():
            self.controls.pack(side="left")

    def set_active(self, name: str):
        self.active = name
        for n, b in self.view_buttons.items():
            on = n == name
            b.configure(fg_color=T.BLUE if on else "transparent", text_color="#FFFFFF" if on else T.TEXT_SEC,
                        hover_color="#3B9BFF" if on else T.BG_HOVER)

    # ── responsive layout ───────────────────────────────────────────────────────────────
    def _press(self, e):
        self.chrome.start_move(e)

    def _estimate(self, stage: str):
        """(left, right) widths for a stage, from the known button sizes (measuring a widget that was
        just reconfigured is unreliable until Tk has laid it out)."""
        if not hasattr(self, "_menu_w"):
            self.update_idletasks()
            self._menu_w = sum(b.winfo_reqwidth() + 2 for b in self.menu_buttons.values())
        switcher = sum(((len(n) * 7 + 44) if stage == "full" else 34) + 4 for n, _ in VIEWS) + 8
        right = switcher + 8 + 38 + (138 if self.chrome.custom else 0)
        left = 40 + (self._menu_w if stage != "hamburger" else 44)
        return left, right

    def _overflows(self, width: int, stage: str = "full") -> bool:
        # the logo is centred, so BOTH sides must fit in half the bar minus half the logo
        left, right = self._estimate(stage)
        return 2 * max(left, right) + self.logo.winfo_reqwidth() + 40 > width

    def _apply_stage(self, stage: str):
        self.stage = stage
        labels = stage == "full"
        for name, icon in VIEWS:
            self.view_buttons[name].configure(text=f"{icon}  {name}" if labels else icon,
                                              width=(len(name) * 7 + 44) if labels else 34)
        if stage == "hamburger":
            self.menubar.pack_forget()
            self.hamburger.pack(side="left", padx=2)
        else:
            self.hamburger.pack_forget()
            self.menubar.pack(side="left")

    def relayout(self, width: Optional[int] = None):
        width = width or self.winfo_width()
        if width < 50:
            return
        # logo text goes before anything else would collide with it
        self.logo_text.pack(side="left")
        stage = "full"
        if width < HAMBURGER_BELOW or self._overflows(width, "full"):
            stage = "icons"
            if width < HAMBURGER_BELOW or self._overflows(width, "icons"):
                stage = "hamburger"
        self._apply_stage(stage)
        self.refresh_controls()
        #  Last resort, measured rather than estimated (widget scaling makes the estimate optimistic):
        #  when the real side blocks would reach the centred logo, the wordmark goes, not the
        #  navigation -- the mark alone still centres and nothing overlaps.
        self.update_idletasks()
        side = max(self.left.winfo_reqwidth(), self.right.winfo_reqwidth())
        if 2 * side + self.logo.winfo_reqwidth() > width:
            self.logo_text.pack_forget()

    def logo_center_offset(self) -> int:
        """Pixels between the logo's centre and the bar's centre (0 when truly centred)."""
        self.update_idletasks()
        cx = self.logo.winfo_rootx() + self.logo.winfo_width() / 2
        return round(abs(cx - (self.winfo_rootx() + self.winfo_width() / 2)))
