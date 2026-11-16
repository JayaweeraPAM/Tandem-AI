"""Logo assets: CTk images at any size, the window/taskbar icon, and the Windows AppUserModelID."""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Dict, Tuple

import customtkinter as ctk
from PIL import Image

GEN = Path(__file__).resolve().parent / "assets" / "generated"
APP_ID = "TandemAI.Desktop.1"
_cache: Dict[Tuple[int], ctk.CTkImage] = {}


def ensure_assets() -> bool:
    """Generate assets/generated/ from assets/logo.jpg when missing (tools/make_logo_assets.py)."""
    if (GEN / "app.ico").is_file():
        return True
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent / "tools"))
        import make_logo_assets
        make_logo_assets.build()
        return (GEN / "app.ico").is_file()
    except (Exception, SystemExit):
        return False


def set_app_id() -> None:
    """Call before the first window exists so the taskbar groups under our icon, not python.exe's."""
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
        except Exception:
            pass


def logo(size: int) -> ctk.CTkImage | None:
    """A logo at `size` logical px. The 256 px source is used so HiDPI scaling stays crisp."""
    if size in _cache:
        return _cache[size]
    src = GEN / "logo_256.png"
    if not src.is_file() and not ensure_assets():
        return None
    try:
        img = Image.open(GEN / "logo_256.png")
    except OSError:
        return None
    _cache[size] = ctk.CTkImage(light_image=img, dark_image=img, size=(size, size))
    return _cache[size]


def apply_window_icon(win) -> None:
    """Window + taskbar icon. CTk replaces the icon ~200 ms after start, so set it again later."""
    ico = GEN / "app.ico"
    if not ico.is_file() and not ensure_assets():
        return

    def go():
        try:
            win.iconbitmap(default=str(ico))
            win.iconbitmap(str(ico))
        except Exception:
            pass
    go()
    for ms in (250, 600, 1500):
        try:
            win.after(ms, go)
        except Exception:
            pass
