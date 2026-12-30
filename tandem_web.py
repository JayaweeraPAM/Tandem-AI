"""Tandem AI with the web UI (pywebview + Edge WebView2).

    python tandem_web.py            # normal launch
    python tandem_web.py --debug    # with the WebView2 developer tools
"""
from __future__ import annotations

import sys
from pathlib import Path

import webview

ROOT = Path(__file__).resolve().parent


def create(api=None, debug: bool = False):
    from webbridge import Api
    api = api or Api()
    win = webview.create_window("Tandem AI", str(ROOT / "webui" / "index.html"), js_api=api, width=1440, height=900,
                                min_size=(980, 640), frameless=True, easy_drag=False, background_color="#0b0b0e",
                                text_select=False)
    api.bind_window(win)
    win.events.maximized += lambda: api._toggle_maximized(win, only_fix=True)      # Win+Up: keep the taskbar free
    return api, win


def main():
    debug = "--debug" in sys.argv
    create(debug=debug)
    # private_mode=True gives WebView2 a throwaway profile, so it keeps no HTTP cache between runs. It used to
    # be False, which cached the UI's own files: the local server comes up on the same port every time, so the
    # origin is stable and an edited index.html kept loading from the previous run's cache. The UI stores
    # nothing in the browser (no localStorage, cookies or IndexedDB), so a fresh profile each launch costs us
    # nothing. index.html also versions its own css/js, which covers a reload within a single run.
    webview.start(debug=debug, http_server=True, private_mode=True)


if __name__ == "__main__":
    main()
